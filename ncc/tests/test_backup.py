import os
from pathlib import Path
import tempfile
import shutil
import sys
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))

from backup import (BackupError, make_snapshot, rsync_args, run_rsync, compare_trees, SNAPSHOT)
from backup_state import JobStore, hardware_lock
from backup_job import Controller
from mount_core import MountError, LinuxBackend, MOUNT_ROOT, verify_mount, parse_mountinfo
from smart import argv, parse, Reading
from status import Config, Monitor
from test_mount_worker import CFG, FakeBackend, P, Q, inv
from test_mount_core import B, mountline
from mount_worker import MountWorker

A=CFG.source_uuid
NEW=replace(CFG,backup_enabled=True,backup_request_id=1)

def fake_copy(src, target, previous, guard, progress):
    for p in src.iterdir():
        if p.name=="lost+found":
            continue
        if p.is_dir():
            shutil.copytree(p,target/p.name)
        else:
            shutil.copy2(p,target/p.name)
    os.chmod(target,0o700)
    progress(100,0)

class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.src=self.root/"source";self.src.mkdir()
        self.dst=self.root/"backup";self.dst.mkdir()
        self.src.joinpath("a").write_bytes(b"hello")
        self.src.joinpath("sub").mkdir()
        self.src.joinpath("sub","b").write_bytes(b"world")
        self.src.joinpath("lost+found").mkdir()
        self.events=[]
    def snapshot(self,previous=None,copier=fake_copy):
        return make_snapshot(self.src,self.dst,A,previous,lambda:None,
                             lambda phase,p:self.events.append((phase,p)),copier=copier,syncer=lambda _:None)
    def path(self,result):
        return self.dst/"NCC_Backup"/("source-"+A)/result["snapshot"]
    def test_snapshot_verified(self):
        result=self.snapshot()
        self.assertEqual((result["files"],result["bytes"],result["verified_files"]),(2,10,2))
        self.assertTrue(SNAPSHOT.fullmatch(result["snapshot"]))
        self.assertEqual((self.path(result)/"a").read_bytes(),b"hello")
        self.assertFalse((self.path(result)/"lost+found").exists())
        self.assertIn("verifying",[p[0] for p in self.events])
    def test_deletion_never_removes_previous(self):
        first=self.snapshot()
        (self.src/"a").unlink()
        second=self.snapshot(first["snapshot"])
        self.assertTrue((self.path(first)/"a").exists())
        self.assertFalse((self.path(second)/"a").exists())
    def test_corruption_rejected(self):
        def corrupt(*args):
            fake_copy(*args)
            (args[1]/"a").write_bytes(b"wrong")
        with self.assertRaisesRegex(BackupError,"SHA-256"):self.snapshot(copier=corrupt)
        self.assertFalse(list(self.dst.rglob("snapshot-*")))
        self.assertTrue(list(self.dst.rglob("incomplete-*")))
    def test_extra_file_rejected(self):
        def extra(*args):
            fake_copy(*args)
            (args[1]/"extra").write_bytes(b"wrong")
        with self.assertRaises(BackupError):self.snapshot(copier=extra)
    def test_symlink_rejected_before_copy(self):
        (self.src/"evil").symlink_to("/etc/passwd")
        spy=Mock()
        with self.assertRaises(BackupError):self.snapshot(copier=spy)
        spy.assert_not_called()
    def test_fifo_rejected(self):
        os.mkfifo(self.src/"evil")
        with self.assertRaises(BackupError):self.snapshot()
    def test_target_symlink_rejected(self):
        (self.dst/"NCC_Backup").symlink_to(self.src,target_is_directory=True)
        with self.assertRaises(BackupError):self.snapshot()
    def test_invalid_prior_rejected(self):
        with self.assertRaises(BackupError):self.snapshot("../source")
    def test_previous_symlink_rejected(self):
        first=self.snapshot()
        (self.path(first)/"link").symlink_to("/etc/passwd")
        with self.assertRaises(BackupError):self.snapshot(first["snapshot"])
    def test_health_failure_before_publish(self):
        def fail():raise BackupError("post-check failed")
        with self.assertRaises(BackupError):
            make_snapshot(self.src,self.dst,A,None,lambda:None,lambda *_:None,
                          copier=fake_copy,syncer=lambda _:None,before_commit=fail)
        self.assertFalse(list(self.dst.rglob("snapshot-*")))
    def test_no_space(self):
        with patch("backup.os.statvfs",return_value=Mock(f_bavail=0,f_bsize=4096,f_frsize=4096)):
            with self.assertRaisesRegex(BackupError,"Speicher"):self.snapshot()
    def test_empty_snapshot(self):
        (self.src/"a").unlink();shutil.rmtree(self.src/"sub")
        r=self.snapshot();self.assertEqual(r["files"],0)
    def test_rsync_arguments_non_destructive(self):
        cmd=rsync_args(self.src,self.dst,self.src)
        for flag in ("--delete","--inplace","--copy-links","--remove-source-files"):
            self.assertNotIn(flag,cmd)
        self.assertIn("--checksum",cmd)
        self.assertIn("--link-dest="+str(self.src),cmd)
    @unittest.skipUnless(Path("/usr/bin/rsync").is_file(),"real rsync installed in CI image")
    def test_real_incremental(self):
        def real(s,t,p,g,pr):run_rsync(s,t,p,g,pr,restrict=False)
        first=self.snapshot(copier=real)
        second=self.snapshot(first["snapshot"],copier=real)
        self.assertEqual((self.path(first)/"a").stat().st_ino,(self.path(second)/"a").stat().st_ino)
        st=(self.src/"a").stat()
        (self.src/"a").write_bytes(b"other")
        os.utime(self.src/"a",ns=(st.st_atime_ns,st.st_mtime_ns))
        (self.src/"sub"/"b").unlink()
        third=self.snapshot(second["snapshot"],copier=real)
        self.assertEqual((self.path(first)/"a").read_bytes(),b"hello")
        self.assertEqual((self.path(third)/"a").read_bytes(),b"other")
        self.assertTrue((self.path(second)/"sub"/"b").exists())
        self.assertFalse((self.path(third)/"sub"/"b").exists())

