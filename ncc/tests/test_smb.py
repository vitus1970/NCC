"""SMB gate, fault handling, and real Samba test in the CI container."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from contextlib import contextmanager
from dataclasses import asdict,replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch

from mount_core import Binding, MountError
from backup import RESERVE
from status import Config
from smb_service import SmbService,Samba,write_gate,prepare_share,UID
from test_mount_worker import CFG,P,Q

CFG=replace(CFG,backup_enabled=True,smb_enabled=True,smb_write_enabled=True,
            smb_development_uuid=CFG.source_uuid,smb_password="Only-A-Test-Password")
BIND={"source":Binding.from_partition(P),"backup":Binding.from_partition(Q)}
GOOD={"reallocated":0,"pending":0,"uncorrectable":0}
NOW=10000.
def smart():
    return {"state":"monitoring","heartbeat_mono":NOW,"roles":{
        r:{"binding":asdict(b),"smart_mono":NOW,"level":"ok","values":dict(GOOD)}
        for r,b in BIND.items()}}
def data():
    return {"last_real_state":"success","last_success":{"files":0}}
def measured():
    return {"backup":{"free_bytes":RESERVE+1,"measured_mono":NOW}}

class GateTests(unittest.TestCase):
    def health(self,role,**kw):
        s=smart(); s["roles"][role].update(kw);return s
    def gate(self,cfg=CFG,s=None,m=None,d=None):
        return write_gate(cfg,BIND,smart() if s is None else s,measured() if m is None else m,data() if d is None else d,NOW)
    def test_default_off(self): self.assertFalse(Config().smb_enabled)
    def test_config_error(self):
        self.assertTrue(Config.from_dict({"smb_enabled":True}).error)
        self.assertTrue(Config.from_dict({"smb_write_enabled":True}).error)
        self.assertTrue(Config.from_dict({"smb_password":"short"}).error)
    def test_config_valid(self):
        row=asdict(CFG);self.assertFalse(Config.from_dict(row).error)
        self.assertNotIn(CFG.smb_password,repr(Config.from_dict(row)))
        row["smb_development_uuid"]=CFG.backup_uuid
        self.assertTrue(Config.from_dict(row).error)
    def test_healthy(self): self.assertEqual(self.gate(),"")
    def test_no_backup(self): self.assertTrue(self.gate(d={}))
    def test_failed_real(self): self.assertTrue(self.gate(d=data()|{"last_real_state":"failed"}))
    def test_latch(self): self.assertTrue(self.gate(d=data()|{"smb_recovery_required":True}))
    def test_critical_source(self):
        s=self.health("source",level="critical",values=GOOD|{"pending":1})
        self.assertEqual(self.gate(s=s),"")
        self.assertTrue(self.gate(replace(CFG,smb_development_uuid=""),s=s))
        self.assertTrue(self.gate(s=self.health("source",level="critical",values=GOOD|{"pending":2})))
    def test_critical_backup(self):
        self.assertTrue(self.gate(s=self.health("backup",level="critical",values=GOOD|{"pending":1})))
    def test_unclear_backup(self):
        self.assertTrue(self.gate(s=self.health("backup",level="unknown")))
        self.assertTrue(self.gate(s=self.health("backup",blocked=True)))
        self.assertTrue(self.gate(s=self.health("backup",values=None)))
        self.assertTrue(self.gate(s=self.health("backup",smart_mono=-999999)))
    def test_mismatch_and_capacity(self):
        self.assertTrue(self.gate(s=self.health("backup",binding={})))
        self.assertTrue(self.gate(m={"backup":{"free_bytes":0,"measured_mono":NOW}}))
    def test_stale_monitor(self): self.assertTrue(self.gate(s=smart()|{"heartbeat_mono":0}))

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.events=[]
        self.worker=Mock(config=CFG)
        self.worker.verify_pair.return_value=BIND
        self.worker.measured=measured()
        self.worker.mounted={"source":SimpleNamespace(writable=True)}
        self.worker.switch_source.side_effect=lambda w:self.events.append(("mount",w))
        self.controller=Mock(data=data())
        self.samba=Mock()
        self.samba.running.return_value=True
        self.samba.stop.side_effect=lambda:self.events.append(("stop",None))
        self.s=smart()
        self.service=SmbService(self.worker,self.controller,None,samba=self.samba,smart=lambda:self.s,
                     publisher=Mock(),clock=lambda:NOW)
        self.service.mode="rw"
    def test_before_backup(self):
        self.service.before_job("manual")
        self.assertEqual(self.events,[("stop",None),("mount",False)])
    def test_backup_disappears(self):
        self.worker.verify_pair.side_effect=MountError("gone")
        with self.assertRaises(MountError): self.service.tick()
        self.assertEqual(self.events,[("stop",None)])
        self.assertTrue(self.controller.data["smb_recovery_required"])
    def test_smart_fails_closes_sessions_even_if_lock_busy(self):
        self.s["roles"]["backup"]["level"]="critical"
        @contextmanager
        def busy():yield False
        with patch("smb_service.hardware_lock",busy): self.service.tick()
        self.assertEqual(self.events,[("stop",None)])
        self.assertTrue(self.controller.data["smb_recovery_required"])
        self.assertEqual(self.service.mode,"off")

@unittest.skipUnless(os.environ.get("NCC_REAL_SMB_TEST")=="1","Samba integration in dedicated CI container")
class RealSambaTests(unittest.TestCase):
    def test_network_file_roundtrip_and_readonly(self):
        # No hardware, no network external to this loopback-only CI container.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); root.chmod(0o711)
            share=root/"share";share.mkdir(mode=0o700);os.chown(share,UID,UID)
            client=root/"client";client.mkdir()
            (client/"in").write_bytes(b"NCC-0.5.0-data\x00\xff")
            backup=root/"private-backup";backup.mkdir();(backup/"secret").write_text("private")
            passwd="CI-test-password-2027"
            samba=Samba(None,root/"runtime",test=True)
            self.addCleanup(samba.stop)
            def cmd(action,password=passwd,name="NCC",ok=True):
                args=["/usr/bin/smbclient","//127.0.0.1/"+name,"-p","1445","-m","SMB3",
                      "--client-protection=encrypt","--option=interfaces=127.0.0.1","-I","127.0.0.1","-d","3","-t","10","-U","nccshare%"+password,"-c",action]
                try:
                    r=subprocess.run(args,cwd=client,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=35)
                except subprocess.TimeoutExpired as exc:
                    print("SMB client output:",exc.stdout)
                    for f in (root/"runtime/log").glob("*"):
                        print(f.name,f.read_text(errors="replace")[-20000:])
                    raise
                if ok and r.returncode:
                    for f in (root/"runtime/log").glob("*"):
                        print(f.name,f.read_text(errors="replace")[-20000:])
                if ok:self.assertEqual(r.returncode,0,r.stdout.decode(errors="replace"))
                else:self.assertNotEqual(r.returncode,0,r.stdout.decode(errors="replace"))
            samba.start(share,passwd,True)
            cmd("put in test.dat; get test.dat out; rename test.dat saved.dat")
            self.assertEqual((client/"out").read_bytes(),(client/"in").read_bytes())
            self.assertEqual((share/"saved.dat").read_bytes(),(client/"in").read_bytes())
            cmd("ls",password="invalid",ok=False)
            cmd("ls",name="private-backup",ok=False)
            samba.stop()
            self.assertFalse(samba.running())
            samba.start(share,passwd,False)
            cmd("get saved.dat out")
            cmd("put in denied.dat",ok=False)
            self.assertFalse((share/"denied.dat").exists())
            samba.stop()
