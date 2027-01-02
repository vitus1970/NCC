"""Read-only planning from cached inventory; no approval or changes to configuration."""
from inventory import match_role, normalize_uuid

def plan(config, inventory, stale=False):
    configured={role:normalize_uuid(getattr(config,role+"_uuid")) for role in ("source","backup")}
    assigned={}
    for role,uid in configured.items():
        match=match_role(uid or "",inventory)
        p=match.partition
        assigned[role]={"state":"unknown" if stale else match.state,
                        "name":p.name if p and not stale else None,
                        "uuid":uid,
                        "size_bytes":p.size_bytes if p and not stale else None}
    occupied={p.physical_key for p in inventory.partitions if p.uuid and p.uuid in configured.values()}
    candidates=[]
    for p in inventory.partitions:
        if not p.is_usb or p.uuid is not None and p.uuid in configured.values():
            continue
        if stale or not inventory.sysfs_ok or not inventory.udev_ok:
            reason="Gerätedaten nicht aktuell oder unvollständig."
        elif p.physical_key in occupied:
            reason="Physisches Laufwerk gehört bereits zu einer zugeordneten HDD."
        elif p.device_type!="disk":
            reason="Keine direkt formatierte ganze HDD."
        elif not p.udev_available or not p.uuid or p.filesystem!="ext4" or p.layout_conflict:
            reason="Eindeutiges, direktes EXT4-Dateisystem nicht bestätigt."
        elif not p.diskseq or match_role(p.uuid,inventory).state!="detected":
            reason="Laufwerksidentität nicht eindeutig bestätigt."
        elif not p.size_bytes or p.size_bytes<=0:
            reason="Rohgröße nicht bestätigt."
        else:
            reason=None
        sizes={}
        for role,d in assigned.items():
            previous=d["size_bytes"]
            sizes[role]=(None if stale or reason or not previous or not p.size_bytes else p.size_bytes>=previous)
        candidates.append({"name":p.name,"model":p.model,"label":p.label,"uuid":p.uuid,
                           "size_bytes":p.size_bytes,"candidate":reason is None,
                           "message":reason or "Metadaten-Kandidat; keine Nutzungsfreigabe.",
                           "raw_size_at_least_previous":sizes})
    return {"mode":"planning_only","assigned":assigned,"candidates":candidates,
            "configuration_writable":False,"formatting_allowed":False,"migration_allowed":False}
