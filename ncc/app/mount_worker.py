"""Privileged, network-isolated mount and opt-in backup worker. No network listener or HTTP commands."""
from __future__ import annotations
from dataclasses import asdict
import os
import logging
from localtime import local_time, setup_logging
from web_control import Inbox, inherited_fd
import signal
from threading import Event
from time import monotonic

from inventory import scan, match_pair
from mount_core import Binding, LinuxBackend, MountError
from mount_state import state_record, write_state, iso_now
from privileges import restrict_caps, require_mount_profile, CAP_SYS_ADMIN, CAP_DAC_OVERRIDE, CAP_SETPCAP
from backup_state import publish_backup

class MountWorker:
    def __init__(self, config, backend, scanner=scan, publisher=write_state, clock=monotonic):
        self.config = config
        self.backend = backend
        self.scanner = scanner
        self.publisher = publisher
        self.clock = clock
        self.mounted = {}
        self.measured = {}
        self.last_measure = None
        self.failed = False
        self.smb = None

    def bindings(self):
        inv = self.scanner()
        a,b = match_pair(self.config.source_uuid, self.config.backup_uuid, inv)
        if a.state != "detected" or b.state != "detected":
            raise MountError(f"Zuordnung unvollständig: Produktiv-HDD: {a.message} Backup-HDD: {b.message}")
        if self.config.backup_enabled and any(m.partition.device_type!="disk" for m in (a,b)):
            raise MountError("Sicherungstest unterstützt nur direkt formatierte USB-SATA-HDDs.")
        return {"source": Binding.from_partition(a.partition), "backup": Binding.from_partition(b.partition)}

    def publish(self, state, message, roles=None):
        data = state_record(state, message, roles)
        data["heartbeat_mono"] = self.clock()
        self.publisher(data)
        logging.info("Einbindung: %s – %s", state, message)

    def verify_pair(self):
        if set(self.mounted)!={"source","backup"}:
            raise MountError("Beide Mounts müssen bestätigt sein.")
        bindings = self.bindings()
        for role, mounted in self.mounted.items():
            self.backend.verify(mounted,bindings[role])
        return bindings

    def _measure_pair(self):
        # Do not publish either measurement unless both were verified successfully.
        measured = {}
        now = self.clock()
        for role,mounted in self.mounted.items():
            logging.info("%s: Speicherplatzmessung START Zeit=%s",role,local_time(iso_now()))
            try:
                capacity = self.backend.measure(mounted)
            except (OSError,RuntimeError,ValueError):
                logging.warning("%s: Speicherplatzmessung FEHLER Zeit=%s",role,local_time(iso_now()))
                raise
            logging.info("%s: Speicherplatzmessung ENDE Zeit=%s",role,local_time(iso_now()))
            measured[role] = capacity | {
                "binding": asdict(mounted.binding), "mount_id": mounted.mount_id,
                "measured_mono": now, "measured_at": iso_now(), "writable": mounted.writable,
            }
        self.verify_pair()
        self.measured, self.last_measure = measured, now

    def start(self):
        if not self.config.mount_enabled:
            self.publish("disabled", "Einbindung nicht aktiviert.")
            return False
        if self.config.error or not self.config.source_device or not self.config.backup_device:
            self.fail("Gerätefreigaben oder Konfiguration fehlen; keine Einbindung.")
            return False
        try:
            self.publish("starting", "Einbindung wird geprüft.")
            bindings = self.bindings()
            self.backend.prepare()
            # Ensure both are mapped to the configured identities before first mount.
            selected = {"source": self.config.source_device, "backup": self.config.backup_device}
            for role,binding in bindings.items():
                self.backend.selected_path(binding, selected[role])
            for role,binding in bindings.items():
                if self.bindings() != bindings:
                    raise MountError("Laufwerkszuordnung änderte sich vor dem Mount.")
                logging.info("%s: Nur-Lese-Mount START Zeit=%s",role,local_time(iso_now()))
                try:
                    self.mounted[role] = self.backend.mount(role,binding,selected[role])
                except (OSError,RuntimeError,ValueError):
                    logging.warning("%s: Nur-Lese-Mount FEHLER Zeit=%s",role,local_time(iso_now()))
                    raise
                logging.info("%s: Nur-Lese-Mount ENDE Zeit=%s",role,local_time(iso_now()))
            self.verify_pair()
            self._measure_pair()
            self.publish("mounted", "Beide EXT4-Dateisysteme schreibgeschützt eingebunden.", self.measured)
            return True
        except (OSError, RuntimeError, ValueError) as err:
            self.fail(str(err))
            return False

    def switch_backup(self, writable):
        if not self.config.backup_enabled or self.failed:
            raise MountError("Sicherungs-Mount nicht freigegeben.")
        bindings = self.verify_pair()
        current = self.mounted.get("backup")
        if current is None:
            raise MountError("Backup-Mount nach Fehler nicht mehr bestätigt.")
        if current.writable == writable:
            return
        self.backend.unmount(current)
        del self.mounted["backup"]
        if self.bindings() != bindings:
            raise MountError("Laufwerksidentität beim Mountwechsel verändert.")
        self.mounted["backup"] = self.backend.mount("backup", bindings["backup"],
                                                   self.config.backup_device, writable=writable)
        self.verify_pair()

    def switch_source(self, writable):
        if not self.config.smb_enabled or self.failed or (writable and not self.config.smb_write_enabled):
            raise MountError("Produktiv-Schreibmount nicht freigegeben.")
        bindings = self.verify_pair()
        current=self.mounted["source"]
        if current.writable==writable:
            return
        if self.mounted["backup"].writable:
            raise MountError("Backup muss außerhalb einer Sicherung schreibgeschützt sein.")
        self.backend.unmount(current)
        del self.mounted["source"]
        if self.bindings()!=bindings:
            raise MountError("Laufwerksidentität beim Mountwechsel verändert.")
        self.mounted["source"]=self.backend.mount("source",bindings["source"],
                        self.config.source_device,writable=writable)
        self.verify_pair()
        self._measure_pair()
        self.publish("mounted","SMB-Schreibmount verifiziert." if writable else
                     "Private Nur-Lese-Mounts verifiziert.",self.measured)

    def tick(self):
        if self.failed or set(self.mounted) != {"source","backup"}:
            return False
        try:
            self.verify_pair()
            if self.last_measure is None or self.clock() - self.last_measure >= self.config.capacity_interval_hours * 3600:
                self._measure_pair()
            self.publish("mounted", "SMB-Schreibmount verifiziert." if self.mounted["source"].writable else "Private Nur-Lese-Mounts verifiziert.", self.measured)
            return True
        except (OSError, RuntimeError, ValueError) as err:
            self.fail(str(err))
            return False

    def fail(self, message):
        self.failed = True
        if self.smb:
            self.smb.close()
            self.smb.latch()
        self.measured = {}
        # Invalidate the user-visible cache before attempting an unmount, which
        # can block if a USB bridge is failing. No automatic remount/retry.
        try:
            self.publish("error", message[:1000])
        finally:
            self.cleanup()

    def cleanup(self):
        if self.smb: self.smb.close()
        if self.mounted: logging.info("Unmount START Zeit=%s",local_time(iso_now()))
        for err in self.backend.close():
            logging.error("Unmount: %s", err)
        if self.mounted: logging.info("Unmount ENDE Zeit=%s",local_time(iso_now()))
        self.mounted.clear()

    def stop(self):
        try:
            if not self.failed:
                self.publish("stopped", "Einbindungsprozess beendet.")
        finally:
            self.cleanup()

