"""Passive Linux discovery. Never open a block device or invoke a disk command."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
import os
import re
from typing import Optional

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DEV_RE = re.compile(r"^[0-9]+:[0-9]+$")
NAME_RE = re.compile(r"^[a-zA-Z0-9_.-]+$")
MAX_METADATA = 128 * 1024


def normalize_uuid(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    return v if UUID_RE.fullmatch(v) and v != "00000000-0000-0000-0000-000000000000" else None


def read_text(path: Path) -> str:
    try:
        # Only called with paths under sysfs or the udev database.
        with path.open("rb") as f:
            raw = f.read(MAX_METADATA + 1)
        if len(raw) > MAX_METADATA:
            return ""
        return raw.decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def udev_properties(path: Path) -> dict[str, str]:
    props = {}
    for line in read_text(path).splitlines():
        if line.startswith("E:") and "=" in line:
            key, value = line[2:].split("=", 1)
            props[key] = value
    return props


@dataclass(frozen=True)
class Partition:
    name: str
    major_minor: str
    physical_key: str
    parent_name: str
    uuid: Optional[str]
    filesystem: str
    is_usb: bool
    size_bytes: Optional[int]
    model: str
    label: str
    udev_available: bool
    device_type: str = "partition"
    layout_conflict: bool = False
    diskseq: Optional[int] = None  # Linux attachment generation, kernel metadata
    # Metadata only, never used for identity or permission decisions.
    udev_ata: str = "unknown"
    udev_smart_access: str = "unknown"

    def admin(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Inventory:
    # Historical field name: contains both partitions and whole-disk filesystems.
    partitions: tuple[Partition, ...]
    sysfs_ok: bool
    udev_ok: bool
    warnings: tuple[str, ...]


def scan(sys_block: Path = Path("/sys/class/block"),
         udev_data: Path = Path("/run/udev/data")) -> Inventory:
    """Collect metadata from /sys and /run/udev only; no blkid, lsblk, statvfs."""
    warnings = []
    partitions = []
    try:
        entries = sorted(sys_block.iterdir(), key=lambda p: p.name)
    except OSError:
        return Inventory((), False, False, ("Kernel-Laufwerksliste nicht lesbar.",))
    try:
        # A readable database directory, though individual entries may still be missing.
        with os.scandir(udev_data) as listing:
            next(listing, None)
        db_ok = True
    except OSError:
        db_ok = False
        warnings.append("udev-Datenbank nicht lesbar. Dateisystem-UUIDs sind möglicherweise unbekannt.")
    # First resolve kernel topology. A whole-disk filesystem must use its own
    # device as its physical parent; partition children use their actual disk.
    nodes = []
    parents_with_children = set()
    sysfs_complete = True
    for node in entries:
        if not NAME_RE.fullmatch(node.name):
            continue
        try:
            resolved = node.resolve(strict=True)
        except (OSError, RuntimeError):
            warnings.append(f"Blockgerät {node.name} verschwand während der Erfassung.")
            sysfs_complete = False
            continue
        mm = read_text(node / "dev")
        if not DEV_RE.fullmatch(mm):
            warnings.append(f"Unvollständige Kernel-Metadaten für {node.name}.")
            sysfs_complete = False
            continue
        part_no = read_text(node / "partition")
        uevent = dict(line.split("=", 1) for line in read_text(node / "uevent").splitlines() if "=" in line)
        kernel_type = uevent.get("DEVTYPE", "")
        if part_no.isdigit():
            kind, parent = "partition", resolved.parent
            if kernel_type and kernel_type != "partition":
                warnings.append(f"Widersprüchliche Gerätetopologie: {node.name}.")
                sysfs_complete = False
                continue
            parents_with_children.add(parent)
        elif kernel_type == "partition" or part_no:
            warnings.append(f"Partitionseigenschaften für {node.name} unvollständig.")
            sysfs_complete = False
            continue
        elif kernel_type == "disk" or (not kernel_type and resolved.parent.name == "block"):
            kind, parent = "disk", resolved
        else:
            # Unknown or synthetic type; never treat it as a physical HDD.
            continue
        parent_mm = mm if kind == "disk" else read_text(parent / "dev")
        if not DEV_RE.fullmatch(parent_mm) or (kind == "partition" and parent_mm == mm):
            warnings.append(f"Physisches Laufwerk für {node.name} nicht eindeutig.")
            sysfs_complete = False
            continue
        nodes.append((node, resolved, mm, kind, parent, parent_mm))

    properties = {}
    def props_for(mm):
        if mm not in properties:
            properties[mm] = udev_properties(udev_data / f"b{mm}") if db_ok else {}
        return properties[mm]

    def fs_signature(props):
        return bool(props.get("ID_FS_TYPE") or props.get("ID_FS_UUID"))

    for node, resolved, mm, kind, parent, parent_mm in nodes:
        props = props_for(mm)
        disk_props = props_for(parent_mm)
        # ATA disks behind a bridge may report ID_BUS=ata. Trust actual USB
        # ancestry in sysfs, never the ID_BUS value, a label, or a device name.
        usb_path = any(re.fullmatch(r"usb[0-9]+", part) for part in parent.parts)
        has_children = parent in parents_with_children
        if kind == "disk" and not fs_signature(props):
            # A normal disk with partitions is a container, not another
            # filesystem. An unpartitioned USB disk stays visible for diagnosis.
            if has_children or not usb_path:
                continue
        conflict = fs_signature(disk_props) and (
            has_children or bool(disk_props.get("ID_PART_TABLE_TYPE")))
        if conflict:
            warnings.append(f"Überlappende Dateisystem-/Partitionstabellen-Metadaten auf {parent.name}.")
        # No raw device reads. Recheck the kernel's major:minor identity to
        # avoid publishing a record after an obvious device-removal race.
        if read_text(node / "dev") != mm or read_text(parent / "dev") != parent_mm:
            warnings.append(f"Blockgerät {node.name} änderte sich während der Erfassung.")
            sysfs_complete = False
            continue
        size = read_text(node / "size")  # kernel sector count, 512-byte units
        capacity = int(size) * 512 if size.isdigit() else None
        seq = read_text(parent / "diskseq")
        diskseq = int(seq) if seq.isdigit() and int(seq) > 0 else None
        partitions.append(Partition(
            node.name, mm, f"{parent_mm}@{parent}", parent.name,
            normalize_uuid(props.get("ID_FS_UUID")),
            props.get("ID_FS_TYPE", ""),
            usb_path, capacity, disk_props.get("ID_MODEL", props.get("ID_MODEL", "")),
            props.get("ID_FS_LABEL", ""), bool(props), kind, conflict, diskseq,
            {"0":"disabled","1":"enabled"}.get(disk_props.get("ID_ATA"),"unknown"),
            "none" if disk_props.get("ID_ATA_SMART_ACCESS")=="none" else
            "other" if disk_props.get("ID_ATA_SMART_ACCESS") else "unknown"))
    if not partitions:
        warnings.append("Keine Dateisystemgeräte in der sichtbaren Kernel-Laufwerksliste.")
    if partitions and any(not p.udev_available for p in partitions):
        warnings.append("Einzelne udev-Einträge fehlen; nicht bekannte UUIDs werden nicht geraten.")
    return Inventory(tuple(partitions), sysfs_complete, db_ok, tuple(dict.fromkeys(warnings)))


@dataclass(frozen=True)
class Match:
    state: str
    message: str
    partition: Optional[Partition] = None


def match_role(uuid: str, inv: Inventory) -> Match:
    if not uuid.strip():
        return Match("unconfigured", "UUID noch nicht eingetragen.")
    expected = normalize_uuid(uuid)
    if expected is None:
        return Match("invalid", "Ungültige EXT4-Dateisystem-UUID.")
    if not inv.sysfs_ok or not inv.udev_ok:
        return Match("unknown", "Kernel-/udev-Metadaten nicht vollständig lesbar.")
    candidates = [p for p in inv.partitions if p.uuid == expected]
    if len(candidates) > 1:
        return Match("ambiguous", "UUID mehrfach vorhanden; Auswahl gesperrt.")
    if not candidates:
        if any(not p.udev_available for p in inv.partitions):
            return Match("unknown", "UUID nicht bestätigt; udev-Metadaten unvollständig.")
        return Match("missing", "Erwartetes Dateisystemgerät nicht in der sichtbaren Laufwerksliste.")
    p = candidates[0]
    if any(other.is_usb and (not other.udev_available or
            (other.filesystem == "ext4" and other.uuid is None))
            for other in inv.partitions if other != p):
        return Match("unknown", "Andere USB-Dateisystemgeräte sind nicht eindeutig identifiziert.")
    if not p.is_usb:
        return Match("invalid", "Erwartetes Dateisystemgerät liegt nicht auf erkanntem USB-Laufwerk.")
    if p.layout_conflict:
        return Match("invalid", "Dateisystem und Partitionstabelle überlappen; Zuordnung gesperrt.")
    if p.filesystem != "ext4":
        return Match("invalid", "Erwartetes Dateisystemgerät ist nicht als EXT4 bestätigt.")
    return Match("detected", "UUID und USB-/EXT4-Metadaten bestätigt; nicht eingebunden.", p)


def match_pair(source: str, backup: str, inv: Inventory) -> tuple[Match, Match]:
    a, b = match_role(source, inv), match_role(backup, inv)
    if normalize_uuid(source) is not None and normalize_uuid(source) == normalize_uuid(backup):
        problem = Match("invalid", "Produktiv- und Backup-UUID müssen verschieden sein.")
        return problem, problem
    if a.partition and b.partition and a.partition.physical_key == b.partition.physical_key:
        problem = Match("invalid", "Beide Dateisysteme liegen auf derselben physischen Festplatte.")
        return problem, problem
    return a, b
