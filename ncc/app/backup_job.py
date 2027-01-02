"""Job controller used only by the isolated, root mount process."""
from __future__ import annotations
from datetime import datetime, timezone
import logging
from time import monotonic, time
from backup import BackupError, make_snapshot, MAX_RUN, RESERVE
import os
from backup_state import JobStore, hardware_lock, publish_backup
from mount_state import iso_now
from fixture import fixture_run
from smart import Runner

ACTIVE = {"checking", "scanning", "copying", "verifying", "committing", "closing"}
LABELS = {
    "disabled":"Sicherungstest deaktiviert", "idle":"Bereit – keine Sicherung angefordert",
    "checking":"Laufwerke und SMART werden geprüft", "scanning":"Dateibestand wird ermittelt",
    "copying":"Sicherung wird übertragen", "verifying":"SHA-256-Integritätsprüfung läuft",
    "committing":"Sicherungsstand wird gespeichert", "closing":"Backup-HDD wird schreibgeschützt",
    "success":"Sicherung erfolgreich geprüft", "failed":"Sicherung fehlgeschlagen – keine Freigabe",
    "blocked":"Sicherung gesperrt – Laufwerke prüfen", "interrupted":"Sicherung unterbrochen",
}

class Controller:
    def __init__(self, worker, stop, store=None, publish=publish_backup, runner=None,
                 snapshot=make_snapshot, clock=time, inbox=None, fixture=fixture_run):
        self.worker, self.cfg, self.stop = worker, worker.config, stop
        self.store = store if store is not None else JobStore()
        self.publish = publish
        self.runner = runner if runner is not None else Runner()
        self.snapshot = snapshot
        self.inbox, self.fixture = inbox, fixture
        self.clock = clock
        self.pair = [self.cfg.source_uuid, self.cfg.backup_uuid]
        self.data = self.store.read()
        if self.data and self.data.get("pair") != self.pair:
            self.data = {}
        if self.data.get("state") in ACTIVE:
            self.data.update(state="interrupted", message="Vorheriger Lauf wurde nicht abgeschlossen.", ended_at=iso_now())
            self.store.save(self.data)
        self.started = None
        self.last_publish = -1.0
        self.emit(force=True)

    def emit(self, force=False):
        now=monotonic()
        if not force and now-self.last_publish < 1:
            return
        self.last_publish=now
        self.publish({"state":self.data.get("state","idle"), "message":self.data.get("message",""),
                      "heartbeat_mono":now, "request_id":self.cfg.backup_request_id,
                      "interval_hours":self.cfg.backup_interval_hours, **self.data,
                      "pair":self.pair, "next_at":self.next_at()})

    def next_at(self):
        if not self.cfg.backup_interval_hours:
            return None
        last=self.data.get("attempt_epoch")
        due=(last + self.cfg.backup_interval_hours*3600) if isinstance(last,(int,float)) else self.clock()
        return datetime.fromtimestamp(due,timezone.utc).isoformat(timespec="seconds")

    def progress(self, phase, fields):
        changed=phase!=self.data.get("state")
        self.data.update(state=phase, progress=fields)
        if changed:
            logging.info("Sicherungsphase: %s", phase)
        self.emit(force=changed)

    def due(self):
        ident=self.cfg.backup_request_id
        if ident and not self.store.consumed(ident):
            return "manual"
        if self.cfg.backup_interval_hours:
            last=self.data.get("attempt_epoch")
            if last is None or self.clock() >= last + self.cfg.backup_interval_hours*3600:
                return "scheduled"
        return None

    def guard(self):
        if self.stop.is_set() or (self.started is not None and monotonic()-self.started > MAX_RUN):
            raise BackupError("Sicherung abgebrochen oder Zeitlimit erreicht.")
        # Guard is called on every file/chunk; only passive kernel/udev reads,
        # throttled to 1 second except explicit force before mount transitions.
        now=monotonic()
        if now-getattr(self,"last_guard",-2) >= 1:
            self.worker.verify_pair()
            mounted=self.worker.mounted.get("backup")
            if mounted and mounted.writable:
                fs=os.statvfs(mounted.target)
                if fs.f_bavail*(fs.f_frsize or fs.f_bsize)<RESERVE:
                    raise BackupError("Backup-Festplatte hat zu wenig freien Speicher.")
            self.last_guard=now
            self.emit()

    def health(self, manual):
        bindings=self.worker.verify_pair()
        result={}
        for role, binding in bindings.items():
            selection=getattr(self.cfg,role+"_device")
            if self.stop.is_set():
                raise BackupError("Sicherung abgebrochen.")
            r=self.runner.run("backup_full", binding, selection)
            self.worker.verify_pair()
            result[role]={"level":r.level,"values":r.values,"at":iso_now()}
            self.data["health"]=result
            self.emit(force=True)
            okay=r.level=="ok"
            # Narrow explicit rescue exception: only manual reads from a known
            # critical source with complete sector data. Never for the backup.
            rescue=(role=="source" and manual and self.cfg.backup_allow_critical_source
                    and r.level=="critical" and isinstance(r.values,dict)
                    and all(type(r.values.get(k)) is int for k in ("reallocated","pending","uncorrectable")))
            if rescue:
                self.data["rescue"]=True
            if not (okay or rescue):
                raise BackupError("SMART nicht freigegeben: "+role)

    def poll(self):
        self.emit()
        kind=self.due()
        if self.stop.is_set() or self.worker.failed:
            if self.inbox: self.inbox.pause()
            return
        if self.inbox and not kind:
            self.inbox.offer()
        pending=self.inbox and self.inbox.pending()
        if not kind and not pending:
            return
        with hardware_lock() as locked:
            if not locked:
                return
            web_kind=self.inbox.take() if pending else None
            if web_kind:
                kind=web_kind
            if kind:
                if self.inbox: self.inbox.pause()
                self.run(kind)

    def run(self, kind):
        if self.worker.failed or self.stop.is_set():
            return
        if kind not in ("manual","scheduled","web","fixture"):
            raise ValueError("Unbekannter Sicherungsauftrag.")
        if kind in ("web","fixture") and not self.cfg.backup_web_password:
            raise ValueError("Webaufträge deaktiviert.")
        if kind=="manual" and not self.store.claim(self.cfg.backup_request_id):
            return
        manual=kind!="scheduled"
        self.started=monotonic()
        self.last_guard=-2
        last=self.data.get("last_success")
        last_fixture=self.data.get("last_fixture_success")
        attempt=self.data.get("attempt_epoch") if kind=="fixture" else self.clock()
        self.data={"pair":self.pair,"state":"checking","message":"","kind":kind,
                   "attempt_epoch":attempt,"started_at":iso_now(),"last_success":last,
                   "last_fixture_success":last_fixture,"progress":{}}
        self.store.save(self.data)
        self.emit(force=True)
        logging.info("Sicherung gestartet (%s).",kind)
        success=None
        error=None
        phase="blocked"
        switched=False
        try:
            self.health(manual)
            self.guard()
            phase="failed"
            self.worker.publish("backup_running","Sicherung aktiv; keine Dateifreigaben.")
            switched=True
            self.worker.switch_backup(True)
            self.last_guard=-2
            self.guard()
            previous=last.get("snapshot") if isinstance(last,dict) else None
            if kind=="fixture":
                success=self.fixture(self.worker.mounted["backup"].target,
                                     self.cfg.source_uuid,self.guard,self.progress,
                                     before_commit=lambda:self.health(manual))
            else:
                success=self.snapshot(self.worker.mounted["source"].target,
                                      self.worker.mounted["backup"].target,
                                      self.cfg.source_uuid,previous,self.guard,self.progress,
                                      before_commit=lambda:self.health(manual))
            self.guard()
        except (OSError, RuntimeError, ValueError, RecursionError, TimeoutError) as err:
            error=str(err)[:300]
            logging.warning("Sicherung abgebrochen: %s", error)
        finally:
            if switched:
                try:
                    self.progress("closing",self.data.get("progress",{}))
                    # Restore normal RO mount, even after transfer errors.
                    self.worker.switch_backup(False)
                    self.worker.verify_pair()
                    self.worker._measure_pair()
                    self.worker.publish("mounted","Private Nur-Lese-Mounts verifiziert.",self.worker.measured)
                except (OSError,RuntimeError,ValueError) as err:
                    error="Rückkehr zur Nur-Lese-Einbindung fehlgeschlagen."
                    phase="failed"
                    self.worker.fail(str(err))
            duration=round(max(0,monotonic()-self.started),3)
            self.data["duration_seconds"]=duration
            if success is not None and error is None:
                result=success | {"at":iso_now(),"rescue":bool(self.data.get("rescue")),"duration_seconds":duration}
                self.data.update(state="success",message=("Testdateien und beide Generationen geprüft; keine Nutzdatensicherung." if kind=="fixture" else "Dateibestand und SHA-256 geprüft."),progress=success)
                self.data["last_fixture_success" if kind=="fixture" else "last_success"]=result
            else:
                self.data.update(state=phase,message=error or "Sicherung nicht bestätigt.")
            self.data["ended_at"]=iso_now()
            self.store.save(self.data)
            self.emit(force=True)
            self.started=None
            logging.info("Sicherung beendet: %s",self.data["state"])
