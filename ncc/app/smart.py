"""Fixed SMART/ATA commands and conservative parsing. No HTTP or disk writes."""
from __future__ import annotations
from dataclasses import dataclass
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from mount_core import Binding, LinuxBackend, OPEN_FLAGS, MountError

SMARTCTL = "/usr/sbin/smartctl"
SKIP, UNSUPPORTED = 196, 197
METRICS = ("temperature_c", "power_on_hours", "reallocated", "pending", "uncorrectable")
POWER_LABELS = {"active_idle":"Aktiv / Idle", "standby":"Standby", "unknown":"Unbekannt",
                "unsupported":"Nicht unterstützt", "disabled":"Deaktiviert"}
SMART_LABELS = {"ok":"SMART ohne erkannte Auffälligkeit", "warning":"SMART-Warnung",
                "critical":"SMART-Fehler", "unknown":"Nicht bestätigt",
                "disabled":"Deaktiviert", "stale":"Messung veraltet"}


def timer_code(minutes):
    # ATA standby timer encoding: 1..240 = 5 s; 241..251 = 30 min steps.
    if type(minutes) is int:
        if 1 <= minutes <= 20:
            return minutes * 12
        if 30 <= minutes <= 330 and minutes % 30 == 0:
            return 240 + minutes // 30
    raise ValueError("Standby-Zeit: 1–20 Minuten oder 30–330 Minuten in 30-Minuten-Schritten.")


def argv(operation, fd, minutes=None):
    cmd = [SMARTCTL, "--json=o", "-d", "sat", "-n", f"standby,{SKIP},{UNSUPPORTED}"]
    if operation == "backup_full":
        # Only an explicitly authorized backup may wake a disk.
        cmd = [SMARTCTL, "--json=o", "-d", "sat", "-n", "never"]
    if operation in ("full", "backup_full"):
        cmd += ["-H", "-A", "-i"]
    elif operation == "timer":
        cmd += ["-i", "-s", f"standby,{timer_code(minutes)}"]
    elif operation == "standby_now":
        cmd += ["-s", "standby,now"]
    elif operation != "power":
        raise ValueError("Unzulässige Hardwareoperation.")
    return cmd + [f"/proc/self/fd/{fd}"]


def number(value, maximum=2**64-1):
    return value if type(value) is int and 0 <= value <= maximum else None


def as_dict(v):
    return v if isinstance(v, dict) else {}


@dataclass(frozen=True)
class Reading:
    power: str
    level: str = "unknown"
    values: dict | None = None
    detail: str = ""
    timer_ok: bool = False
    standby_ok: bool = False


def bounded_diagnostic(messages, output=""):
    """Keep smartctl warnings/errors for the admin, not raw reports or device data."""
    selected = []
    def add(line):
        if not isinstance(line,str):
            return
        line = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line).strip()[:240]
        if line and line not in selected and len(selected)<4:
            selected.append(line)
    if isinstance(messages,list):
        for msg in messages:
            if isinstance(msg,dict) and msg.get("severity") in ("error","warning"):
                add(msg.get("string"))
    for line in output.splitlines():
        if re.search(r"invalid|unrecognized|not recognized|unknown device|failed|denied|not supported|not implemented|missing|error|unknown value|cannot|unable|argument required|cannot open",line,re.I):
            add(line)
    return (" – " + " / ".join(selected)) if selected else ""


def failure_diagnostic(raw):
    """Diagnostic for preflight failure or non-JSON smartctl output."""
    try:
        data=json.loads(raw)
    except (ValueError,UnicodeError):
        return bounded_diagnostic([],raw[:4096].decode("utf-8",errors="replace"))
    meta=as_dict(as_dict(data).get("smartctl"))
    lines=meta.get("output")
    output="\n".join(x for x in lines if isinstance(x,str)) if isinstance(lines,list) else ""
    return bounded_diagnostic(meta.get("messages"),output)


