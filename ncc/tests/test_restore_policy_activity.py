"""0.4.2 regression tests: read-only restore, guardrails, passive attribution."""
import os
from pathlib import Path
import tempfile
import shutil
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))

from backup import BackupError, make_snapshot, run_rsync, RESERVE
from backup_policy import check_health, fault_probe, require_ro_pair
from backup_activity import Journal, scope, LIMIT
from scsi_io import Tracker
from fixture import fixture_run, SIZE
from restore import restore_fixture, confirmed_names
from replacement import plan
from status import Config, Monitor
from dashboard import render
from inventory import Inventory, Partition
from mount_core import MountError
from test_status_http import A, B, mock_inventory
import test_backup as old
import test_web_backup as web

FIRST="snapshot-20270102T085039Z-"+"a"*32
SECOND="snapshot-20270102T085039Z-"+"b"*32
RECORD={"first_snapshot":FIRST,"snapshot":SECOND,"unchanged_linked":True,
        "changed_retained":True,"deleted_retained":True,"at":"2027-01-02T08:50:40+00:00"}
PASSWORD=web.PASSWORD

def copy_files(source,target,reference,guard,progress):
    for p in source.iterdir():
        guard()
        shutil.copy2(p,target/p.name)
    progress(100,0)

class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.dst=self.root/"backup";self.dst.mkdir()
        root=self.dst/"NCC_Backup";root.mkdir(mode=0o700)
        self.archive=root/("fixture-"+A);self.archive.mkdir(mode=0o700)
        stable=bytes(range(256))*(SIZE//256)
        self.old=self.archive/FIRST;self.new=self.archive/SECOND
        for path,files in ((self.old,{"unveraendert.bin":stable,"geaendert.txt":b"alte version\n","spaeter-geloescht.txt":b"bleibt im ersten stand\n"}),
                           (self.new,{"unveraendert.bin":stable,"geaendert.txt":b"neue version\n","neu.txt":b"neue datei\n"})):
            path.mkdir(mode=0o700)
            for name,data in files.items():
                p=path/name;p.write_bytes(data);p.chmod(0o600)
        self.events=[]
    def run_restore(self,record=RECORD,copier=copy_files):
        return restore_fixture(self.dst,A,record,lambda:None,
                               lambda phase,fields:self.events.append((phase,fields)),
                               copier=copier,tmp_root=self.root)
    def test_exact_v041_fixture_restored(self):
        def contents():
            return {str(p.relative_to(self.archive)):(p.read_bytes(),p.stat().st_ino,p.stat().st_mtime_ns) for p in self.archive.rglob("*") if p.is_file()}
        before=contents()
        result=self.run_restore()
        self.assertEqual(result["files"],6)
        self.assertEqual(result["bytes"],2097212)
        self.assertEqual(result["verified_files"],6)
        self.assertEqual(result["snapshot"],SECOND)
        self.assertTrue(result["original_contents_verified"] and result["independent_copies"])
        self.assertEqual(contents(),before)
        self.assertEqual(list(self.root.glob("restore-*")),[])
        self.assertEqual({phase for phase,_ in self.events},{"restoring","restore_verifying"})
    def test_corrupted_archive_rejected_before_copy(self):
        (self.old/"geaendert.txt").write_bytes(b"falsche daten")
        copier=Mock()
        with self.assertRaisesRegex(BackupError,"SHA-256"):self.run_restore(copier=copier)
        copier.assert_not_called()
        self.assertFalse(list(self.root.glob("restore-*")))
    def test_symlink_rejected(self):
        p=self.old/"geaendert.txt";p.unlink();p.symlink_to(self.new/"geaendert.txt")
        with self.assertRaises(BackupError):self.run_restore()
    def test_unexpected_and_missing_files(self):
        p=self.old/"extra";p.write_text("extra")
        with self.assertRaises(BackupError):self.run_restore()
        p.unlink();(self.new/"neu.txt").unlink()
        with self.assertRaises(BackupError):self.run_restore()
    def test_bad_directory_and_path_rejected(self):
        with self.assertRaises(BackupError):self.run_restore(RECORD|{"snapshot":"../source"})
        with self.assertRaises(BackupError):self.run_restore(RECORD|{"first_snapshot":SECOND})
        self.old.chmod(0o755)
        with self.assertRaises(BackupError):self.run_restore()
    def test_unconfirmed_history_refused(self):
        for record in (None,{},RECORD|{"deleted_retained":False}):
            with self.assertRaises(BackupError):confirmed_names(record)
    def test_corrupted_copy_rejected_cleanup(self):
        def corrupt(s,t,r,g,p):
            copy_files(s,t,r,g,p)
            (t/"geaendert.txt").write_bytes(b"falsche daten")
        with self.assertRaises(BackupError):self.run_restore(copier=corrupt)
        self.assertFalse(list(self.root.glob("restore-*")))
    def test_hardlinked_restore_rejected(self):
        def link(s,t,r,g,p):
            for f in s.iterdir():os.link(f,t/f.name)
        with self.assertRaisesRegex(BackupError,"unabhängige"):self.run_restore(copier=link)
    def test_huge_wrong_size_rejected(self):
        with (self.old/"unveraendert.bin").open("r+b") as f:f.truncate(100*SIZE)
        copier=Mock()
        with self.assertRaises(BackupError):self.run_restore(copier=copier)
        copier.assert_not_called()
    @unittest.skipUnless(Path("/usr/bin/rsync").is_file(),"real rsync installed in CI image")
    def test_real_fixture_and_restore(self):
        other=self.root/"other";other.mkdir()
        def real(s,t,p,g,pr):run_rsync(s,t,p,g,pr,restrict=False)
        def snap(*args,**kwargs):return make_snapshot(*args,**kwargs,copier=real,syncer=lambda _:None)
        generated=fixture_run(other,A,lambda:None,lambda *_:None,lambda:None,snapshot=snap,tmp_root=self.root)
        restored=restore_fixture(other,A,generated,lambda:None,lambda *_:None,copier=real,tmp_root=self.root)
        self.assertEqual(restored["verified_files"],6)
        self.assertEqual(restored["bytes"],generated["bytes"])
        self.assertEqual(len(list(other.glob("NCC_Backup/fixture-*/snapshot-*"))),2)
        self.assertFalse(list(self.root.glob("restore-*")))

class ControllerTests(unittest.TestCase):
    setUp=old.ControllerTests.setUp
    controller=old.ControllerTests.controller
    def configured(self):
        self.worker.config=replace(old.NEW,backup_web_password=PASSWORD)
        return self.controller()
    def test_restore_never_remounts_and_preserves_history_schedule(self):
        c=self.configured()
        c.run("manual")
        last=c.data["last_success"].copy();attempt=c.data["attempt_epoch"]
        c.data["last_fixture_success"]=RECORD.copy()
        self.worker.switch_backup.reset_mock()
        self.runner.run.reset_mock()
        c.restore=Mock(return_value={"snapshot":SECOND,"first_snapshot":FIRST,"verified_files":6})
        c.run("restore")
        self.assertEqual(c.data["state"],"success")
        self.assertEqual(c.data["last_success"],last)
        self.assertEqual(c.data["last_fixture_success"],RECORD)
        self.assertEqual(c.data["attempt_epoch"],attempt)
        self.assertEqual(c.data["last_restore_success"]["verified_files"],6)
        self.worker.switch_backup.assert_not_called()
        self.assertEqual(self.runner.run.call_count,4)
        self.assertEqual(self.snapshot.call_count,1)
    def test_restore_missing_fixture_does_not_touch_disks(self):
        c=self.configured()
        c.restore=Mock()
        c.run("restore")
        self.assertEqual(c.data["state"],"blocked")
        c.restore.assert_not_called()
        self.worker.switch_backup.assert_not_called()
        self.runner.run.assert_not_called()
    def test_restore_unhealthy_backup_blocked(self):
        c=self.configured()
        c.data["last_fixture_success"]=RECORD
        c.restore=Mock()
        self.runner.run.side_effect=[self.runner.run.return_value,old.Reading("active_idle","critical")]
        c.run("restore")
        self.assertEqual(c.data["state"],"blocked")
        c.restore.assert_not_called()
        self.worker.switch_backup.assert_not_called()
    def test_restore_failed_post_health_preserves_old_result(self):
        c=self.configured();c.data["last_fixture_success"]=RECORD
        old_restore={"at":"earlier"};c.data["last_restore_success"]=old_restore
        c.restore=Mock(return_value={"verified_files":6})
        good=self.runner.run.return_value
        self.runner.run.side_effect=[good,good,good,old.Reading("unknown","unknown")]
        c.run("restore")
        self.assertEqual(c.data["state"],"failed")
        self.assertEqual(c.data["last_restore_success"],old_restore)
        self.worker.switch_backup.assert_not_called()
    def test_policy_probe_shared_guards_no_hardware(self):
        c=self.configured()
        c.data["attempt_epoch"]=123
        c.data["last_success"]={"at":"previous"}
        c.run("policy_test")
        result=c.data["last_policy_success"]
        self.assertEqual(c.data["state"],"success")
        self.assertEqual(result["checks"],15)
        self.assertEqual(result["passed"],15)
        self.assertFalse(result["hardware_touched"])
        self.assertEqual(c.data["attempt_epoch"],123)
        self.assertEqual(c.data["last_success"],{"at":"previous"})
        self.worker.verify_pair.assert_not_called()
        self.worker.switch_backup.assert_not_called()
        self.runner.run.assert_not_called()
    def test_missing_mount_and_missing_binding_never_write(self):
        c=self.configured()
        other=self.worker.mounted.pop("backup")
        c.run("web")
        self.assertEqual(c.data["state"],"blocked")
        self.runner.run.assert_not_called()
        self.worker.mounted["backup"]=other
        self.worker.verify_pair.side_effect=MountError("backup missing")
        c.run("web")
        self.assertEqual(c.data["state"],"blocked")
        self.worker.switch_backup.assert_not_called()
    def test_insufficient_space_before_rw(self):
        c=self.configured()
        with patch("backup_job.os.statvfs",return_value=Mock(f_bavail=0,f_frsize=4096,f_bsize=4096)):
            c.run("web")
        self.assertEqual(c.data["state"],"blocked")
        self.worker.switch_backup.assert_not_called()
    def test_incomplete_healthy_smart_fails_closed(self):
        c=self.configured()
        self.runner.run.side_effect=[self.runner.run.return_value,old.Reading("active_idle","ok",{})]
        c.run("web")
        self.assertEqual(c.data["state"],"blocked")
        self.worker.switch_backup.assert_not_called()
    def test_journal_before_and_after_hardware(self):
        c=self.configured();events=[]
        c.activity=Mock()
        c.activity.begin.side_effect=lambda kind:events.append("begin")
        c.activity.end.side_effect=lambda:events.append("end")
        good=self.runner.run.return_value
        self.runner.run.side_effect=lambda *a:events.append("smart") or good
        self.worker.switch_backup.side_effect=lambda writable:events.append("rw" if writable else "ro")
        c.run("web")
        self.assertEqual(c.data["state"],"success")
        self.assertEqual(events[0],"begin");self.assertEqual(events[-2:],["ro","end"])
    def test_failed_journal_never_starts_backup(self):
        c=self.configured();c.activity=Mock()
        c.activity.begin.side_effect=OSError("cannot log")
        c.run("web")
        self.assertEqual(c.data["state"],"blocked")
        self.runner.run.assert_not_called()
        self.worker.switch_backup.assert_not_called()

class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.now=100.
        self.records=[]
        self.journal=Journal(self.records.append,lambda:self.now)
    def window(self,kind,start,end):
        self.now=start;self.journal.begin(kind)
        self.now=end;self.journal.end()
    def test_two_jobs_between_samples(self):
        self.window("fixture",110,112)
        first=self.records[-1]
        self.window("restore",120,125)
        r=self.records[-1]
        self.assertEqual(scope(r,100,130),"backup_overlap")
        self.assertEqual(scope(r,126,150),"outside_ata")
        self.assertEqual(scope(first,113,119),"outside_ata")
        self.assertEqual(scope(r,99,150),"unclassified")
    def test_truncation_and_invalid_coverage(self):
        for i in range(LIMIT+3):self.window("web",101+3*i,102+3*i)
        self.assertEqual(len(self.records[-1]["windows"]),LIMIT)
        self.assertEqual(scope(self.records[-1],100,self.now+1),"unclassified")
        self.assertEqual(scope(self.records[-1],self.now+1,self.now+2),"outside_ata")
        self.assertEqual(scope({},self.now,self.now+1),"unclassified")
        self.now+=2;self.journal.begin("restore")
        self.assertEqual(scope(self.records[-1],self.now-1,self.now+1),"unclassified")
    def test_mixed_intervals_dont_trigger_false_warning(self):
        t=Tracker();t.sample((0,0,0),100)
        t.sample((5,5,2),400,interval_scope="backup_overlap")
        a=t.sample((9,9,3),700,interval_scope="backup_overlap")
        self.assertEqual(a["interval_scope"],"backup_overlap")
        self.assertEqual(a["outside_ata"]["windows"],0)
        t.sample((14,14,4),1000,interval_scope="unclassified")
        a=t.sample((17,17,5),1300,interval_scope="outside_ata")
        self.assertEqual(a["outside_ata"]["state"],"observed")
        a=t.sample((22,22,6),1600,interval_scope="outside_ata")
        self.assertEqual(a["outside_ata"]["state"],"repeated")
        self.assertEqual(a["requests"],22)
    def test_smart_worker_uses_activity_record(self):
        from smart_worker import Worker
        fake_claims=Mock()
        w=Worker(replace(old.NEW,backup_enabled=True),Mock(),clock=lambda:self.now,claims=fake_claims,
                 activity_reader=lambda:self.records[-1])
        w.scsi_trackers["source"]=Tracker()
        w.roles["source"]={}
        w.sample_scsi("source",values=(0,0,0))
        self.window("fixture",110,112);self.now=150
        result=w.sample_scsi("source",values=(5,5,2))
        self.assertEqual(result["interval_scope"],"backup_overlap")
        self.window("restore",155,160);self.now=450
        result=w.sample_scsi("source",values=(10,10,4))
        self.assertEqual(result["outside_ata"]["windows"],0)
        self.now=750
        self.assertEqual(w.sample_scsi("source",values=(15,15,4))["outside_ata"]["state"],"observed")
    def test_reject_bad_history(self):
        self.window("web",110,112)
        r=self.records[-1]
        self.assertEqual(scope(r|{"windows":[{"kind":"web","start":120,"end":110}]},100,150),"unclassified")
        self.assertEqual(scope(r,110,111),"unclassified")

class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.cfg=Config(A,B)
        self.p=Partition("sda","8:0","a","sda",A,"ext4",True,500_000_000_000,"A","",True,"disk",False,1)
        self.q=Partition("sdb","8:16","b","sdb",B,"ext4",True,2_000_000_000_000,"B","",True,"disk",False,2)
        self.c=Partition("sdc","8:32","c","sdc","33333333-3333-4333-8333-333333333333","ext4",True,1_000_000_000_000,"C","",True,"disk",False,3)
    def planned(self,*devices,stale=False):
        return plan(self.cfg,Inventory((self.p,self.q,*devices),True,True,()),stale)
    def test_candidate_metadata_and_raw_size_only(self):
        r=self.planned(self.c)
        self.assertFalse(r["migration_allowed"])
        self.assertFalse(r["formatting_allowed"])
        self.assertEqual(len(r["candidates"]),1)
        c=r["candidates"][0]
        self.assertTrue(c["candidate"])
        self.assertEqual(c["raw_size_at_least_previous"],{"source":True,"backup":False})
    def test_reject_shared_disk_duplicate_uuid_and_partition(self):
        for c in (replace(self.c,physical_key="a"),replace(self.c,device_type="partition"),
                  replace(self.c,layout_conflict=True),replace(self.c,diskseq=None),replace(self.c,filesystem="ntfs")):
            self.assertFalse(self.planned(c)["candidates"][0]["candidate"])
        dup=replace(self.c,name="sdd",physical_key="d",major_minor="8:48")
        self.assertFalse(any(c["candidate"] for c in self.planned(self.c,dup)["candidates"]))
    def test_no_internal_device_or_stale_approval(self):
        self.assertEqual(self.planned(replace(self.c,is_usb=False))["candidates"],[])
        self.assertFalse(self.planned(self.c,stale=True)["candidates"][0]["candidate"])

class HTTPTests(unittest.TestCase):
    setUp=web.PipeTests.setUp
    publish=web.PipeTests.publish
    server=web.HTTPTests.server
    request=web.HTTPTests.request
    body=web.HTTPTests.body
    def test_new_fixed_routes(self):
        with patch("main.INGRESS_PEER","127.0.0.1"):
            port=self.server(True)
            for route,kind in (("restore","restore"),("policy","policy_test")):
                self.token=self.web.available()
                self.assertEqual(self.request(port,"/backup/"+route,self.body())[0],303)
                self.assertEqual(self.inbox.take(),kind)
                self.now+=31;self.inbox.offer()
    def test_public_and_demo_cannot_start_new_routes(self):
        for port in (self.server(False),self.server(True,True)):
            for route in ("restore","policy"):
                self.assertEqual(self.request(port,"/backup/"+route,self.body())[0],405)
        self.assertFalse(self.inbox.pending())
    def test_no_plan_or_restore_paths_in_public(self):
        cfg=Config(A,B,backup_enabled=True)
        record={"pair":[A,B],"state":"success","kind":"restore","last_fixture_success":RECORD,
                "last_restore_success":RECORD|{"verified_files":6}}
        m=Monitor(cfg,mock_inventory,backup_reader=lambda:record);m.refresh(force=True)
        public=m.view(False);admin=m.view(True)
        self.assertNotIn("replacement_plan",public)
        self.assertNotIn(FIRST,str(public))
        self.assertTrue(public["restore_last_result"]["matches_latest_fixture"])
        html=render(admin,True,control_token="x"*64).decode()
        self.assertIn("Festplattenaustausch vorbereiten",html)
        self.assertIn('formaction="backup/restore"',html)
        self.assertIn('formaction="backup/policy"',html)
        self.assertNotIn("Festplattenaustausch vorbereiten",render(public,False).decode())