class StoreTests(unittest.TestCase):
    def test_claim_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"store";s=JobStore(p)
            self.assertTrue(s.claim(1));self.assertFalse(JobStore(p).claim(1))
            self.assertTrue(s.claim(2))
            s.save({"state":"checking"})
            self.assertEqual(JobStore(p).read()["state"],"checking")
    def test_lock_exclusion(self):
        with tempfile.TemporaryDirectory() as d:
            with hardware_lock(Path(d)/"lock") as first:
                self.assertTrue(first)
                with hardware_lock(Path(d)/"lock") as second:self.assertFalse(second)

class PolicyTests(unittest.TestCase):
    def test_safe_defaults(self):
        self.assertFalse(Config.from_dict({}).backup_enabled)
    def test_invalid_combinations(self):
        for d in ({"backup_enabled":True},{"backup_interval_hours":3},
                  {"backup_request_id":True},
                  {"backup_enabled":True,"mount_enabled":True,"smart_enabled":True,"backup_interval_hours":24,"backup_allow_critical_source":True},
                  {"backup_enabled":True,"mount_enabled":True,"backup_standby_test_id":1}):
            self.assertTrue(Config.from_dict(d).error,d)
    def test_backup_only_rw(self):
        backend=LinuxBackend();backend.isolated=True
        with self.assertRaisesRegex(MountError,"Produktiv"):backend.mount("source",B,"/dev/sda",writable=True)
        with self.assertRaises(MountError):
            verify_mount(parse_mountinfo(mountline(flags="rw,nosuid,nodev,noexec",super_flags="rw")),MOUNT_ROOT/"source",B,writable=True)
    def test_rw_mount_verified_only_backup(self):
        entries=parse_mountinfo(mountline(flags="rw,nosuid,nodev,noexec",super_flags="rw").replace(str(MOUNT_ROOT/"source"),str(MOUNT_ROOT/"backup")))
        self.assertEqual(verify_mount(entries,MOUNT_ROOT/"backup",B,writable=True).mount_id,42)
        with self.assertRaises(MountError):verify_mount(entries,MOUNT_ROOT/"backup",B)
    def test_explicit_smart_command_only(self):
        self.assertIn("never",argv("backup_full",4))
        self.assertNotIn("never",argv("full",4))
        data={"smartctl":{"exit_status":0},"smart_status":{"passed":True},
              "ata_smart_attributes":{"table":[{"id":i,"raw":{"value":0}} for i in (5,197,198)]}}
        self.assertEqual(parse(data,0,"backup_full").level,"ok")
        self.assertEqual(parse(data,0,"full").level,"unknown")

