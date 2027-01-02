"""Shared fail-closed preconditions; self-test invokes the same pure checks."""
from types import SimpleNamespace
from backup import BackupError, RESERVE

SECTOR_KEYS=("reallocated","pending","uncorrectable")

def require_ro_pair(mounted):
    if set(mounted)!={"source","backup"} or any(
            getattr(mounted[r],"writable",None) is not False for r in ("source","backup")):
        raise BackupError("Beide bestätigten Nur-Lese-Mounts erforderlich.")

def check_health(role, level, values, allow_rescue=False):
    """Return whether the narrow manual critical-source exception was used."""
    if role not in ("source","backup"):
        raise BackupError("Unbekannte Laufwerksrolle.")
    complete=(isinstance(values,dict) and all(type(values.get(k)) is int and values[k]>=0 for k in SECTOR_KEYS))
    if level=="ok" and complete and all(values[k]==0 for k in SECTOR_KEYS):
        return False
    if role=="source" and allow_rescue and level=="critical" and complete:
        return True
    raise BackupError("SMART nicht freigegeben: "+role)

def require_capacity(free):
    if type(free) is not int or free<RESERVE:
        raise BackupError("Backup-Festplatte hat zu wenig freien Speicher.")

def fault_probe():
    """No root/hardware access. No real mount, SMART command, or file mutation."""
    ro=SimpleNamespace(writable=False)
    rw=SimpleNamespace(writable=True)
    good=dict.fromkeys(SECTOR_KEYS,0)
    bad=good|{"pending":1}
    cases=(
        ("missing_backup", lambda:require_ro_pair({"source":ro}), False),
        ("missing_source", lambda:require_ro_pair({"backup":ro}), False),
        ("source_writable", lambda:require_ro_pair({"source":rw,"backup":ro}), False),
        ("backup_not_ro", lambda:require_ro_pair({"source":ro,"backup":rw}), False),
        ("critical_backup", lambda:check_health("backup","critical",bad,True), False),
        ("unknown_backup", lambda:check_health("backup","unknown",{},True), False),
        ("incomplete_smart", lambda:check_health("backup","ok",{},False), False),
        ("inconsistent_smart", lambda:check_health("backup","ok",bad,False), False),
        ("critical_source_automatic", lambda:check_health("source","critical",bad,False), False),
        ("critical_source_incomplete", lambda:check_health("source","critical",{},True), False),
        ("backup_full", lambda:require_capacity(RESERVE-1), False),
        ("healthy_pair", lambda:require_ro_pair({"source":ro,"backup":ro}), True),
        ("healthy_backup", lambda:check_health("backup","ok",good), True),
        ("manual_rescue", lambda:check_health("source","critical",bad,True), True),
        ("space_available", lambda:require_capacity(RESERVE), True),
    )
    results={}
    for name,fn,allowed in cases:
        try:
            fn()
            actual=True
        except BackupError:
            actual=False
        results[name]=actual==allowed
    if not all(results.values()):
        raise BackupError("Sperrlogik-Selbsttest fehlgeschlagen.")
    return {"checks":len(results),"passed":sum(results.values()),"cases":results,
            "simulated":True,"hardware_touched":False}
