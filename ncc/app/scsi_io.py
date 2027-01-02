"""Read-only SCSI midlayer counters from sysfs, never an inquiry or device open.

Linux exposes atomic iorequest_cnt, iodone_cnt, and ioerr_cnt as hex.
These are aggregate counts, not a command trace or a spindle sensor.
"""
from pathlib import Path
import re
from block_io import SYS_BLOCK, _small_text
from inventory import NAME_RE
from mount_state import iso_now

FIELDS = ("iorequest_cnt", "iodone_cnt", "ioerr_cnt")
LABELS = ("requests", "completed", "errors")


def read_counters(binding, root=SYS_BLOCK):
    if not NAME_RE.fullmatch(binding.name) or binding.name in (".", ".."):
        raise ValueError("Invalid block name")
    directory = Path(root) / binding.name

    def confirm():
        if (_small_text(directory / "dev") != binding.major_minor
                or _small_text(directory / "diskseq") != str(binding.diskseq)):
            raise ValueError("SCSI identity changed")

    confirm()
    results = []
    for field in FIELDS:
        value = _small_text(directory / "device" / field)
        if not re.fullmatch(r"0x[0-9a-fA-F]{1,16}", value):
            raise ValueError("Unsupported SCSI counter format")
        results.append(int(value, 16))
    confirm()
    return tuple(results)


def delta(before, after):
    """No fictional zero on absence, mismatch, wrap, or reset."""
    if (before is None or after is None
            or len(before) != 3 or len(after) != 3
            or any(type(v) is not int or v < 0 for v in (*before, *after))
            or any(a < b for b, a in zip(before, after))):
        return None
    return dict(zip(LABELS, (a-b for b, a in zip(before, after))))


# Evidence of repeated outside-ATA activity, not a process identification.
# Nearby samples from one burst (e.g. at both tick and command start)
# must not by themselves trigger a "repeated" warning.
OUTSIDE_WINDOW_SECONDS = 7200
OUTSIDE_MIN_GAP_SECONDS = 60


class Tracker:
    def __init__(self):
        self.base = self.previous = None
        self.base_at = self.previous_at = self.previous_mono = None
        self.events = []
        self.outside_events = []
        self.outside_observed = False

    def outside(self, now, valid=True):
        self.outside_events = [e for e in self.outside_events
                               if 0 <= now-e["mono"] <= OUTSIDE_WINDOW_SECONDS]
        count=0
        last=None
        for e in self.outside_events:
            if last is None or e["mono"]-last >= OUTSIDE_MIN_GAP_SECONDS:
                count+=1
                last=e["mono"]
        state=("unknown" if not valid else "repeated" if count>=2 else
               "observed" if count else "quiet" if self.outside_observed else "baseline")
        return {"state":state,"windows":count if valid else None,
                "lookback_seconds":OUTSIDE_WINDOW_SECONDS,
                "last_at":self.outside_events[-1]["to_at"] if valid and self.outside_events else None}

    def sample(self, values, now, at=None, *, command_window=False, interval_scope=None):
        at = at or iso_now()
        result = {"sample_at": at, "sample_mono": now}
        if delta(values, values) is None:
            self.base = self.previous = None
            self.previous_mono=None
            self.outside_events=[]
            self.outside_observed=False
            return result | {"state": "unknown", "events": list(self.events),
                             "outside_ata":self.outside(now,False)}
        change = delta(self.previous, values)
        if change is None:
            self.base = self.previous = values
            self.base_at = self.previous_at = at
            self.previous_mono=now
            self.outside_events=[]
            self.outside_observed=False
            return result | {"state": "baseline", "baseline_at": at, "events": list(self.events),
                             "outside_ata":self.outside(now)}
        scope="ata_window" if command_window else (interval_scope or "outside_ata")
        if scope not in ("ata_window","outside_ata","backup_overlap","unclassified"):
            raise ValueError("Unbekannter SCSI-Messbereich.")
        if any(change.values()):
            self.events.append({"from_at": self.previous_at, "to_at": at, "scope":scope, **change})
            self.events = self.events[-32:]
        if scope=="outside_ata":
            # Immediate pre-command resampling is not a meaningful quiet window.
            if now-self.previous_mono >= OUTSIDE_MIN_GAP_SECONDS or change["requests"]:
                self.outside_observed=True
            # Completions/errors alone could belong to earlier commands;
            # only new requests count as evidence of outside activity.
            if change["requests"]:
                self.outside_events.append({"mono":now,"to_at":at})
                self.outside_events=self.outside_events[-64:]
        self.previous, self.previous_at, self.previous_mono = values, at, now
        return result | {"state": "observed", "baseline_at": self.base_at,
                         **delta(self.base, values), "interval": change,
                         "interval_scope":scope,"events": list(self.events),
                         "outside_ata":self.outside(now)}
