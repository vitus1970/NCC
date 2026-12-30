"""No storage hardware needed: fake sysfs, snapshots, discontinuities."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from dataclasses import replace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import block_io
from block_io import Tracker, parse_stat, read_counters, observation
from mount_core import Binding

ZERO=(0,)*17
def counters(**fields):
    vals=list(ZERO)
    for k,v in fields.items():
        vals[block_io.FIELDS.index(k)]=v
    return tuple(vals)


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.node=self.root/"sda"
        self.node.mkdir()
        self.b=Binding("uuid","8:0","fake",42,"sda")
        (self.node/"dev").write_text("8:0\n")
        (self.node/"diskseq").write_text("42\n")
        (self.node/"stat").write_text(" ".join(str(i) for i in range(17)))

    def test_reads_kernel_only(self):
        self.assertEqual(read_counters(self.b,self.root),tuple(range(17)))

    def test_bad_layout(self):
        for fmt in ("0 "*11,"0 "*15,"0 "*18,"-1 "+"0 "*16,
                    "x "+"0 "*16,"9"*21+" "+"0 "*16,"² "+"0 "*16):
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                parse_stat(fmt)

    def test_wrong_device_or_generation(self):
        for b in (replace(self.b,diskseq=99),replace(self.b,major_minor="8:16"),replace(self.b,name="..")):
            with self.assertRaises(ValueError):
                read_counters(b,self.root)

    def test_identity_change_during_sample(self):
        orig=block_io._small_text
        def read(p):
            x=orig(p)
            if p.name=="stat":
                (self.node/"diskseq").write_text("99")
            return x
        with patch("block_io._small_text",side_effect=read),self.assertRaises(ValueError):
            read_counters(self.b,self.root)

    def test_missing_stats(self):
        (self.node/"stat").unlink()
        with self.assertRaises(OSError):
            read_counters(self.b,self.root)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.t=Tracker()

    def test_baseline_not_zero_comparison(self):
        s=self.t.sample(counters(reads=30),0,timer_baseline=True)
        self.assertEqual(s["state"],"baseline")
        self.assertNotIn("reads",s)
        self.assertEqual(s["scope"],"timer")

    def test_quiet_after_ack(self):
        self.t.sample(counters(writes=25),0,timer_baseline=True)
        s=self.t.sample(counters(writes=25),7200)
        self.assertEqual((s["writes"],s["quiet_seconds"],s["duration_seconds"]),(0,7200,7200))
        self.assertFalse(s["interval_activity"])
        self.assertEqual(observation("active_idle","applied",s,30),"active_after_target")
        self.assertEqual(observation("standby","applied",s,30),"standby_reported")

    def test_changed_counters_and_conservative_quiet_window(self):
        self.t.sample(ZERO,0,timer_baseline=True)
        v=counters(reads=3,read_sectors=8,writes=1,write_sectors=2,flushes=1,discards=1)
        s=self.t.sample(v,1800)
        self.assertEqual((s["reads"],s["read_bytes"],s["writes"],s["written_bytes"],s["flushes"],s["discards"]),(3,4096,1,1024,1,1))
        self.assertTrue(s["interval_activity"])
        self.assertEqual(s["quiet_seconds"],0)
        self.assertEqual(observation("active_idle","applied",s,30),"activity")
        s=self.t.sample(v,3600)
        self.assertEqual(s["quiet_seconds"],1800)
        self.assertEqual(s["reads"],3)

    def test_flush_only_and_in_flight(self):
        self.t.sample(ZERO,0)
        s=self.t.sample(counters(flushes=1),1800)
        self.assertTrue(s["interval_activity"])
        s=self.t.sample(counters(flushes=1,in_flight=1),3600)
        self.assertEqual(s["quiet_seconds"],0)
        s=self.t.sample(counters(flushes=1),5400)
        self.assertTrue(s["interval_activity"])
        self.assertEqual(s["quiet_seconds"],0)

    def test_partial_counter_reset_rebases(self):
        self.t.sample(counters(reads=20,writes=5),0,timer_baseline=True)
        s=self.t.sample(counters(reads=19,writes=6),1800)
        self.assertEqual((s["state"],s["scope"],s["baseline_reason"]),("baseline","sample","counter_reset"))
        self.assertNotIn("writes",s)

    def test_gap_cannot_claim_timer_baseline(self):
        self.t.sample(ZERO,0,timer_baseline=True)
        s=self.t.sample(None,1800)
        self.assertEqual(s["state"],"unknown")
        s=self.t.sample(ZERO,3600)
        self.assertEqual((s["state"],s["scope"]),("baseline","sample"))
        self.assertEqual(observation("active_idle","applied",s,30),"waiting")

    def test_clock_reversal_rebases(self):
        self.t.sample(ZERO,100)
        self.assertEqual(self.t.sample(ZERO,50)["state"],"baseline")

    def test_timer_ack_new_baseline(self):
        self.t.sample(ZERO,0)
        self.t.sample(counters(reads=5),30)
        self.t.sample(counters(reads=6),31,timer_baseline=True)
        s=self.t.sample(counters(reads=6),1831)
        self.assertEqual((s["scope"],s["reads"],s["quiet_seconds"]),("timer",0,1800))

    def test_observation_unknown_and_not_applied(self):
        self.assertEqual(observation("unknown","applied",{},30),"unknown")
        self.assertEqual(observation("active_idle","applied",{},30),"unknown")
        self.assertEqual(observation("active_idle","pending",{},30),"timer_not_applied")


if __name__=="__main__":
    unittest.main()