def parse(data, rc, operation):
    """Return only explicit evidence; absent/failed metrics are never zero."""
    if not isinstance(data, dict) or type(rc) is not int or not 0 <= rc <= 255:
        return Reading("unknown", detail="SMART-Ausgabe nicht lesbar.")
    meta = as_dict(data.get("smartctl"))
    if meta.get("exit_status") != rc:
        return Reading("unknown", detail="SMART-Exitstatus nicht bestätigt.")
    raw = meta.get("output")
    output = "\n".join(x for x in raw if isinstance(x,str)) if isinstance(raw,list) else ""
    messages = meta.get("messages")
    if isinstance(messages,list):
        output += "\n" + "\n".join(str(x.get("string","")) for x in messages if isinstance(x,dict))
    diagnostic = bounded_diagnostic(messages, output)
    power_json = as_dict(data.get("power_mode"))
    name = str(power_json.get("name", "")).upper()
    if rc == UNSUPPORTED:
        return Reading("unsupported", detail="Power-Mode-Abfrage nicht unterstützt; keine ungeprüfte Folgeabfrage."+diagnostic)
    if rc == SKIP:
        if re.search(r"Device is in STANDBY(?:_Y| \(OS\))? mode", output, re.I) or name in ("STANDBY","STANDBY_Y"):
            return Reading("standby", detail="Standby erkannt; weitere ATA-Abfragen übersprungen.")
        return Reading("unknown", detail="Energiesparzustand nicht eindeutig; weitere ATA-Abfragen übersprungen.")
    if operation == "standby_now":
        # The command's acknowledgment is not a post-command power reading.
        # Do not publish a pre-command ACTIVE/IDLE report as current.
        accepted = rc == 0 and bool(re.search(r"(?m)^Device placed in STANDBY mode\s*$", output))
        return Reading("unknown", detail="Standby-Befehl angenommen; Spindelzustand nicht bestätigt."
                       if accepted else "Direkter Standby-Befehl nicht bestätigt."+diagnostic,
                       standby_ok=accepted)
    # A true SMART error can coexist with a successful power check.
    if re.search(r"(?m)^(?:Device is in (?:ACTIVE or IDLE|ACTIVE|IDLE(?:_[ABC])?) mode|Power mode (?:is|was):\s+(?:ACTIVE or IDLE|ACTIVE|IDLE(?:_[ABC])?))\s*$", output, re.I) or name in ("ACTIVE","IDLE","ACTIVE OR IDLE","ACTIVE/IDLE","IDLE_A","IDLE_B","IDLE_C"):
        power = "active_idle"
    else:
        power = "unknown"
    if rc & 7:
        # Even with partial errors, a positive failure indication must not be hidden.
        if operation in ("full", "backup_full") and (rc & 24 or as_dict(data.get("smart_status")).get("passed") is False):
            return Reading(power, "critical", detail="SMART meldet einen Fehler; Abfrage unvollständig.")
        if rc & 1:
            return Reading("unknown", detail=f"smartctl Aufruf-/Initialisierungsfehler (Exit {rc})."+diagnostic)
        return Reading(power, detail=f"SMART-Befehl fehlgeschlagen oder unvollständig (Exit {rc})."+diagnostic)
    if power != "active_idle" and operation != "backup_full":
        return Reading(power, detail="Aktiver Energiezustand nicht eindeutig bestätigt."+diagnostic)
    if operation == "power":
        return Reading(power, detail="Energiezustand gemessen.")
    if operation == "timer":
        accepted=rc == 0 and bool(re.search(r"(?m)^Standby timer set to ",output))
        return Reading(power, detail="Standby-Timer-Befehl bestätigt." if accepted else "Standby-Timer nicht bestätigt."+diagnostic,
                       timer_ok=accepted)
    attributes = as_dict(data.get("ata_smart_attributes")).get("table")
    vals = {}
    if isinstance(attributes,list):
        for row in attributes:
            if not isinstance(row,dict):
                continue
            aid = row.get("id")
            if type(aid) is int and aid in (5,197,198):
                vals.setdefault(aid,[]).append(number(as_dict(row.get("raw")).get("value")))
    def attr(aid):
        v = vals.get(aid, [])
        return v[0] if len(v)==1 else None
    values = {"temperature_c":number(as_dict(data.get("temperature")).get("current"),125),
              "power_on_hours":number(as_dict(data.get("power_on_time")).get("hours")),
              "reallocated":attr(5), "pending":attr(197), "uncorrectable":attr(198)}
    passed = as_dict(data.get("smart_status")).get("passed")
    if passed is False or rc & 24 or (values["pending"] or 0)>0 or (values["uncorrectable"] or 0)>0:
        level,detail = "critical","SMART-Fehler oder schwebende/nicht korrigierbare Sektoren erkannt."
    elif rc & 224 or (values["reallocated"] or 0)>0:
        level,detail = "warning","Ersetzte Sektoren oder historische SMART-Fehler erkannt."
    elif passed is True and all(values[k] is not None for k in ("reallocated","pending","uncorrectable")):
        level,detail = "ok","SMART-Selbstbewertung bestanden; drei sektorbezogene Zähler unauffällig."
    else:
        level,detail = "unknown","SMART-Selbstbewertung oder erforderliche Sektorzähler fehlen."
    return Reading(power,level,values,detail)


