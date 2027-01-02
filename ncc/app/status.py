"""Cached, passive diagnostics and clearly separated demo data."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from threading import Lock, Event, Thread
from time import monotonic
from typing import Callable
import logging
from inventory import Inventory, Match, scan, match_pair, normalize_uuid
from safety import Drive, Gate, Observation, Space, Mode
from mount_state import read_state, checked_capacity, fresh
from smart_state import read_smart, checked_smart
from smart import timer_code
from standby_test import valid_id
from backup_state import read_backup
from backup_activity import read_activity
from backup_job import LABELS, ACTIVE
from replacement import plan as replacement_plan
from localtime import zone_name

VERSION = "0.5.0"
SCENARIOS = {
    "mount": "Nur-Lese-Test",
    "normal": "Normalbetrieb",
    "backup": "Backup-HDD fehlt",
    "source": "Produktiv-HDD fehlt",
    "full": "Backup-Speicher knapp",
    "recovery": "Wiederherstellung",
    "standby": "Beide HDDs im Standby",
}
ROLE_NAMES = {"source": "Produktiv-HDD", "backup": "Backup-HDD"}


@dataclass(frozen=True)
class Config:
    source_uuid: str = ""
    backup_uuid: str = ""
    scan_interval_minutes: int = 30
    public_status_enabled: bool = False
    error: str = ""
    mount_enabled: bool = False
    source_device: str = ""
    backup_device: str = ""
    capacity_interval_hours: int = 24
    smart_enabled: bool = True
    smart_interval_hours: int = 24
    source_power_interval_minutes: int = 1440
    backup_power_interval_minutes: int = 1440
    passive_io_interval_minutes: int = 5
    backup_standby_hold_hours: int = 12
    standby_timer_enabled: bool = False
    standby_minutes: int = 30
    backup_standby_test_id: int = 0
    backup_enabled: bool = False
    backup_request_id: int = 0
    backup_interval_hours: int = 0
    backup_allow_critical_source: bool = False
    backup_web_password: str = field(default="", repr=False)

    smb_enabled: bool = False
    smb_write_enabled: bool = False
    smb_development_uuid: str = ""
    smb_password: str = field(default="", repr=False)

    def development_override(self):
        return bool(self.smb_enabled and self.smb_write_enabled and self.smb_development_uuid
                    and normalize_uuid(self.smb_development_uuid) == normalize_uuid(self.source_uuid)
                    and normalize_uuid(self.source_uuid))

    def power_interval(self, role: str) -> int:
        return self.source_power_interval_minutes if role == "source" else self.backup_power_interval_minutes

    @classmethod
    def from_dict(cls, data: object) -> Config:
        if not isinstance(data, dict):
            return cls(error="Add-on-Konfiguration nicht lesbar.")
        source, backup = data.get("source_uuid", ""), data.get("backup_uuid", "")
        minutes, enabled = data.get("scan_interval_minutes", 30), data.get("public_status_enabled", False)
        if not isinstance(source, str) or not isinstance(backup, str):
            return cls(error="UUID-Einstellungen sind ungültig.")
        if type(minutes) is not int or not 5 <= minutes <= 1440 or type(enabled) is not bool:
            return cls(error="Intervall oder Statusseiten-Einstellung ist ungültig.")
        mount_enabled = data.get("mount_enabled", False)
        source_device = data.get("source_device") or ""
        backup_device = data.get("backup_device") or ""
        capacity_hours = data.get("capacity_interval_hours", 24)
        if (type(mount_enabled) is not bool or not isinstance(source_device, str)
                or not isinstance(backup_device, str) or len(source_device)>512 or len(backup_device)>512
                or type(capacity_hours) is not int or not 1 <= capacity_hours <= 168):
            return cls(error="Mount-Konfiguration ungültig.")
        smart_enabled = data.get("smart_enabled", True)
        smart_hours = data.get("smart_interval_hours", 24)
        # 0.3.3's shared interval is obsolete. Do not silently retain its 120-min default.
        source_power = data.get("source_power_interval_minutes", 1440)
        backup_power = data.get("backup_power_interval_minutes", 1440)
        passive_minutes = data.get("passive_io_interval_minutes", 5)
        hold_hours = data.get("backup_standby_hold_hours", 12)
        standby_enabled = data.get("standby_timer_enabled", False)
        standby_minutes = data.get("standby_minutes", 30)
        test_id = data.get("backup_standby_test_id", 0)
        if not valid_id(test_id):
            return cls(error="Standby-Testnummer muss 0–9999 sein.")
        if (type(smart_enabled) is not bool or type(standby_enabled) is not bool
                or type(smart_hours) is not int or not 1 <= smart_hours <= 168
                or any(type(p) is not int or not 30 <= p <= 1440 for p in (source_power, backup_power))
                or type(passive_minutes) is not int or not 5 <= passive_minutes <= 30
                or type(hold_hours) is not int or not 1 <= hold_hours <= 24):
            return cls(error="SMART-/Energie-Konfiguration ungültig.")
        try:
            timer_code(standby_minutes)
        except ValueError as err:
            return cls(error=str(err))
        backup_mode = data.get("backup_enabled", False)
        request_id = data.get("backup_request_id", 0)
        interval = data.get("backup_interval_hours", 0)
        allow_critical = data.get("backup_allow_critical_source", False)
        if (type(backup_mode) is not bool or not valid_id(request_id)
                or type(interval) is not int or (interval != 0 and not 24 <= interval <= 720)
                or type(allow_critical) is not bool):
            return cls(error="Sicherungskonfiguration ungültig.")
        password=data.get("backup_web_password","")
        if not isinstance(password,str) or (password and (not 12 <= len(password) <= 128 or
                len(password.encode("utf-8",errors="replace"))>256 or not password.isprintable() or any(0xD800<=ord(c)<=0xDFFF for c in password))):
            return cls(error="Kennwort für Sicherungsstart: 12–128 Zeichen, keine Steuerzeichen.")
        if backup_mode and (not mount_enabled or not smart_enabled or test_id
                or (allow_critical and interval)):
            return cls(error="Sicherung erfordert Mount und SMART, keinen Standby-Einmaltest; kritische Quelle nur manuell.")
        smb_enabled=data.get("smb_enabled",False)
        smb_write=data.get("smb_write_enabled",False)
        dev_uuid=data.get("smb_development_uuid","")
        smb_password=data.get("smb_password","")
        if (type(smb_enabled) is not bool or type(smb_write) is not bool or
                not isinstance(dev_uuid,str) or (dev_uuid and not normalize_uuid(dev_uuid)) or
                not isinstance(smb_password,str) or (smb_password and
                (not 12 <= len(smb_password) <= 128 or not smb_password.isascii()
                 or not smb_password.isprintable()))):
            return cls(error="SMB-Konfiguration ungültig; Kennwort 12–128 druckbare ASCII-Zeichen.")
        if smb_enabled and (not mount_enabled or not smart_enabled or not backup_mode or not smb_password):
            return cls(error="SMB erfordert Mount, SMART, Sicherung und eigenes Kennwort.")
        if smb_write and not smb_enabled:
            return cls(error="SMB-Schreibtest benötigt aktivierte SMB-Freigabe.")
        if smb_enabled and dev_uuid and normalize_uuid(dev_uuid)!=normalize_uuid(source):
            return cls(error="Entwicklungs-UUID passt nicht zur Produktiv-HDD; Ausnahme nicht übernommen.")
        return cls(source.strip(), backup.strip(), minutes, enabled, "", mount_enabled,
                   source_device.strip(), backup_device.strip(), capacity_hours,
                   smart_enabled, smart_hours, source_power, backup_power, passive_minutes, hold_hours,
                   standby_enabled, standby_minutes, test_id, backup_mode, request_id, interval, allow_critical, password,
                   smb_enabled, smb_write, dev_uuid.strip(), smb_password)


@dataclass(frozen=True)
class ScanResult:
    inventory: Inventory
    monotonic_at: float
    iso_at: str


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_scan(scanner: Callable[[], Inventory]) -> Inventory:
    try:
        return scanner()
    except Exception:
        logging.exception("Passive Geräteerfassung fehlgeschlagen")
        return Inventory((), False, False, ("Geräteerfassung fehlgeschlagen.",))


class Monitor:
    """Snapshot cache: browser requests never trigger physical-drive commands."""
    def __init__(self, config: Config, scanner: Callable[[], Inventory] = scan,
                 mount_reader: Callable[[], dict] = read_state,
                 smart_reader: Callable[[], dict] = read_smart,
                 backup_reader: Callable[[], dict] = read_backup):
        self.config = config
        self.scanner = scanner
        self.mount_reader = mount_reader
        self.smart_reader = smart_reader
        self.backup_reader = backup_reader
        self._result_lock = Lock()
        self._scan_lock = Lock()
        self._stop = Event()
        self._thread = None
        self._result = ScanResult(Inventory((), False, False, ("Noch keine Erfassung.",)),
                                  -1.0, "")
    
    def refresh(self, force: bool = False) -> bool:
        # Rate-limit the explicit manual refresh, and never pile up parallel scans.
        if not self._scan_lock.acquire(blocking=False):
            return False
        try:
            old = self.snapshot()
            if not force and old.monotonic_at >= 0 and monotonic() - old.monotonic_at < 10:
                return False
            start = monotonic()
            inv = _safe_scan(self.scanner)
            with self._result_lock:
                self._result = ScanResult(inv, start, iso_now())
            logging.info("Passive Erfassung: %d Dateisystemgeräte, davon %d USB (%d direkt formatierte USB-HDDs), sysfs=%s, udev=%s",
                         len(inv.partitions), sum(p.is_usb for p in inv.partitions),
                         sum(p.is_usb and p.device_type == "disk" and bool(p.filesystem) for p in inv.partitions),
                         inv.sysfs_ok, inv.udev_ok)
            return True
        finally:
            self._scan_lock.release()

    def snapshot(self) -> ScanResult:
        with self._result_lock:
            return self._result

    def start(self) -> None:
        self.refresh(force=True)
        def periodic() -> None:
            while not self._stop.wait(self.config.scan_interval_minutes * 60):
                self.refresh(force=True)
        self._thread = Thread(target=periodic, daemon=True, name="ncc-passive-monitor")
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    def view(self, admin: bool = False) -> dict:
        result = self.snapshot()
        inv = result.inventory
        age = monotonic() - result.monotonic_at
        stale = result.monotonic_at < 0 or age > self.config.scan_interval_minutes * 60 + 120
        a, b = match_pair(self.config.source_uuid, self.config.backup_uuid, inv)
        if stale:
            a = b = Match("unknown", "Gerätezustand nicht aktuell.")
        # One-way SMB telemetry; no filesystem commands from HTTP.
        record = self.mount_reader() if self.config.mount_enabled else {}
        mount_status, mount_detail, capacities = checked_capacity(record, self.config, (a,b), monotonic())
        smart_record = self.smart_reader() if self.config.smart_enabled and self.config.mount_enabled else {}
        smart_state, smart_roles = checked_smart(smart_record,self.config,(a,b),mount_status,monotonic(),admin=admin)
        public_mount_text = {
            "mounted": "Schreibgeschützte Einbindung bestätigt. Keine Dateifreigaben.",
            "disabled": "Einbindung deaktiviert.",
            "starting": "Einbindung wird geprüft.",
            "error": "Festplatteneinbindung nicht bestätigt. Keine Dateifreigaben.",
            "unknown": "Einbindungszustand nicht bestätigt.",
            "stopped": "Einbindungsprozess beendet.",
            "backup_running": "Sicherung aktiv. Quelle bleibt schreibgeschützt. Keine Dateifreigaben."
        }.get(mount_status, "Einbindungszustand nicht bestätigt.")
        from smb_service import read_smb
        smb=read_smb() if self.config.smb_enabled else {}
        smb_valid=(self.config.smb_enabled and mount_status=="mounted"
                   and smb.get("pair")==[self.config.source_uuid,self.config.backup_uuid]
                   and fresh(smb.get("heartbeat_mono"),monotonic(),20))
        smb_mode=smb.get("state","off") if smb_valid else "off"
        source_rw=record.get("roles",{}).get("source",{}).get("writable") is True if mount_status=="mounted" else False
        reads=smb_valid and smb_mode in ("ro","rw")
        writes=bool(reads and smb_mode=="rw" and source_rw and self.config.smb_write_enabled
                    and smb.get("writable") is True)
        if smb_mode=="rw" and not writes: reads=False
        smb_message=(str(smb.get("message",""))[:300] if smb_valid else
                     "SMB nicht bestätigt / gesperrt." if self.config.smb_enabled else "SMB deaktiviert.")
        if self.config.smb_enabled and mount_status=="mounted":
            public_mount_text=smb_message
        roles = []
        for role, m in (("source", a), ("backup", b)):
            roles.append({
                "role": role, "name": ROLE_NAMES[role], "state": m.state,
                "message": (("UUID und privater SMB-Schreibmount bestätigt." if role=="source" and source_rw else "UUID und privater Nur-Lese-Mount bestätigt.") if role in capacities
                            else m.message if admin else public_match_message(m.state)),
                "total_bytes": None, "free_bytes": None, "measured_at": None,
                "mount_state": mount_status if m.state == "detected" else "unconfirmed",
                "mount_writable":role=="source" and source_rw,
                **capacities.get(role, {}),
                "power": "Nicht abgefragt", "smart": "Nicht geprüft",
                **smart_roles.get(role, {}),
                **({"partition": m.partition.admin() if m.partition else None} if admin else {})
            })
        backup = self.backup_reader() if self.config.backup_enabled and not self.config.error else {"state":"disabled"}
        if not isinstance(backup,dict):
            backup={}
        if backup.get("pair") not in (None,[self.config.source_uuid,self.config.backup_uuid]):
            backup={}
        phase=backup.get("state","unknown")
        last=backup.get("last_success")
        last_at=last.get("at") if isinstance(last,dict) else None
        last=last if isinstance(last,dict) else {}
        fixture_last=backup.get("last_fixture_success")
        fixture_last=fixture_last if isinstance(fixture_last,dict) else {}
        restore_last=backup.get("last_restore_success")
        restore_last=restore_last if isinstance(restore_last,dict) else {}
        policy_last=backup.get("last_policy_success")
        policy_last=policy_last if isinstance(policy_last,dict) else {}
        restore_matches=bool(restore_last and fixture_last and
                             all(restore_last.get(k) and restore_last.get(k)==fixture_last.get(k)
                                 for k in ("first_snapshot","snapshot")))
        progress=backup.get("progress")
        progress=progress if isinstance(progress,dict) else {}
        if phase in ACTIVE and not fresh(backup.get("heartbeat_mono"), monotonic(), 180):
            phase="unknown"
        if phase=="success" and mount_status!="mounted":
            phase="unknown"
        label=LABELS.get(phase,"Sicherungszustand nicht bestätigt")
        if backup.get("kind")=="fixture":
            label=("Testdatei-Lauf erfolgreich (keine Nutzdatensicherung)" if phase=="success"
                   else "Testdatei-Lauf: "+label)
        elif backup.get("kind")=="restore":
            label=("Wiederherstellungstest erfolgreich (keine Nutzdaten geändert)" if phase=="success"
                   else "Wiederherstellungstest: "+label)
        elif backup.get("kind")=="policy_test":
            label=("Sperrlogik-Selbsttest erfolgreich (Simulation)" if phase=="success"
                   else "Sperrlogik-Selbsttest: "+label)
        elif phase=="success" and backup.get("rescue"):
            label="Rettungstest erfolgreich geprüft"
        result_dict = {
            "version": VERSION, "timezone":zone_name(), "demo": False, "scenario": None,
            "mode": ("read_write" if writes else "read_only" if reads else "offline") if self.config.smb_enabled else "backup_test" if self.config.backup_enabled else "mount_test" if mount_status == "mounted" else "diagnostic",
            "headline": ("SMB-Entwicklungsbetrieb" if writes else "SMB – nur Lesen" if reads else "SMB gesperrt") if self.config.smb_enabled else "Sicherungstest" if self.config.backup_enabled else "Nur-Lese-Einbindung" if mount_status == "mounted" else "Diagnosebetrieb",
            "message": public_mount_text,
            "mount_state": mount_status, "capacity_interval_hours": self.config.capacity_interval_hours,
            "smart_state": smart_state, "smart_interval_hours": self.config.smart_interval_hours,
            "source_power_interval_minutes": self.config.source_power_interval_minutes,
            "backup_power_interval_minutes": self.config.backup_power_interval_minutes,
            "passive_io_interval_minutes": self.config.passive_io_interval_minutes,
            "backup_standby_hold_hours": self.config.backup_standby_hold_hours,
            "standby_minutes": self.config.standby_minutes, "standby_timer_enabled": self.config.standby_timer_enabled,
            "reads": bool(reads), "writes": writes,
            "smb_enabled":self.config.smb_enabled, "smb_message":smb_message,
            "smb_development":self.config.development_override(),
            "backup_status": label, "last_backup": last_at,
            "backup_last_result":{k:last[k] for k in ("files","bytes","verified_files","duration_seconds") if type(last.get(k)) in (int,float) and last[k]>=0},
            "fixture_last_result":{k:fixture_last[k] for k in ("at","files","bytes","verified_files","duration_seconds","unchanged_linked","deleted_retained","changed_retained") if k in fixture_last},
            "restore_last_result":({k:restore_last[k] for k in ("at","files","bytes","verified_files","duration_seconds","generations","original_contents_verified","independent_copies") if k in restore_last}
                                   | {"matches_latest_fixture":restore_matches}) if restore_last else {},
            "policy_last_result":{k:policy_last[k] for k in ("at","checks","passed","duration_seconds","simulated","hardware_touched") if k in policy_last},
            "backup_kind":backup.get("kind"),
            "backup_phase":phase,
            "backup_progress":{k:v for k,v in progress.items() if k in ("files","bytes","percent","verified_files","verified_bytes","transferred_bytes","fixture_generation","generations","checks","passed") and type(v) is int and v>=0},
            "backup_next_at":backup.get("next_at"),
            "roles": roles, "scan_at": result.iso_at or None, "stale": stale,
            "scan_interval_minutes": self.config.scan_interval_minutes,
        }
        if admin:
            for row in roles:
                if row.get("measured_at"):
                    try:
                        measured=datetime.fromisoformat(row["measured_at"])
                        row["next_capacity_at"]=(measured+timedelta(hours=self.config.capacity_interval_hours)).isoformat(timespec="seconds")
                    except (ValueError,TypeError):
                        row["next_capacity_at"]=None
            result_dict.update({
                "sysfs_ok": inv.sysfs_ok, "udev_ok": inv.udev_ok,
                "warnings": list(inv.warnings) + ([self.config.error] if self.config.error else []),
                "expected": {"source_uuid": self.config.source_uuid,
                             "backup_uuid": self.config.backup_uuid},
                "inventory": [p.admin() for p in inv.partitions if p.is_usb],
                "non_usb_partitions_excluded": sum(not p.is_usb and p.device_type == "partition" for p in inv.partitions),
                "non_usb_devices_excluded": sum(not p.is_usb for p in inv.partitions),
                "public_status_enabled": self.config.public_status_enabled,
                "real_file_services": bool(reads),
                "smb_configured":self.config.smb_enabled,
                "smb_write_configured":self.config.smb_write_enabled,
                "smb_username":"nccshare" if self.config.smb_enabled else None,
                "smb_password_configured":bool(self.config.smb_password),
                "mount_enabled": self.config.mount_enabled,
                "mount_detail": mount_detail,
                "mount_checked_at": record.get("checked_at") if isinstance(record, dict) else None,
                "mount_diagnostics": record,
                "smart_diagnostics": smart_record,
                "backup_diagnostics": backup,
                "backup_activity":read_activity() if self.config.backup_enabled else {},
                "backup_enabled":self.config.backup_enabled,
                "backup_request_id":self.config.backup_request_id,
                "backup_interval_hours":self.config.backup_interval_hours,
                "backup_allow_critical_source":self.config.backup_allow_critical_source,
                "backup_web_configured":bool(self.config.backup_web_password),
                "replacement_plan":replacement_plan(self.config,inv,stale),
                "selected_devices": {"source": self.config.source_device, "backup": self.config.backup_device},
            })
        return result_dict


def public_match_message(state: str) -> str:
    return {
        "detected": "In der Geräteerfassung erkannt",
        "unconfigured": "Noch nicht zugeordnet",
        "missing": "Nicht erkannt",
        "unknown": "Nicht bestätigt",
        "invalid": "Zuordnung ungültig",
        "ambiguous": "Zuordnung nicht eindeutig",
    }.get(state, "Nicht bestätigt")


def demo_view(scenario: str, admin: bool = False) -> dict:
    """Fictitious data only; the pure policy model drives the demo states."""
    a_uuid = "11111111-1111-4111-8111-111111111111"
    b_uuid = "22222222-2222-4222-8222-222222222222"
    scenario = scenario if scenario in SCENARIOS else "normal"
    now = 100000.0
    size = 2_000_000_000_000
    sa = Space(size, 1_160_000_000_000, now)
    sb = Space(size, 1_080_000_000_000, now)
    a = Drive(a_uuid, "demo-usb-a", "demo-mount-a", True, True, True, True, True,
              True, "standby" if scenario == "standby" else "active", sa)
    b = Drive(b_uuid, "demo-usb-b", "demo-mount-b", True, True, True, True, True,
              True, "standby" if scenario == "standby" else "active", sb, True)
    gate = Gate(a_uuid, b_uuid)
    gate.update(Observation(a, b, now), now)
    ticket = gate.begin_backup(now)
    assert ticket is not None
    gate.finish_backup(ticket, now, copy_ok=True, verification_ok=True)
    from dataclasses import replace
    if scenario == "source":
        a = replace(a, present=False, mount_verified=False, readable=False, space=None)
    elif scenario == "backup":
        b = replace(b, present=False, mount_verified=False, readable=False, space=None, backup_writable=False)
    elif scenario == "full":
        b = replace(b, space=Space(size, 18_000_000_000, now))
    elif scenario == "recovery":
        gate.report_failure(now)
    decision = gate.update(Observation(a, b, now), now)
    texts = {
        Mode.READ_WRITE: ("Regulärer Betrieb", "Der Netzwerkspeicher steht uneingeschränkt zur Verfügung."),
        Mode.READ_ONLY: ("Schreibschutz aktiv", "Datensicherung oder Laufwerkszustand gestört. "
                        "Vorhandene Dateien bleiben lesbar, Änderungen sind gesperrt."),
        Mode.OFFLINE: ("Produktivfreigaben gesperrt", "Die sichere Datenquelle ist nicht verfügbar."),
        Mode.RECOVERING: ("Wiederherstellung", "Schreibschutz bleibt bis zur erfolgreichen Sicherung und Prüfung aktiv."),
    }
    headline, message = texts[decision.mode]
    roles = []
    for role, d in (("source", a), ("backup", b)):
        roles.append({
            "role": role, "name": ROLE_NAMES[role], "state": "detected" if d.present else "missing",
            "message": "Verfügbar" if d.present else "Nicht verfügbar",
            "total_bytes": d.space.total_bytes if d.space else None,
            "free_bytes": d.space.available_bytes if d.space else None,
            "measured_at": "2026-12-29T02:05:00+00:00" if d.space else None,
            "power": ("Standby" if d.power_state == "standby" else "Aktiv") if d.present else "Unbekannt",
            "smart": "OK (simuliert)" if d.present else "Nicht verfügbar",
        })
    data = {
        "version": VERSION, "demo": True, "scenario": scenario, "mode": decision.mode.value,
        "headline": headline, "message": message,
        # Demo flags describe a hypothetical system, not an actual server permission.
        "reads": decision.allow_client_reads, "writes": decision.allow_client_writes,
        "backup_status": "Letzte Sicherung erfolgreich" if decision.mode == Mode.READ_WRITE
                         else "Prüfung / erneute Sicherung erforderlich",
        "last_backup": "2026-12-29T02:05:00+00:00",
        "roles": roles, "scan_at": "2026-12-29T08:30:00+00:00", "stale": False,
        "scan_interval_minutes": 30
    }
    if scenario == "mount":
        data.update(mode="mount_test", headline="Nur-Lese-Einbindung",
                    message="Beide HDDs schreibgeschützt eingebunden. Keine Dateifreigaben.",
                    reads=False, writes=False, backup_status="Sicherungstest deaktiviert (simuliert)",
                    last_backup=None, mount_state="mounted", capacity_interval_hours=24)
        for role, total, free, used in zip(data["roles"],
                (491_000_000_000,1_964_000_000_000),
                (460_000_000_000,1_840_000_000_000),
                (6_000_000_000,24_000_000_000)):
            role.update(total_bytes=total,free_bytes=free,used_bytes=used,
                        reserved_bytes=total-free-used, mount_state="mounted",
                        power="Standby" if role["role"]=="backup" else "Aktiv / Idle",
                        smart="SMART ohne erkannte Auffälligkeit (simuliert)",smart_level="ok",
                        smart_values={"temperature_c":29 if role["role"]=="source" else 26,"power_on_hours":12540,"reallocated":0,"pending":0,"uncorrectable":0},
                        power_at="2026-12-29T08:30:00+00:00",smart_at="2026-12-29T02:05:00+00:00",
                        timer_state="applied",timer_at="2026-12-29T02:05:00+00:00",
                        standby_observation="standby_reported" if role["role"]=="backup" else "active_after_target",
                        **({"block_io":{"state":"observed","scope":"timer",
                            "baseline_at":"2026-12-29T02:05:00+00:00","sample_at":"2026-12-29T08:30:00+00:00",
                            "duration_seconds":23100,"quiet_seconds":23100,"interval_seconds":1800,
                            "interval_activity":False,"reads":0,"read_bytes":0,"writes":0,"written_bytes":0,
                            "flushes":0,"discards":0,"in_flight":0}} if admin else {}),
                        message="Nur-Lese-Mount bestätigt (simuliert)")
            if admin:
                is_source=role["role"]=="source"
                # Demonstration values only, not copied from a real drive.
                demo_events=([{"from_at":"2026-12-29T08:10:00+00:00",
                               "to_at":"2026-12-29T08:15:00+00:00","scope":"outside_ata",
                               "requests":5,"completed":5,"errors":0},
                              {"from_at":"2026-12-29T08:20:00+00:00",
                               "to_at":"2026-12-29T08:25:00+00:00","scope":"outside_ata",
                               "requests":5,"completed":5,"errors":0}] if is_source else
                             [{"from_at":"2026-12-29T02:05:00+00:00",
                               "to_at":"2026-12-29T02:05:01+00:00","scope":"ata_window",
                               "requests":3,"completed":3,"errors":0}])
                role.update(scsi_io={"state":"observed","sample_at":"2026-12-29T08:30:00+00:00",
                                     "baseline_at":"2026-12-29T02:05:00+00:00",
                                     "requests":10 if is_source else 3,"completed":10 if is_source else 3,"errors":0,
                                     "events":demo_events,
                                     "outside_ata":{"state":"repeated" if is_source else "quiet",
                                                    "windows":2 if is_source else 0,
                                                    "lookback_seconds":7200,
                                                    "last_at":"2026-12-29T08:25:00+00:00" if is_source else None}},
                            partition={"name":"demo-source" if is_source else "demo-backup",
                                       "uuid":a_uuid if is_source else b_uuid,
                                       "device_type":"disk","label":"DEMO","size_bytes":total,
                                       "udev_ata":"enabled" if is_source else "disabled",
                                       "udev_smart_access":"unknown"},
                            next_capacity_at="2026-12-30T02:05:00+00:00",
                            next_ata_at="2026-12-30T08:30:00+00:00",next_ata_kind="regular",
                            command_history=[{"operation":"power","start_at":"2026-12-29T08:30:00+00:00","end_at":"2026-12-29T08:30:01+00:00"}])
            if admin and role["role"]=="backup":
                role["standby_test"]={"id":1,"state":"accepted","command_at":"2026-12-29T08:30:00+00:00","hold_minutes":720,
                                      "hold_until":"2026-12-29T20:30:00+00:00"}
                role.update(next_ata_at=role["standby_test"]["hold_until"],next_ata_kind="post_test",
                            command_history=[{"operation":"standby_now","start_at":"2026-12-29T08:30:00+00:00",
                                              "end_at":"2026-12-29T08:30:00+00:00"}])
                role["power"]="Unbekannt"
                role["power_at"]=None
                role["standby_observation"]="unknown"
    if admin:
        data.update({"sysfs_ok": True, "udev_ok": True, "warnings": [], "expected": {
            "source_uuid": a_uuid, "backup_uuid": b_uuid}, "inventory": [],
            "non_usb_partitions_excluded": 0, "non_usb_devices_excluded": 0, "public_status_enabled": True, "real_file_services": False,
            "demo_reasons": list(decision.reasons)})
    return data
