import sys
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from inventory import scan, match_pair, match_role, normalize_uuid

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'

class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sys = self.root / 'class' / 'block'
        self.db = self.root / 'udev'
        self.sys.mkdir(parents=True)
        self.db.mkdir()
    def disk(self, name, number, uuid, *, usb=True, fs='ext4', part=1, db=True):
        base = self.root / 'devices' / ('usb1' if usb else 'pci1') / name
        base.mkdir(parents=True, exist_ok=True)
        (base / 'dev').write_text(f'8:{number}')
        p = base / f'{name}{part}'
        p.mkdir()
        (p / 'partition').write_text(str(part))
        (p / 'dev').write_text(f'8:{number+part}')
        (p / 'size').write_text('3906250000')
        (self.sys / p.name).symlink_to(p)
        if db:
            (self.db / f'b8:{number+part}').write_text(f'E:ID_FS_UUID={uuid}\nE:ID_FS_TYPE={fs}\n')
    def whole_disk(self, name, number, uuid=None, *, usb=True, fs="ext4", db=True,
                   partition_table=None, label="TEST", sectors=976773168):
        # Match the actual HAOS topology: USB ancestry and ATA transport.
        disk = self.root / "devices" / "platform" / ("usb3" if usb else "pci1") / "host0" / "block" / name
        disk.mkdir(parents=True)
        (disk / "dev").write_text(f"8:{number}")
        (disk / "uevent").write_text("DEVTYPE=disk\n")
        (disk / "size").write_text(str(sectors))
        (self.sys / name).symlink_to(disk)
        if db:
            props = "E:ID_BUS=ata\nE:ID_MODEL=WD_TEST\n"
            if fs:
                props += f"E:ID_FS_TYPE={fs}\n"
            if uuid:
                props += f"E:ID_FS_UUID={uuid}\n"
            props += f"E:ID_FS_LABEL={label}\n"
            if partition_table:
                props += f"E:ID_PART_TABLE_TYPE={partition_table}\n"
            (self.db / f"b8:{number}").write_text(props)
        return disk

    def add_child(self, disk, number, uuid, fs="ext4"):
        name = disk.name + "1"
        part = disk / name
        part.mkdir()
        (part / "dev").write_text(f"8:{number}")
        (part / "partition").write_text("1")
        (part / "uevent").write_text("DEVTYPE=partition\n")
        (part / "size").write_text("100000000")
        (self.sys / name).symlink_to(part)
        (self.db / f"b8:{number}").write_text(f"E:ID_FS_UUID={uuid}\nE:ID_FS_TYPE={fs}\n")

    def test_two_whole_disk_filesystems_with_ata_bus(self):
        self.whole_disk("sda", 0, A, label="DEMO_SOURCE")
        self.whole_disk("sdb", 16, B, label="DEMO_BACKUP", sectors=3907029168)
        inv = self.inventory()
        a, b = match_pair(A, B, inv)
        self.assertEqual((a.state, b.state), ("detected", "detected"))
        self.assertEqual((a.partition.device_type, b.partition.device_type), ("disk", "disk"))
        self.assertEqual((a.partition.name, b.partition.name), ("sda", "sdb"))
        self.assertEqual(a.partition.label, "DEMO_SOURCE")
        self.assertEqual(a.partition.size_bytes, 976773168 * 512)
        self.assertEqual(b.partition.size_bytes, 3907029168 * 512)
        self.assertNotEqual(a.partition.physical_key, b.partition.physical_key)

    def test_host_ata_metadata_is_diagnostic_not_identity(self):
        self.whole_disk("sda",0,A)
        self.whole_disk("sdb",16,B)
        for number,extra in ((0,"E:ID_ATA=1\n"),(16,"E:ID_ATA=0\nE:ID_ATA_SMART_ACCESS=none\n")):
            path=self.db/f"b8:{number}"
            path.write_text(path.read_text()+extra)
        a,b=match_pair(A,B,self.inventory())
        self.assertEqual((a.state,b.state),("detected","detected"))
        self.assertEqual(a.partition.udev_ata,"enabled")
        self.assertEqual(b.partition.udev_ata,"disabled")
        self.assertEqual(b.partition.udev_smart_access,"none")
        self.assertEqual(a.partition.udev_smart_access,"unknown")

    def test_whole_disk_with_partitioned_backup(self):
        self.whole_disk("sda", 0, A)
        b_disk = self.whole_disk("sdb", 16, fs="", partition_table="gpt")
        self.add_child(b_disk, 17, B)
        inv = self.inventory()
        a,b = match_pair(A,B,inv)
        self.assertEqual((a.state,b.state),("detected","detected"))
        self.assertEqual((a.partition.device_type,b.partition.device_type),("disk","partition"))
        self.assertEqual(len(inv.partitions),2) # normal parent not a filesystem

    def test_whole_disk_duplicate_uuid(self):
        self.whole_disk("sda",0,A)
        self.whole_disk("sdb",16,A)
        self.assertEqual(match_role(A,self.inventory()).state,"ambiguous")

    def test_whole_disk_duplicate_with_partition(self):
        self.whole_disk("sda",0,A)
        self.disk("sdb",16,A)
        self.assertEqual(match_role(A,self.inventory()).state,"ambiguous")

    def test_whole_internal_disk_rejected(self):
        self.whole_disk("sda",0,A,usb=False)
        self.assertEqual(match_role(A,self.inventory()).state,"invalid")

    def test_whole_internal_duplicate_rejected(self):
        self.whole_disk("sda",0,A)
        self.whole_disk("sdb",16,A,usb=False)
        self.assertEqual(match_role(A,self.inventory()).state,"ambiguous")

    def test_whole_non_ext4_rejected(self):
        self.whole_disk("sda",0,A,fs="xfs")
        self.assertEqual(match_role(A,self.inventory()).state,"invalid")

    def test_whole_without_udev_not_guessed(self):
        self.whole_disk("sda",0,A,db=False)
        inv=self.inventory()
        self.assertEqual(len(inv.partitions),1)
        self.assertIsNone(inv.partitions[0].uuid)
        self.assertEqual(match_role(A,inv).state,"unknown")

    def test_whole_ext4_with_table_signature_rejected(self):
        self.whole_disk("sda",0,A,partition_table="gpt")
        self.assertEqual(match_role(A,self.inventory()).state,"invalid")

    def test_whole_with_child_overlap_rejected(self):
        disk=self.whole_disk("sda",0,A)
        self.add_child(disk,1,B)
        inv=self.inventory()
        self.assertTrue(all(p.layout_conflict for p in inv.partitions))
        self.assertEqual([x.state for x in match_pair(A,B,inv)],["invalid"]*2)

    def test_whole_disk_no_filesystem_visible_not_assigned(self):
        self.whole_disk("sda",0,fs="")
        inv=self.inventory()
        self.assertEqual(len(inv.partitions),1)
        self.assertEqual(match_role(A,inv).state,"missing")

    def test_whole_disk_unknown_peer_blocks_match(self):
        self.whole_disk("sda",0,A)
        self.whole_disk("sdb",16,db=False)
        self.assertEqual(match_role(A,self.inventory()).state,"unknown")

    def inventory(self):
        return scan(self.sys, self.db)
    def test_valid_pair(self):
        self.disk('sda', 0, A)
        self.disk('sdb', 16, B)
        a,b = match_pair(A.upper(), B, self.inventory())
        self.assertEqual((a.state,b.state), ('detected','detected'))
        self.assertEqual(a.partition.size_bytes, 2000000000000)
    def test_same_disk(self):
        self.disk('sda', 0, A)
        self.disk('sda', 0, B, part=2)
        self.assertEqual([x.state for x in match_pair(A,B,self.inventory())], ['invalid']*2)
    def test_duplicate_uuid(self):
        self.disk('sda', 0, A)
        self.disk('sdb', 16, A)
        self.assertEqual(match_role(A,self.inventory()).state,'ambiguous')
    def test_duplicate_across_non_usb(self):
        self.disk('sda', 0, A)
        self.disk('sdb', 16, A, usb=False)
        self.assertEqual(match_role(A,self.inventory()).state,'ambiguous')
    def test_internal_disk_rejected(self):
        self.disk('sda', 0, A, usb=False)
        self.assertEqual(match_role(A,self.inventory()).state,'invalid')
    def test_non_ext4_rejected(self):
        self.disk('sda', 0, A, fs='ntfs')
        self.assertEqual(match_role(A,self.inventory()).state,'invalid')
    def test_missing(self):
        self.disk('sda', 0, A)
        self.assertEqual(match_role(B,self.inventory()).state,'missing')
    def test_incomplete_db(self):
        self.disk('sda', 0, A, db=False)
        self.assertEqual(match_role(A,self.inventory()).state,'unknown')
    def test_unknown_usb_blocks_positive_match(self):
        self.disk('sda', 0, A)
        self.disk('sdb', 16, B, db=False)
        self.assertEqual(match_role(A,self.inventory()).state,'unknown')
    def test_missing_db_directory(self):
        self.db.rmdir()
        self.assertEqual(match_role(A,self.inventory()).state,'unknown')
    def test_missing_sysfs(self):
        self.sys.rmdir()
        self.assertFalse(self.inventory().sysfs_ok)
    def test_uuid_not_device_name(self):
        self.disk('sdb', 16, A)
        self.disk('sda', 0, B)
        a,b=match_pair(A,B,self.inventory())
        self.assertEqual((a.partition.name,b.partition.name),('sdb1','sda1'))
    def test_invalid_config(self):
        self.disk('sda', 0, A)
        self.assertEqual(match_role('sda1',self.inventory()).state,'invalid')
        self.assertEqual(match_role('',self.inventory()).state,'unconfigured')
        self.assertEqual([x.state for x in match_pair(A,A,self.inventory())], ['invalid']*2)
        self.assertIsNone(normalize_uuid('00000000-0000-0000-0000-000000000000'))

if __name__ == '__main__':
    unittest.main()
