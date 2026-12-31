"""Privileged, network-isolated worker. No network listener, no command input."""
from __future__ import annotations
from dataclasses import asdict
import logging
import signal
from threading import Event
from time import monotonic

from inventory import scan, match_pair
from mount_core import Binding, LinuxBackend, MountError
from mount_state import state_record, write_state, iso_now
from privileges import restrict_caps, require_mount_profile, CAP_SYS_ADMIN, CAP_DAC_OVERRIDE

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

    def bindings(self):
        inv = self.scanner()
        a,b = match_pair(self.config.source_uuid, self.config.backup_uuid, inv)
        if a.state != "detected" or b.state != "detected":
            raise MountError(f"Zuordnung unvollständig: Produktiv-HDD: {a.message} Backup-HDD: {b.message}")
        return {"source": Binding.from_partition(a.partition), "backup": Binding.from_partition(b.partition)}

    def publish(self, state, message, roles=None):
        data = state_record(state, message, roles)
        data["heartbeat_mono"] = self.clock()
        self.publisher(data)
        logging.info("Einbindung: %s – %s", state, message)

    def verify_pair(self):
        bindings = self.bindings()
        for role, mounted in self.mounted.items():
            self.backend.verify(mounted,bindings[role])
        return bindings

    def _measure_pair(self):
        # Do not publish either measurement unless both were verified successfully.
        measured = {}
        now = self.clock()
        for role,mounted in self.mounted.items():
            logging.info("%s: Speicherplatzmessung START UTC=%s",role,iso_now())
            try:
                capacity = self.backend.measure(mounted)
            except (OSError,RuntimeError,ValueError):
                logging.warning("%s: Speicherplatzmessung FEHLER UTC=%s",role,iso_now())
                raise
            logging.info("%s: Speicherplatzmessung ENDE UTC=%s",role,iso_now())
            measured[role] = capacity | {
                "binding": asdict(mounted.binding), "mount_id": mounted.mount_id,
                "measured_mono": now, "measured_at": iso_now(),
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
                logging.info("%s: Nur-Lese-Mount START UTC=%s",role,iso_now())
                try:
                    self.mounted[role] = self.backend.mount(role,binding,selected[role])
                except (OSError,RuntimeError,ValueError):
                    logging.warning("%s: Nur-Lese-Mount FEHLER UTC=%s",role,iso_now())
                    raise
                logging.info("%s: Nur-Lese-Mount ENDE UTC=%s",role,iso_now())
            self.verify_pair()
            self._measure_pair()
            self.publish("mounted", "Beide EXT4-Dateisysteme schreibgeschützt eingebunden.", self.measured)
            return True
        except (OSError, RuntimeError, ValueError) as err:
            self.fail(str(err))
            return False

    def tick(self):
        if self.failed or set(self.mounted) != {"source","backup"}:
            return False
        try:
            self.verify_pair()
            if self.last_measure is None or self.clock() - self.last_measure >= self.config.capacity_interval_hours * 3600:
                self._measure_pair()
            self.publish("mounted", "Private Nur-Lese-Mounts verifiziert.", self.measured)
            return True
        except (OSError, RuntimeError, ValueError) as err:
            self.fail(str(err))
            return False

    def fail(self, message):
        self.failed = True
        self.measured = {}
        # Invalidate the user-visible cache before attempting an unmount, which
        # can block if a USB bridge is failing. No automatic remount/retry.
        try:
            self.publish("error", message[:1000])
        finally:
            self.cleanup()

    def cleanup(self):
        if self.mounted: logging.info("Unmount START UTC=%s",iso_now())
        for err in self.backend.close():
            logging.error("Unmount: %s", err)
        if self.mounted: logging.info("Unmount ENDE UTC=%s",iso_now())
        self.mounted.clear()

    def stop(self):
        try:
            if not self.failed:
                self.publish("stopped", "Einbindungsprozess beendet.")
        finally:
            self.cleanup()

def main():
    from main import read_config
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [NCC-MOUNT] %(message)s")
    stop = Event()
    def halt(*_): stop.set()
    signal.signal(signal.SIGTERM,halt)
    signal.signal(signal.SIGINT,halt)
    worker = MountWorker(read_config(), LinuxBackend())
    try:
        try:
            require_mount_profile()
            restrict_caps({CAP_SYS_ADMIN,CAP_DAC_OVERRIDE})
        except (OSError, RuntimeError) as err:
            worker.fail(str(err))
            return 1
        if worker.start():
            while not stop.wait(worker.config.scan_interval_minutes * 60):
                if not worker.tick():
                    return 1
        return 1 if worker.failed else 0
    finally:
        worker.stop()

if __name__ == "__main__":
    raise SystemExit(main())
