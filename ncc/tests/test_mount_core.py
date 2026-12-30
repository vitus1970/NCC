import os
import stat
import struct
import errno
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock
from uuid import UUID
from dataclasses import replace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from inventory import Partition
from mount_core import (Binding, MountError, validate_superblock, parse_mountinfo,
                        verify_mount, capacity_values, LinuxBackend, Mounted,
                        MOUNT_ROOT, OPEN_FLAGS, BLKGETDISKSEQ, RO, NOSUID, NODEV, NOEXEC)

A="11111111-1111-4111-8111-111111111111"
P=Partition("sda","8:0","disk-a","sda",A,"ext4",True,500_000_000_000,"WD","Test",True,"disk",False,30)
B=Binding.from_partition(P)
TARGET=MOUNT_ROOT/"source"
def sb():
    data=bytearray(1024)
    struct.pack_into("<H",data,0x38,0xEF53)
    struct.pack_into("<H",data,0x3A,1)
    struct.pack_into("<I",data,0x5C,4)
    struct.pack_into("<I",data,0xE0,8)
    data[0x68:0x78]=UUID(A).bytes
    return data

def mountline(flags="ro,nosuid,nodev,noexec,relatime",super_flags="ro,norecovery",dev="8:0",
              fstype="ext4",mid=42,root="/",shared=""):
    return f"{mid} 1 {dev} {root} {TARGET} {flags} {shared} - {fstype} /dev/sda {super_flags}"

class SuperblockTests(unittest.TestCase):
    def test_clean(self): validate_superblock(sb(),A)
    def test_wrong_magic(self):
        x=sb(); x[0x38]=0
        with self.assertRaises(MountError): validate_superblock(x,A)
    def test_wrong_uuid(self):
        with self.assertRaisesRegex(MountError,"UUID"): validate_superblock(sb(),"22222222-2222-4222-8222-222222222222")
    def test_short(self):
        with self.assertRaises(MountError): validate_superblock(b"abc",A)
    def test_unclean(self):
        x=sb(); struct.pack_into("<H",x,0x3A,0)
        with self.assertRaises(MountError): validate_superblock(x,A)
    def test_error_flag(self):
        x=sb(); struct.pack_into("<H",x,0x3A,3)
        with self.assertRaises(MountError): validate_superblock(x,A)
    def test_recovery(self):
        x=sb(); struct.pack_into("<I",x,0x60,4)
        with self.assertRaises(MountError): validate_superblock(x,A)
    def test_external_journal(self):
        x=sb(); struct.pack_into("<I",x,0xE0,0); struct.pack_into("<I",x,0xE4,1)
        with self.assertRaises(MountError): validate_superblock(x,A)
    def test_orphan(self):
        x=sb(); struct.pack_into("<I",x,0xE8,1)
        with self.assertRaises(MountError): validate_superblock(x,A)
    def test_internal_journal_absent_rejected(self):
        x=sb(); struct.pack_into("<I",x,0xE0,0)
        with self.assertRaises(MountError): validate_superblock(x,A)

class IdentityTests(unittest.TestCase):
    def test_missing_diskseq(self):
        with self.assertRaises(MountError): Binding.from_partition(replace(P,diskseq=None))
    def test_non_usb(self):
        with self.assertRaises(MountError): Binding.from_partition(replace(P,is_usb=False))
    def test_conflict(self):
        with self.assertRaises(MountError): Binding.from_partition(replace(P,layout_conflict=True))
    def test_selected_path(self):
        with patch("pathlib.Path.resolve",return_value=Path("/dev/sdb")):
            with self.assertRaises(MountError): LinuxBackend.selected_path(B,"/dev/sdb")
    def test_selected_alias(self):
        with patch("pathlib.Path.resolve",return_value=Path("/dev/sda")):
            self.assertEqual(LinuxBackend.selected_path(B,"/dev/disk/by-uuid/"+A),Path("/dev/sda"))
    def test_non_block_fd(self):
        with patch("os.fstat",return_value=SimpleNamespace(st_mode=stat.S_IFREG,st_rdev=0)):
            with self.assertRaises(MountError): LinuxBackend._fd_identity(9,B)
    def test_device_generation(self):
        def ioctl(fd, cmd, buf, mutable):
            self.assertEqual(cmd,BLKGETDISKSEQ)
            struct.pack_into("=Q",buf,0,31)
        with patch("os.fstat",return_value=SimpleNamespace(st_mode=stat.S_IFBLK,st_rdev=os.makedev(8,0))), patch("fcntl.ioctl",side_effect=ioctl):
            with self.assertRaisesRegex(MountError,"neu verbunden"): LinuxBackend._fd_identity(9,B)
    def test_busy_block_device(self):
        with patch("os.open",side_effect=OSError(errno.EBUSY,"busy")) as op:
            with self.assertRaisesRegex(MountError,"Benutzung"): LinuxBackend()._probe(Path("/dev/sda"),B)
            self.assertEqual(op.call_args.args[1],OPEN_FLAGS|os.O_EXCL)

class MountInfoTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(verify_mount(parse_mountinfo(mountline()),TARGET,B).mount_id,42)
    def test_no_mount(self):
        with self.assertRaises(MountError): verify_mount([],TARGET,B)
    def test_duplicate_mount(self):
        with self.assertRaises(MountError): verify_mount(parse_mountinfo(mountline()+"\n"+mountline(mid=43)),TARGET,B)
    def test_mismatch(self):
        for line in (mountline(dev="8:16"),mountline(mid=43),mountline(root="/sub"),mountline(fstype="xfs"),
                     mountline(flags="rw,nosuid,nodev,noexec"),mountline(flags="ro,nosuid,nodev"),
                     mountline(super_flags="rw"),mountline(shared="shared:1")):
            with self.subTest(line=line),self.assertRaises(MountError):
                verify_mount(parse_mountinfo(line),TARGET,B,42)
    def test_malformed(self):
        with self.assertRaises(MountError): parse_mountinfo("nonsense")
    def test_escape(self):
        line=mountline().replace(str(TARGET),r"/some\040where")
        self.assertEqual(parse_mountinfo(line)[0].target,"/some where")
    def test_linux_real_mountinfo_parses(self):
        if not Path("/proc/self/mountinfo").exists(): self.skipTest("Linux only")
        self.assertTrue(LinuxBackend.entries())

class CapacityTests(unittest.TestCase):
    def fs(self,**kwargs):
        return SimpleNamespace(**({"f_frsize":4096,"f_bsize":4096,"f_blocks":1000,
             "f_bfree":600,"f_bavail":550,"f_flag":os.ST_RDONLY}|kwargs))
    def test_exact_capacity(self):
        self.assertEqual(capacity_values(self.fs()),{"total_bytes":4096000,"free_bytes":2252800,
                            "used_bytes":1638400,"reserved_bytes":204800})
    def test_invalid_space(self):
        for kw in ({"f_bavail":601},{"f_bfree":1001},{"f_blocks":0},{"f_bavail":-1},{"f_flag":0}):
            with self.subTest(kw=kw),self.assertRaises(MountError): capacity_values(self.fs(**kw))
    def test_no_fallback_to_system_disk(self):
        backend=LinuxBackend()
        mounted=Mounted("source",B,TARGET,42)
        with patch.object(backend,"verify"),patch("os.open",return_value=10),patch("os.close"),patch("os.fstat",return_value=SimpleNamespace(st_dev=os.makedev(259,0))),patch("os.fstatvfs") as v:
            with self.assertRaises(MountError): backend.measure(mounted)
            v.assert_not_called()
    def test_post_measure_check(self):
        backend=LinuxBackend()
        mounted=Mounted("source",B,TARGET,42)
        with patch.object(backend,"verify",side_effect=[None,MountError("gone")]),patch("os.open",return_value=10),patch("os.close"),patch("os.fstat",return_value=SimpleNamespace(st_dev=os.makedev(8,0))),patch("os.fstatvfs",return_value=self.fs()):
            with self.assertRaises(MountError): backend.measure(mounted)

class MountCallTests(unittest.TestCase):
    def backend(self):
        backend=LinuxBackend()
        backend.isolated=True
        backend.lib=Mock()
        backend.lib.mount.return_value=0
        return backend
    def test_exact_read_only_mount_arguments(self):
        backend=self.backend()
        entries=parse_mountinfo(mountline())
        with (patch.object(backend,"entries",side_effect=[[],entries]),
              patch.object(backend,"selected_path",return_value=Path("/dev/sda")),
              patch.object(backend,"_probe"),patch.object(backend,"_fd_identity"),
              patch("pathlib.Path.lstat",return_value=SimpleNamespace(st_mode=stat.S_IFDIR|0o700,st_uid=0)),
              patch("os.open",return_value=99) as op,patch("os.close"),patch("os.pread",return_value=sb())):
            m=backend.mount("source",B,"/dev/sda")
        self.assertEqual(m.mount_id,42)
        self.assertEqual(op.call_args.args,(Path("/dev/sda"),OPEN_FLAGS))
        self.assertEqual(backend.lib.mount.call_args.args,(b"/proc/self/fd/99",os.fsencode(TARGET),
                                           b"ext4",RO|NOSUID|NODEV|NOEXEC,b"noload"))
    def test_mount_prevents_wrong_uuid(self):
        backend=self.backend()
        with (patch.object(backend,"entries",return_value=[]),
              patch.object(backend,"selected_path",return_value=Path("/dev/sda")),
              patch.object(backend,"_probe"),patch.object(backend,"_fd_identity"),
              patch("pathlib.Path.lstat",return_value=SimpleNamespace(st_mode=stat.S_IFDIR|0o700,st_uid=0)),
              patch("os.open",return_value=99),patch("os.close"),patch("os.pread",return_value=bytes(1024))):
            with self.assertRaises(MountError): backend.mount("source",B,"/dev/sda")
        backend.lib.mount.assert_not_called()
    def test_no_mount_without_isolation(self):
        backend=self.backend(); backend.isolated=False
        with self.assertRaises(MountError): backend.mount("source",B,"/dev/sda")
        backend.lib.mount.assert_not_called()
    def test_unmount_owned_only(self):
        backend=self.backend()
        backend.owned=[Mounted("source",B,TARGET,42)]
        backend.lib.umount2.return_value=0
        with patch.object(backend,"entries",return_value=parse_mountinfo(mountline())):
            self.assertEqual(backend.close(),[])
        backend.lib.umount2.assert_called_once_with(os.fsencode(TARGET),0)
    def test_unmount_never_foreign(self):
        backend=self.backend();backend.owned=[Mounted("source",B,TARGET,42)]
        with patch.object(backend,"entries",return_value=parse_mountinfo(mountline(mid=43))):
            self.assertTrue(backend.close())
        backend.lib.umount2.assert_not_called()
