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


class Tracker:
    def __init__(self):
        self.base = self.previous = None
        self.base_at = self.previous_at = None
        self.events = []

    def sample(self, values, now, at=None):
        at = at or iso_now()
        result = {"sample_at": at, "sample_mono": now}
        if delta(values, values) is None:
            self.base = self.previous = None
            return result | {"state": "unknown", "events": list(self.events)}
        change = delta(self.previous, values)
        if change is None:
            self.base = self.previous = values
            self.base_at = self.previous_at = at
            return result | {"state": "baseline", "baseline_at": at, "events": list(self.events)}
        if any(change.values()):
            self.events.append({"from_at": self.previous_at, "to_at": at, **change})
            self.events = self.events[-32:]
        self.previous, self.previous_at = values, at
        return result | {"state": "observed", "baseline_at": self.base_at,
                         **delta(self.base, values), "interval": change,
                         "events": list(self.events)}
