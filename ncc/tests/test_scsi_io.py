"""Fake sysfs only: no device opening, no hardware necessary."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from mount_core import Binding
from scsi_io import FIELDS, delta, read_counters, Tracker
import scsi_io

class ReaderTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.node=self.root/"sdb"
        self.dev=self.node/"device"
        self.dev.mkdir(parents=True)
        self.binding=Binding("uuid","8:16","fake",31,"sdb")
        (self.node/"dev").write_text("8:16\n")
        (self.node/"diskseq").write_text("31\n")
        for field,value in zip(FIELDS,("0x10","0xf","0x0")):
            (self.dev/field).write_text(value+"\n")

    def test_hex_counters(self):
        self.assertEqual(read_counters(self.binding,self.root),(16,15,0))

    def test_missing_counter_not_zero(self):
        (self.dev/FIELDS[2]).unlink()
        with self.assertRaises(OSError):
            read_counters(self.binding,self.root)

    def test_invalid_counter_not_zero(self):
        for value in ("bad","-1","0x","0x"+"1"*17):
            (self.dev/FIELDS[0]).write_text(value)
            with self.assertRaises(ValueError):
                read_counters(self.binding,self.root)

    def test_wrong_device(self):
        for b in (replace(self.binding,diskseq=32),replace(self.binding,major_minor="8:0"),
                  replace(self.binding,name="..")):
            with self.assertRaises(ValueError):
                read_counters(b,self.root)

    def test_identity_change(self):
        original=scsi_io._small_text
        def read(p):
            x=original(p)
            if p.name==FIELDS[0]:
                (self.node/"diskseq").write_text("32")
            return x
        with patch("scsi_io._small_text",side_effect=read),self.assertRaises(ValueError):
            read_counters(self.binding,self.root)

class TrackerTests(unittest.TestCase):
    def test_sample_and_activity_window(self):
        t=Tracker()
        self.assertEqual(t.sample((4,4,0),0,"a")["state"],"baseline")
        s=t.sample((6,5,1),300,"b")
        self.assertEqual((s["requests"],s["completed"],s["errors"]),(2,1,1))
        self.assertEqual(s["events"],[{"from_at":"a","to_at":"b","scope":"outside_ata","requests":2,"completed":1,"errors":1}])
        s=t.sample((6,5,1),600,"c")
        self.assertEqual(s["interval"],{"requests":0,"completed":0,"errors":0})
        self.assertEqual(len(s["events"]),1)

    def test_reset_and_missing(self):
        t=Tracker()
        t.sample((4,4,0),0)
        self.assertEqual(t.sample((1,1,0),300)["state"],"baseline")
        self.assertEqual(t.sample(None,600)["state"],"unknown")
        self.assertEqual(t.sample((3,3,0),900)["state"],"baseline")
        self.assertIsNone(delta((5,5,0),(2,2,0)))

    def test_event_history_bounded(self):
        t=Tracker()
        for i in range(80):
            s=t.sample((i,i,0),300*i)
        self.assertEqual(len(s["events"]),32)
        self.assertEqual(s["requests"],79)

    def test_command_windows_are_not_outside_activity(self):
        t=Tracker()
        t.sample((0,0,0),0,"a")
        for i in range(1,4):
            t.sample((5*(i-1),5*(i-1),0),300*i)
            s=t.sample((5*i,5*i,0),300*i+1,command_window=True)
            self.assertEqual(s["interval_scope"],"ata_window")
            self.assertEqual(s["outside_ata"]["state"],"quiet")
        self.assertEqual(s["requests"],15)

    def test_two_distinct_outside_windows_and_expiry(self):
        t=Tracker()
        t.sample((0,0,0),0,"start")
        a=t.sample((5,5,0),300,"first")
        self.assertEqual(a["outside_ata"]["state"],"observed")
        # A burst split between tick and pre-command sampling is not repeated.
        b=t.sample((6,6,0),301,"same")
        self.assertEqual(b["outside_ata"]["windows"],1)
        c=t.sample((11,11,0),900,"later")
        self.assertEqual(c["outside_ata"]["state"],"repeated")
        self.assertEqual(c["outside_ata"]["windows"],2)
        d=t.sample((11,11,0),8101,"expired")
        self.assertEqual(d["outside_ata"]["state"],"quiet")

    def test_completions_without_requests_are_not_outside_activity(self):
        t=Tracker()
        t.sample((5,0,0),0)
        s=t.sample((5,5,1),300)
        self.assertEqual(s["outside_ata"]["state"],"quiet")

    def test_reset_or_unavailable_clears_outside_evidence(self):
        t=Tracker()
        t.sample((0,0,0),0)
        t.sample((5,5,0),300)
        t.sample((10,10,0),600)
        self.assertEqual(t.sample(None,700)["outside_ata"]["state"],"unknown")
        self.assertEqual(t.sample((10,10,0),800)["outside_ata"]["state"],"baseline")
        t.sample((20,20,0),900)
        self.assertEqual(t.sample((1,1,0),1000)["outside_ata"]["state"],"baseline")

    def test_invalid_delta(self):
        for a,b in [(None,(0,0,0)),((0,0,0),None),((0,0),(0,0)),((True,0,0),(1,0,0))]:
            self.assertIsNone(delta(a,b))
