"""One-shot diagnostic safety tests with fake data and no physical disks."""
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from standby_test import Claims, valid_id
from smart import parse, argv, Runner, Reading
from status import Config
from test_smart import reply


class ClaimTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.claims=Claims(self.root)

    def test_consumed_across_process_instances(self):
        self.assertFalse(self.claims.consumed(1))
        self.assertTrue(self.claims.claim(1))
        self.assertTrue(Claims(self.root).consumed(1))
        self.assertFalse(Claims(self.root).claim(1))
        self.assertTrue(self.claims.claim(2))
        self.assertEqual((self.root/"ncc-standby-test-0001.lock").stat().st_mode & 0o777,0o600)

    def test_bad_ids(self):
        for v in (True,-1,10000,"1",None,0.5):
            self.assertFalse(valid_id(v))
            self.assertTrue(Config.from_dict({"backup_standby_test_id":v}).error)
        self.assertEqual(Config.from_dict({}).backup_standby_test_id,0)
        self.assertEqual(Config.from_dict({"backup_standby_test_id":1}).backup_standby_test_id,1)
        with self.assertRaises(ValueError):
            self.claims.claim(0)

    def test_existing_symlink_is_consumed(self):
        (self.root/"ncc-standby-test-0001.lock").symlink_to(self.root/"missing")
        self.assertTrue(self.claims.consumed(1))
        self.assertFalse(self.claims.claim(1))

    def test_fsync_failure_prevents_command_but_consumes_id(self):
        with patch("standby_test.os.fsync",side_effect=OSError("test")):
            with self.assertRaises(OSError):
                self.claims.claim(1)
        self.assertTrue(self.claims.consumed(1))
        self.assertFalse(self.claims.claim(1))

    def test_unsafe_dir(self):
        self.root.chmod(0o777)
        with self.assertRaises(PermissionError):
            self.claims.claim(1)


class CommandTests(unittest.TestCase):
    def test_fixed_guarded_argv(self):
        a=argv("standby_now",9)
        self.assertEqual(a,["/usr/sbin/smartctl","--json=o","-d","sat","-n","standby,196,197",
                            "-s","standby,now","/proc/self/fd/9"])
        for op in ("power","full","timer"):
            self.assertNotIn("standby,now",argv(op,9,30))

    def test_ack_is_not_post_power(self):
        r=parse(reply(0,["Power mode is: ACTIVE or IDLE","Device placed in STANDBY mode"]),0,"standby_now")
        self.assertTrue(r.standby_ok)
        self.assertEqual(r.power,"unknown")
        self.assertFalse(r.timer_ok)

    def test_missing_ack_and_error_do_not_accept(self):
        for rc,lines in ((0,["Power mode is: ACTIVE or IDLE"]),
                         (4,["Device placed in STANDBY mode"])):
            r=parse(reply(rc,lines),rc,"standby_now")
            self.assertFalse(r.standby_ok)
            self.assertEqual(r.power,"unknown")

    def test_existing_standby_and_unsupported(self):
        r=parse(reply(196,["Device is in STANDBY mode, exit(196)"]),196,"standby_now")
        self.assertEqual(r.power,"standby")
        self.assertFalse(r.standby_ok)
        r=parse(reply(197,["Power mode unsupported"]),197,"standby_now")
        self.assertEqual(r.power,"unsupported")
        self.assertFalse(r.standby_ok)

    def test_preflight_has_no_device(self):
        with patch("smart.subprocess.run",return_value=Mock(returncode=0,stdout=b"help")) as run:
            Runner().preflight(30,True,True)
            self.assertEqual(run.call_count,4)
            self.assertTrue(all(x.args[0][-1]=="--help" for x in run.call_args_list))
            self.assertIn("standby,now",run.call_args.args[0])
            self.assertNotIn("/proc/self/fd/0",run.call_args.args[0])