class CommandTimeout(RuntimeError):
    pass


class Runner:
    """Open and pin the selected disk, verify the generation before and after each command.
    Only fixed, guarded SAT operations. A timeout ends the worker, not a retry.
    """
    def __init__(self):
        self.env = {"PATH":"/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL":"C"}
    def version(self):
        p = subprocess.run([SMARTCTL,"--version"],env=self.env,stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT,timeout=5,check=True)
        m = re.search(rb"^smartctl (\d+)\.(\d+)",p.stdout)
        if not m or tuple(map(int,m.groups())) < (7,3):
            raise RuntimeError("smartctl ab Version 7.3 erforderlich (sicherer Power-Mode-Abbruch).")
        return m.group(0).decode()
    def preflight(self, minutes, timer_enabled, test_enabled=False, backup_enabled=False):
        """Check the syntax of the actual templates on the installed binary.
        All commands terminate at --help and contain NO device argument.
        """
        operations = ["power", "full"]
        if backup_enabled: operations.append("backup_full")
        if timer_enabled: operations.append("timer")
        if test_enabled: operations.append("standby_now")
        for op in operations:
            cmd=argv(op,0,minutes)[:-1]+["--help"]
            try:
                p=subprocess.run(cmd,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                 timeout=5,check=False)
            except subprocess.TimeoutExpired as err:
                raise RuntimeError("smartctl Syntax-Selbsttest überschritt 5 Sekunden.") from err
            if p.returncode!=0:
                diagnostic=failure_diagnostic(p.stdout)
                raise RuntimeError(f"smartctl Syntax-Selbsttest ({op}) fehlgeschlagen (Exit {p.returncode})."+diagnostic)
    def run(self, operation, binding: Binding, device: str, minutes=None):
        path = LinuxBackend.selected_path(binding,device)
        fd = os.open(path, OPEN_FLAGS)
        try:
            LinuxBackend._fd_identity(fd,binding)
            # Fixed command, no shell; no unbounded pipe or drive-controlled output in logs.
            with tempfile.TemporaryFile(dir="/run/ncc") as out:
                p = subprocess.Popen(argv(operation,fd,minutes),env=self.env,stdout=out,
                                     stderr=subprocess.STDOUT,pass_fds=(fd,))
                try:
                    rc = p.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    p.kill()
                    try:
                        p.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                    raise CommandTimeout("SMART-Befehl überschritt 20 Sekunden; Hardwareüberwachung gestoppt.")
                out.seek(0)
                data = out.read(1024*1024+1)
            LinuxBackend._fd_identity(fd,binding)
            if len(data)>1024*1024:
                return Reading("unknown",detail="SMART-Ausgabe zu groß.")
            try:
                parsed = json.loads(data)
            except (ValueError,UnicodeError):
                return Reading("unknown",detail=f"SMART-JSON nicht lesbar (Exit {rc})."+failure_diagnostic(data))
            return parse(parsed,rc,operation)
        finally:
            os.close(fd)