class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=JobStore(Path(self.tmp.name)/"store")
        self.root=Path(self.tmp.name)
        self.worker=Mock()
        self.worker.config=NEW
        self.worker.failed=False
        self.worker.verify_pair.return_value={"source":"A","backup":"B"}
        self.worker.mounted={"source":Mock(target=self.root,writable=False),"backup":Mock(target=self.root,writable=False)}
        self.runner=Mock()
        self.runner.run.return_value=Reading("active_idle","ok",{"reallocated":0,"pending":0,"uncorrectable":0})
        def simulated(*args, before_commit):
            before_commit()
            return {"snapshot":"snapshot-20270102T000000Z-"+"a"*32,"files":1,"bytes":3}
        self.snapshot=Mock(side_effect=simulated)
        self.out=[];self.stop=Event()
    def controller(self):
        return Controller(self.worker,self.stop,store=self.store,publish=self.out.append,
                          runner=self.runner,snapshot=self.snapshot,clock=lambda:100000)
    def test_success_and_claim(self):
        c=self.controller();self.assertEqual(c.due(),"manual");c.run("manual")
        self.assertEqual(c.data["state"],"success");self.assertIsNone(self.controller().due())
        self.worker.switch_backup.assert_any_call(True);self.worker.switch_backup.assert_any_call(False)
        self.assertEqual(c.data["last_success"]["bytes"],3)
    def test_bad_backup_no_write(self):
        self.runner.run.side_effect=[self.runner.run.return_value,Reading("active_idle","critical")]
        c=self.controller();c.run("manual")
        self.worker.switch_backup.assert_not_called();self.snapshot.assert_not_called()
        self.assertEqual(c.data["state"],"blocked")
    def test_critical_source_requires_opt_in(self):
        self.runner.run.return_value=Reading("active_idle","critical",{"reallocated":0,"pending":1,"uncorrectable":0})
        c=self.controller();c.run("manual")
        self.worker.switch_backup.assert_not_called()
    def test_rescue_only_manual_and_healthy_backup(self):
        self.worker.config=replace(NEW,backup_allow_critical_source=True)
        bad=Reading("active_idle","critical",{"reallocated":0,"pending":1,"uncorrectable":0})
        good=self.runner.run.return_value
        self.runner.run.side_effect=[bad,good,bad,good]
        c=self.controller();c.run("manual")
        self.assertEqual(c.data["state"],"success")
    def test_copy_failure_preserves_previous(self):
        c=self.controller();c.run("manual")
        old=c.data["last_success"]
        self.worker.config=replace(NEW,backup_request_id=2)
        self.snapshot.side_effect=BackupError("failed")
        c=self.controller();c.run("manual")
        self.assertEqual(c.data["last_success"],old)
        self.assertEqual(c.data["state"],"failed")
    def test_post_copy_smart_failure_never_success(self):
        good=self.runner.run.return_value
        self.runner.run.side_effect=[good,good,good,Reading("unknown","unknown")]
        c=self.controller();c.run("manual")
        self.assertEqual(c.data["state"],"failed")
        self.assertIsNone(c.data["last_success"])
        self.worker.switch_backup.assert_any_call(False)
    def test_remount_failure_never_success(self):
        self.worker.switch_backup.side_effect=[None,MountError("gone")]
        c=self.controller();c.run("manual")
        self.assertEqual(c.data["state"],"failed")
        self.assertIsNone(c.data["last_success"]);self.worker.fail.assert_called_once()
    def test_interrupted_no_repeat(self):
        self.store.claim(1)
        self.store.save({"pair":[NEW.source_uuid,NEW.backup_uuid],"state":"copying","attempt_epoch":99999})
        c=self.controller()
        self.assertEqual(c.data["state"],"interrupted");self.assertIsNone(c.due())
    def test_scheduled_first_due(self):
        self.worker.config=replace(NEW,backup_request_id=0,backup_interval_hours=24)
        c=self.controller();self.assertEqual(c.due(),"scheduled");c.run("scheduled")
        self.assertIsNone(c.due())
    def test_public_status_does_not_leak_details(self):
        record={"state":"success","pair":[NEW.source_uuid,NEW.backup_uuid],"last_success":{"at":"2027-01-02T00:00:00+00:00","snapshot":"secret"},"message":"secret","progress":{"snapshot":"secret","files":2}}
        m=Monitor(NEW,lambda:inv(P,Q),backup_reader=lambda:record);m.refresh(force=True)
        v=m.view();self.assertFalse(v["writes"]);self.assertFalse(v["reads"])
        self.assertNotIn("secret",str(v));self.assertEqual(v["backup_progress"]["files"],2)

if __name__ == "__main__":unittest.main()
