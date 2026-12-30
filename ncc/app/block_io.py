"""Passive Linux block-layer statistics; never opens a block device.

Counters do not cover every ATA/SCSI passthrough command, and zero deltas
do not establish mechanical standby. A detected gap/reset starts a new baseline.
"""
from pathlib import Path
import math
from inventory import NAME_RE
from mount_state import iso_now

SYS_BLOCK = Path("/sys/class/block")
FIELDS = ("reads", "read_merges", "read_sectors", "read_ms",
          "writes", "write_merges", "write_sectors", "write_ms",
          "in_flight", "io_ms", "queue_ms", "discards", "discard_merges",
          "discard_sectors", "discard_ms", "flushes", "flush_ms")
CUMULATIVE = tuple(i for i in range(len(FIELDS)) if i != 8)


def _small_text(path):
    with path.open("r", encoding="ascii") as f:
        data = f.read(1025)
    if len(data) > 1024:
        raise ValueError("Kernel-Zähler zu lang")
    return data.strip()


def parse_stat(text):
    parts = text.split()
    # HAOS/Linux modern whole-disk format: require all counters, never
    # substitute zero for missing discard/flush counts.
    if len(parts) != 17 or any(not p.isascii() or not p.isdecimal() or len(p) > 20 for p in parts):
        raise ValueError("Block-I/O-Zählerformat nicht unterstützt")
    values = tuple(int(p) for p in parts)
    if any(v > 2**64 - 1 for v in values):
        raise ValueError("Block-I/O-Zähler außerhalb des Wertebereichs")
    return values


def read_counters(binding, root=SYS_BLOCK):
    if not NAME_RE.fullmatch(binding.name) or binding.name in (".",".."):
        raise ValueError("Ungültiger Blockgerätename")
    directory = root / binding.name

    def confirm():
        if (_small_text(directory / "dev") != binding.major_minor
                or _small_text(directory / "diskseq") != str(binding.diskseq)):
            raise ValueError("Block-I/O-Geräteidentität geändert")

    confirm()
    values = parse_stat(_small_text(directory / "stat"))
    confirm()
    return values


class Tracker:
    def __init__(self):
        self.base = self.previous = None
        self.base_at = self.base_mono = self.previous_mono = None
        self.quiet_since = None
        self.scope = "sample"

    def reset(self):
        self.__init__()

    def sample(self, values, now, at=None, *, timer_baseline=False):
        at = at or iso_now()
        if values is None:
            self.reset()
            return {"state": "unknown", "sample_at": at, "sample_mono": now}
        if (len(values) != 17 or not math.isfinite(now)
                or any(type(v) is not int or v < 0 for v in values)):
            return self.sample(None, now, at)
        if timer_baseline:
            self.reset()
            self.scope = "timer"
        reason = "timer" if timer_baseline else "initial"
        if self.previous is not None and (now < self.previous_mono or
                any(values[i] < self.previous[i] for i in CUMULATIVE)):
            self.reset()
            reason = "counter_reset"
        if self.base is None:
            self.base = self.previous = values
            self.base_at, self.base_mono = at, now
            self.previous_mono = now
            self.quiet_since = None if values[8] else now
            return {"state": "baseline", "scope": self.scope,
                    "baseline_reason": reason, "baseline_at": at,
                    "sample_at": at, "sample_mono": now, "in_flight": values[8]}
        delta = [values[i] - self.base[i] for i in range(17)]
        changed = (any(values[i] != self.previous[i] for i in CUMULATIVE)
                   or bool(values[8]) or bool(self.previous[8]))
        # Last activity is known only to have occurred in the previous
        # measurement window; never invent an exact access timestamp.
        if changed or self.quiet_since is None:
            self.quiet_since = None if values[8] else now
        quiet = int(now - self.quiet_since) if self.quiet_since is not None else 0
        row = {"state": "observed", "scope": self.scope,
               "baseline_at": self.base_at, "sample_at": at, "sample_mono": now,
               "duration_seconds": int(now - self.base_mono),
               "interval_seconds": int(now - self.previous_mono),
               "quiet_seconds": quiet, "interval_activity": changed,
               "reads": delta[0], "read_bytes": delta[2] * 512,
               "writes": delta[4], "written_bytes": delta[6] * 512,
               "discards": delta[11], "flushes": delta[15],
               "in_flight": values[8]}
        self.previous, self.previous_mono = values, now
        return row


def observation(power, timer_state, io, target_minutes):
    """Classify a measured ATA response using the sample BEFORE the query."""
    if power == "standby":
        return "standby_reported"
    if power != "active_idle":
        return "unknown"
    if timer_state != "applied":
        return "timer_not_applied"
    if io.get("state") == "baseline":
        return "waiting"
    if io.get("state") != "observed":
        return "unknown"
    if io["in_flight"] or io["interval_activity"]:
        return "activity"
    if io["quiet_seconds"] >= target_minutes * 60:
        return "active_after_target"
    return "waiting"
