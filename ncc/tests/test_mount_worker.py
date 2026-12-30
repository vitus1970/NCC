import unittest
import sys
import json
from pathlib import Path
from dataclasses import replace,asdict
from time import monotonic
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from inventory import Partition, Inventory, match_pair
from status import Config, Monitor
from mount_core import Mounted, Binding, MountError
from mount_worker import MountWorker
from mount_state import checked_capacity
from dashboard import render,status_text

A="11111111-1111-4111-8111-111111111111"
B="22222222-2222-4222-8222-222222222222"
P=Partition("sda","8:0","disk-a","sda",A,"ext4",True,500_000_000_000,"WD1","Source",True,"disk",False,30)
Q=Partition("sdb","8:16","disk-b","sdb",B,"ext4",True,2_000_000_000_000,"WD2","Backup",True,"disk",False,31)
CFG=Config(A,B,mount_enabled=True,source_device="/dev/sda",backup_device="/dev/sdb")
def inv(*items): return Inventory(items,True,True,())

class FakeBackend:
    def __init__(self):
        self.events=[]
        self.measure_count=0
        self.fail_role=None
        self.fail_verify=False
        self.fail_prepare=False
        self.fail_measure=False
        self.closed=0
    def prepare(self):
        self.events.append("prepare")
        if self.fail_prepare: raise MountError("permission denied")
    def selected_path(self,binding,selection):
        if selection!="/dev/"+binding.name: raise MountError("selection mismatch")
    def mount(self,role,binding,selection):
        self.events.append("mount "+role)
        if role==self.fail_role: raise MountError("mount denied")
        return Mounted(role,binding,Path("/run/ncc-mounts")/role,41 if role=="source" else 42)
    def verify(self,mounted,binding):
        if self.fail_verify or mounted.binding!=binding: raise MountError("mount changed")
    def measure(self,mounted):
        self.measure_count+=1
        if self.fail_measure: raise OSError("I/O")
        return {"total_bytes":100000,"free_bytes":65000,"used_bytes":30000,"reserved_bytes":5000}
    def close(self):
        self.closed+=1
        self.events.append("close")
        return []

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.backend=FakeBackend()
        self.inventory=inv(P,Q)
        self.records=[]
        self.t=monotonic()
        self.worker=self.make()
    def make(self,cfg=CFG):
        return MountWorker(cfg,self.backend,lambda:self.inventory,self.records.append,lambda:self.t)
    def test_success_and_measure(self):
        self.assertTrue(self.worker.start())
        self.assertEqual(self.records[-1]["state"],"mounted")
        self.assertEqual(self.backend.measure_count,2)
        self.assertEqual(self.records[-1]["roles"]["source"]["free_bytes"],65000)
        self.assertEqual(self.backend.events,["prepare","mount source","mount backup"])
    def test_disabled_no_operations(self):
        self.assertFalse(self.make(replace(CFG,mount_enabled=False)).start())
        self.assertEqual(self.backend.events,[])
    def test_missing_selection(self):
        self.assertFalse(self.make(replace(CFG,backup_device="")).start())
        self.assertNotIn("prepare",self.backend.events)
    def test_wrong_selected_device(self):
        self.assertFalse(self.make(replace(CFG,backup_device="/dev/sda")).start())
        self.assertNotIn("mount source",self.backend.events)
    def test_missing_backup(self):
        self.inventory=inv(P)
        self.assertFalse(self.worker.start()); self.assertNotIn("prepare",self.backend.events)
    def test_wrong_uuid(self):
        self.inventory=inv(P,replace(Q,uuid=A))
        self.assertFalse(self.worker.start());self.assertNotIn("prepare",self.backend.events)
    def test_generation_missing(self):
        self.inventory=inv(replace(P,diskseq=None),Q)
        self.assertFalse(self.worker.start())
    def test_permission_denied(self):
        self.backend.fail_prepare=True
        self.assertFalse(self.worker.start()); self.assertEqual(self.records[-1]["state"],"error")
    def test_second_mount_fails_cleanup(self):
        self.backend.fail_role="backup"
        self.assertFalse(self.worker.start())
        self.assertEqual(self.records[-1]["state"],"error")
        self.assertGreater(self.backend.closed,0)
        self.assertFalse(self.worker.mounted)
        self.assertFalse(self.worker.tick())
    def test_standby_friendly_interval(self):
        self.assertTrue(self.worker.start())
        self.t+=1800
        self.assertTrue(self.worker.tick())
        self.assertEqual(self.backend.measure_count,2)
        self.t+=86400
        self.assertTrue(self.worker.tick())
        self.assertEqual(self.backend.measure_count,4)
    def test_disconnect_invalidates_cache(self):
        self.assertTrue(self.worker.start())
        self.inventory=inv(P)
        self.assertFalse(self.worker.tick())
        self.assertEqual(self.records[-1]["roles"],{})
        self.assertEqual(self.records[-1]["state"],"error")
    def test_reconnect_same_name_detected_by_diskseq(self):
        self.assertTrue(self.worker.start())
        self.inventory=inv(P,replace(Q,diskseq=32))
        self.assertFalse(self.worker.tick())
        self.assertTrue(self.worker.failed)
    def test_mount_changed(self):
        self.assertTrue(self.worker.start()); self.backend.fail_verify=True
        self.assertFalse(self.worker.tick());self.assertEqual(self.records[-1]["roles"],{})
    def test_measurement_failure(self):
        self.backend.fail_measure=True
        self.assertFalse(self.worker.start());self.assertEqual(self.records[-1]["roles"],{})
    def test_clean_stop(self):
        self.assertTrue(self.worker.start());self.worker.stop()
        self.assertEqual(self.records[-1]["state"],"stopped")
        self.assertFalse(self.worker.mounted)

