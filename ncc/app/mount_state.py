"""One-way, root-owned telemetry. Independent of the bounded web request pipe."""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
import json
import math
import os
import stat
import tempfile

from mount_core import Binding, MountError

RUN_DIR = Path("/run/ncc")
STATE_PATH = RUN_DIR / "mount-state.json"
MAX_STATE = 65536

def iso_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def state_record(state: str, message: str, roles=None):
    return {"state": state, "message": message, "heartbeat_mono": monotonic(),
            "checked_at": iso_now(), "roles": roles or {}}

def write_state(state: dict, path: Path = STATE_PATH):
    # A private/root-owned directory; the unprivileged HTTP process cannot write.
    raw = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
    if len(raw) > MAX_STATE:
        raise RuntimeError("Mountdiagnose zu groß")
    fd, temp = tempfile.mkstemp(prefix=".mount-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(raw)
            os.fchmod(file.fileno(), 0o644)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def read_state(path: Path = STATE_PATH) -> dict:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
                return {}
            raw = f.read(MAX_STATE + 1)
        if len(raw) > MAX_STATE:
            return {}
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}

def fresh(value, now, max_age):
    return (type(value) in (float, int) and math.isfinite(value)
            and 0 <= now - value <= max_age)

def checked_capacity(record, config, matches, now: float) -> tuple[str, str, dict]:
    """Fail closed if any role, telemetry heartbeat or cached measurement is invalid.
    Return only public-safe values; raw privileged diagnostics remain admin-only.
    """
    if not config.mount_enabled:
        return "disabled", "Einbindung deaktiviert.", {}
    if config.error:
        return "error", "Konfiguration ungültig.", {}
    if not isinstance(record, dict) or not record:
        return "unknown", "Keine bestätigte Einbindungsdiagnose.", {}
    state = record.get("state")
    message = str(record.get("message", ""))[:1000]
    if state in ("starting", "error", "stopped", "disabled", "backup_running"):
        return state, message, {}
    if state != "mounted" or not fresh(record.get("heartbeat_mono"), now,
                                       config.scan_interval_minutes * 60 + 120):
        return "unknown", "Einbindungsprüfung fehlt oder ist veraltet.", {}
    roles = record.get("roles")
    if not isinstance(roles, dict):
        return "unknown", "Einbindungsdiagnose unvollständig.", {}
    output = {}
    for role, m in zip(("source", "backup"), matches):
        row = roles.get(role)
        if m.state != "detected" or not m.partition or not isinstance(row, dict):
            return "error", "Laufwerkszuordnung nicht mehr bestätigt.", {}
        try:
            binding = asdict(Binding.from_partition(m.partition))
        except MountError:
            return "error", "Laufwerksgeneration nicht mehr bestätigt.", {}
        if row.get("binding") != binding or type(row.get("mount_id")) is not int or row["mount_id"] <= 0:
            return "error", "Laufwerks- oder Mount-Identität geändert.", {}
        writable=row.get("writable",False)
        if type(writable) is not bool or (writable and (role!="source" or
                not getattr(config,"smb_enabled",False) or not getattr(config,"smb_write_enabled",False))):
            return "error","Unzulässiger Schreibmount.",{}
        if not fresh(row.get("measured_mono"), now,
                     config.capacity_interval_hours * 3600 + config.scan_interval_minutes * 60 + 120):
            return "unknown", "Speicherplatzmessung veraltet.", {}
        keys = ("total_bytes", "free_bytes", "used_bytes", "reserved_bytes")
        values = [row.get(k) for k in keys]
        if (any(type(v) is not int or v < 0 for v in values)
                or values[0] <= 0 or sum(values[1:]) != values[0]
                or (m.partition.size_bytes is not None and values[0] > m.partition.size_bytes)
                or not isinstance(row.get("measured_at"), str)):
            return "unknown", "Speicherplatzmessung nicht plausibel.", {}
        output[role] = dict(zip(keys, values)) | {"measured_at": row["measured_at"]}
    return "mounted", ("Produktiv-HDD im SMB-Schreibtest, Backup schreibgeschützt." if roles["source"].get("writable") else "Beide HDDs schreibgeschützt eingebunden und gemessen."), output