def main():
    from main import read_config
    setup_logging("NCC-MOUNT")
    fd=inherited_fd()
    stop = Event()
    def halt(*_): stop.set()
    signal.signal(signal.SIGTERM,halt)
    signal.signal(signal.SIGINT,halt)
    cfg=read_config()
    worker = MountWorker(cfg, LinuxBackend(allow_source_write=cfg.smb_enabled and cfg.smb_write_enabled))
    netfd=None
    inbox=Inbox(fd) if fd is not None and worker.config.backup_web_password and worker.config.backup_enabled else None
    try:
        try:
            require_mount_profile()
            caps={CAP_SYS_ADMIN,CAP_DAC_OVERRIDE}
            if worker.config.backup_enabled:
                caps.update({CAP_SETPCAP,17})  # SYS_RAWIO for explicitly requested fresh SMART
            if cfg.smb_enabled:
                caps.update({0,3,5,6,7,8})
                netfd=os.open("/proc/self/ns/net",os.O_RDONLY|os.O_CLOEXEC)
            # Only the optional SMB child needs a stricter AppArmor exec transition.
            # Its fixed executable sets no_new_privs after the transition.
            restrict_caps(caps,lock_privileges=not cfg.smb_enabled)
        except (OSError, RuntimeError) as err:
            worker.fail(str(err))
            return 1
        if worker.start():
            if worker.config.backup_enabled:
                from backup_job import Controller
                from smart import Runner
                from backup_activity import Journal
                try:
                    runner=Runner()
                    runner.preflight(worker.config.standby_minutes,False,backup_enabled=True)
                    controller=Controller(worker,stop,runner=runner,inbox=inbox,activity=Journal())
                except (OSError,RuntimeError,ValueError) as err:
                    publish_backup({"state":"blocked","message":str(err)[:300]})
                    logging.error("Sicherungsdienst nicht verfügbar: %s",err)
                    controller=None
                if cfg.smb_enabled and controller:
                    from smb_service import SmbService
                    worker.smb=SmbService(worker,controller,netfd)
                    controller.before_job=worker.smb.before_job
                next_check=monotonic()+worker.config.scan_interval_minutes*60
                while not stop.is_set() and not worker.failed:
                    if worker.smb:
                        try:
                            worker.smb.tick()
                        except (OSError,RuntimeError,ValueError) as err:
                            worker.fail("SMB-Sicherheitssperre: "+str(err)[:300])
                            return 1
                    if monotonic()>=next_check:
                        if not worker.tick(): return 1
                        next_check=monotonic()+worker.config.scan_interval_minutes*60
                    if controller:
                        try:
                            controller.poll()
                        except (OSError,RuntimeError,ValueError) as err:
                            publish_backup({"state":"failed","message":"Sicherungs-Metadaten oder Steuerung fehlgeschlagen."})
                            logging.error("Sicherungssteuerung beendet: %s",err)
                            if inbox: inbox.pause()
                            if worker.smb:
                                worker.fail("Sicherungssteuerung fehlgeschlagen, SMB beendet.")
                                return 1
                            controller=None
                        if worker.failed: return 1
                    stop.wait(5)
            else:
                while not stop.wait(worker.config.scan_interval_minutes * 60):
                    if not worker.tick():
                        return 1
        return 1 if worker.failed else 0
    finally:
        try:
            if inbox: inbox.pause()
            if fd is not None: os.close(fd)
            if netfd is not None: os.close(netfd)
        finally:
            worker.stop()

if __name__ == "__main__":
    raise SystemExit(main())
