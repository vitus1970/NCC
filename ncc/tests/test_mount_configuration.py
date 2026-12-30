import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from status import Config, demo_view
from privileges import require_mount_profile
from inventory import scan
import tempfile

class ConfigTests(unittest.TestCase):
    def test_existing_config_safe_upgrade(self):
        c=Config.from_dict({"source_uuid":"a","backup_uuid":"b","scan_interval_minutes":30})
        self.assertFalse(c.mount_enabled)
        self.assertEqual(c.capacity_interval_hours,24)
        self.assertEqual(c.source_device,"")
        self.assertEqual(c.backup_device,"")
    def test_explicit_config(self):
        c=Config.from_dict({"mount_enabled":True,"source_device":"/dev/sda","backup_device":"/dev/sdb",
                            "capacity_interval_hours":24})
        self.assertTrue(c.mount_enabled);self.assertEqual(c.backup_device,"/dev/sdb")
    def test_invalid_mount_options(self):
        for d in ({"mount_enabled":"true"},{"capacity_interval_hours":True},
                  {"capacity_interval_hours":0},{"source_device":["/dev/sda"]}):
            self.assertTrue(Config.from_dict(d).error)
    def test_mount_demo_never_claims_client_access(self):
        v=demo_view("mount")
        self.assertTrue(v["demo"]);self.assertEqual(v["mount_state"],"mounted")
        self.assertFalse(v["reads"]);self.assertFalse(v["writes"])

class ProfileTests(unittest.TestCase):
    def test_enforced_local_profile(self):
        with patch("pathlib.Path.read_text",return_value="local_ncc (enforce)\n"):
            require_mount_profile()
    def test_enforced_repository_profile(self):
        # The Supervisor derives an installed app ID from the repository.
        # The same confined profile check works for a repository app.
        with patch("pathlib.Path.read_text",return_value="1a2b3c4d_ncc (enforce)\n"):
            require_mount_profile()

    def test_profile_unconfined_rejected(self):
        for val in ("unconfined","docker-default (enforce)","local_ncc (complain)"):
            with self.subTest(val=val),patch("pathlib.Path.read_text",return_value=val),self.assertRaises(RuntimeError):
                require_mount_profile()

class KernelMetadataTests(unittest.TestCase):
    def test_diskseq_is_kernel_attachment_generation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); sysblock=root/"class"; sysblock.mkdir()
            udev=root/"udev";udev.mkdir()
            disk=root/"devices"/"usb1"/"block"/"sda"
            disk.mkdir(parents=True)
            (sysblock/"sda").symlink_to(disk)
            (disk/"dev").write_text("8:0")
            (disk/"diskseq").write_text("30")
            (disk/"uevent").write_text("DEVTYPE=disk")
            (disk/"size").write_text("976773168")
            (udev/"b8:0").write_text("E:ID_FS_TYPE=ext4\nE:ID_FS_UUID=11111111-1111-4111-8111-111111111111\nE:DISKSEQ=999\n")
            self.assertEqual(scan(sysblock,udev).partitions[0].diskseq,30)
