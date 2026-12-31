"""Root-owned cache. Public data includes only selected measurements and timestamps."""
from dataclasses import asdict
from mount_core import Binding, MountError
from mount_state import RUN_DIR, read_state, write_state, fresh
from smart import METRICS, POWER_LABELS, SMART_LABELS, number

SMART_PATH=RUN_DIR/"smart-state.json"

def read_smart():
    return read_state(SMART_PATH)

def write_smart(data):
    write_state(data,SMART_PATH)

def checked_smart(record,config,matches,mount_status,now,*,admin=False):
    if not config.smart_enabled or not config.mount_enabled:
        return "disabled",{}
    if mount_status != "mounted":
        return "unknown",{}
    if not isinstance(record,dict):
        return "unknown",{}
    state=record.get("state","unknown")
    if state in ("starting","error","stopped","disabled"):
        return state,{}
    if state!="monitoring" or not fresh(record.get("heartbeat_mono"),now,config.passive_io_interval_minutes*60+180):
        return "unknown",{}
    roles=record.get("roles")
    if not isinstance(roles,dict):
        return "unknown",{}
    out={}
    for role,match in zip(("source","backup"),matches):
        row=roles.get(role)
        try:
            valid=match.state=="detected" and isinstance(row,dict) and row.get("binding")==asdict(Binding.from_partition(match.partition))
        except (MountError,AttributeError):
            valid=False
        if not valid:
            return "unknown",{}
        power=row.get("power","unknown")
        if not row.get("blocked") and not fresh(row.get("power_mono"),now,config.power_interval(role)*60+180):
            power="unknown"
        level=row.get("level","unknown")
        # A known failure stays a warning even if the historical measurement grows old.
        stale=not fresh(row.get("smart_mono"),now,config.smart_interval_hours*7200)
        if stale and level=="ok":
            level="stale"
        vals=row.get("values")
        vals=vals if isinstance(vals,dict) else {}
        observed=row.get("standby_observation","unknown")
        if power=="unknown" or observed not in (
                "standby_reported","timer_not_applied","waiting","activity","active_after_target"):
            observed="unknown"
        out[role]={"power":POWER_LABELS.get(power,"Unbekannt"),"power_state":power if power in POWER_LABELS else "unknown",
                   "smart":SMART_LABELS.get(level,"Nicht bestätigt"),"smart_level":level if level in SMART_LABELS else "unknown",
                   "smart_values":{k:number(vals.get(k)) for k in METRICS},
                   "smart_at":row.get("smart_at"),"smart_attempt_at":row.get("smart_attempt_at"),
                   "power_at":row.get("power_at"),"smart_stale":stale and row.get("smart_mono") is not None,
                   "timer_state":row.get("timer_state","disabled"),"timer_at":row.get("timer_at"),
                   "smart_blocked":row.get("blocked") is True,
                   "standby_observation":observed}
        if admin:
            io=row.get("block_io")
            if (not isinstance(io,dict) or not fresh(io.get("sample_mono"),now,
                    config.passive_io_interval_minutes*60+180)):
                io={"state":"unknown"}
            # Root-owned, already device-bound and freshness-checked; admin only.
            out[role]["block_io"]=io
            scsi=row.get("scsi_io")
            if (not isinstance(scsi,dict) or not fresh(scsi.get("sample_mono"),now,
                    config.passive_io_interval_minutes*60+180)):
                scsi={"state":"unknown"}
            out[role]["scsi_io"]=scsi
            history=row.get("command_history")
            out[role]["command_history"]=history if isinstance(history,list) else []
            out[role]["next_ata_at"]=row.get("next_ata_at")
            out[role]["next_ata_kind"]=row.get("next_ata_kind")
            test=row.get("standby_test")
            if role=="backup" and isinstance(test,dict) and test.get("id")==config.backup_standby_test_id:
                out[role]["standby_test"]=test
    return state,out