class StatusMountTests(unittest.TestCase):
    def setUp(self):
        self.backend=FakeBackend(); self.t=monotonic(); self.data=[]
        self.inventory=inv(P,Q)
        self.worker=MountWorker(CFG,self.backend,lambda:self.inventory,self.data.append,lambda:self.t)
        self.assertTrue(self.worker.start())
    def check(self,now=None):
        return checked_capacity(self.data[-1],CFG,match_pair(A,B,self.inventory),self.t if now is None else now)
    def test_public_measurement(self):
        mon=Monitor(CFG,lambda:self.inventory,lambda:self.data[-1]);mon.refresh(force=True)
        s=mon.view()
        self.assertEqual(s["mount_state"],"mounted")
        self.assertFalse(s["writes"]); self.assertFalse(s["reads"])
        self.assertEqual(s["roles"][0]["free_bytes"],65000)
        for word in (A,B,"disk-a","/dev/sda","mount_id","selected_devices","mount_diagnostics"):
            self.assertNotIn(word,json.dumps(s))
        self.assertIn("65,00 kB",render(s,False).decode())
        self.assertIn("reserviert",render(s,False).decode())
        self.assertIn("Messzeit",status_text(s).decode())
        self.assertEqual(mon.view(True)["mount_diagnostics"]["state"],"mounted")
    def test_missing_heartbeat(self):
        self.assertEqual(self.check(self.t+1921)[0],"unknown")
        self.assertEqual(self.check(self.t+1921)[2],{})
    def test_identity_change(self):
        self.inventory=inv(P,replace(Q,diskseq=500))
        self.assertEqual(self.check()[0],"error")
        self.assertEqual(self.check()[2],{})
    def test_stale_capacity(self):
        self.data[-1]["roles"]["source"]["measured_mono"]=self.t-100000
        self.assertEqual(self.check()[0],"unknown")
    def test_invalid_numbers(self):
        self.data[-1]["roles"]["source"]["free_bytes"]=10**30
        self.assertEqual(self.check()[0],"unknown")
    def test_error_private_message(self):
        self.data[-1]={"state":"error","message":"secret /dev/sda"}
        mon=Monitor(CFG,lambda:self.inventory,lambda:self.data[-1]);mon.refresh(force=True)
        self.assertNotIn("secret",json.dumps(mon.view()))
        self.assertIn("secret",json.dumps(mon.view(True)))
        self.assertIsNone(mon.view()["roles"][0]["free_bytes"])
    def test_no_mount_when_disabled(self):
        mon=Monitor(replace(CFG,mount_enabled=False),lambda:self.inventory,lambda:self.data[-1])
        mon.refresh(force=True)
        self.assertIsNone(mon.view()["roles"][0]["free_bytes"])
