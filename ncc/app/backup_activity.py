"""Bounded monotonic job windows shared between mount/backup and SMART workers.

A matching interval is only temporal correlation, never process attribution:
concurrent external I/O may still occur. Missing history is unclassified.
"""
from math import isfinite
from time import monotonic
from mount_state import RUN_DIR, read_state, write_state, iso_now

PATH=RUN_DIR/"backup-activity.json"
LIMIT=64
KINDS={"manual","scheduled","web","fixture","restore"}

def read_activity():
    return read_state(PATH)

def publish_activity(data):
    write_state(data,PATH)

def number(v):
    return type(v) in (int,float) and isfinite(v) and v>=0

class Journal:
    def __init__(self,writer=publish_activity,clock=monotonic):
        self.writer,self.clock=writer,clock
        self.coverage=self.clock()
        self.windows=[]
        self.active=None
        self.write()

    def write(self):
        self.writer({"coverage_from":self.coverage,"windows":list(self.windows),
                     "active":self.active})

    def begin(self,kind):
        if self.active is not None or kind not in KINDS:
            raise RuntimeError("Aktivitätsfenster nicht verfügbar.")
        self.active={"start":self.clock(),"kind":kind,"start_at":iso_now()}
        self.write()  # before any hardware command

    def end(self):
        if self.active is None:
            raise RuntimeError("Aktivitätsfenster fehlt.")
        self.windows.append(self.active|{"end":self.clock(),"end_at":iso_now()})
        self.active=None
        if len(self.windows)>LIMIT:
            self.coverage=self.windows[-LIMIT-1]["end"]
            self.windows=self.windows[-LIMIT:]
        self.write()

def scope(record,before,after):
    """Classify a complete passive sample interval, without touching devices."""
    if not number(before) or not number(after) or before>after or not isinstance(record,dict):
        return "unclassified"
    coverage=record.get("coverage_from")
    windows=record.get("windows")
    if not number(coverage) or before<coverage or not isinstance(windows,list) or len(windows)>LIMIT:
        return "unclassified"
    active=record.get("active")
    # An active window may outlive a crashed worker. Be conservative.
    if active is not None:
        return "unclassified"
    prev=coverage
    overlap=False
    for w in windows:
        if not isinstance(w,dict) or w.get("kind") not in KINDS:
            return "unclassified"
        start,end=w.get("start"),w.get("end")
        if not number(start) or not number(end) or not prev<=start<=end<=after:
            return "unclassified"
        prev=end
        if start<=after and end>=before:
            overlap=True
    return "backup_overlap" if overlap else "outside_ata"
