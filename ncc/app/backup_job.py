"""Job controller used only by the isolated, root mount process."""
from __future__ import annotations
from datetime import datetime, timezone
from dataclasses import asdict
import logging
from time import monotonic, time
from backup import BackupError, make_snapshot, MAX_RUN
import os
from backup_state import JobStore, hardware_lock, publish_backup
from mount_state import iso_now
from fixture import fixture_run
from restore import restore_fixture, confirmed_names
from backup_policy import check_health, require_ro_pair, require_capacity, fault_probe
from smart import Runner

ACTIVE = {"checking", "scanning", "copying", "verifying", "committing", "closing", "restoring", "restore_verifying", "policy_testing"}
LABELS = {
    "disabled":"Sicherungstest deaktiviert", "idle":"Bereit – keine Sicherung angefordert",
    "checking":"Laufwerke und SMART werden geprüft", "scanning":"Dateibestand wird ermittelt",
    "copying":"Sicherung wird übertragen", "verifying":"SHA-256-Integritätsprüfung läuft",
    "committing":"Sicherungsstand wird gespeichert", "closing":"Backup-HDD wird schreibgeschützt",
    "restoring":"Testdateien werden wiederhergestellt", "restore_verifying":"Wiederhergestellte Inhalte werden geprüft",
    "policy_testing":"Sperrlogik wird geprüft (Simulation)",
    "success":"Sicherung erfolgreich geprüft", "failed":"Sicherung fehlgeschlagen – keine Freigabe",
    "blocked":"Sicherung gesperrt – Laufwerke prüfen", "interrupted":"Sicherung unterbrochen",
}

class Controller:
    def __init__(self, worker, stop, store=None, publish=publish_backup, runner=None,
                 snapshot=make_snapshot, clock=time, inbox=None, fixture=fixture_run, restore=restore_fixture, probe=fault_probe, activity=None):
        self.worker, self.cfg, self.stop = worker, worker.config, stop
        self.store = store if store is not None else JobStore()
        self.publish = publish
        self.runner = runner if runner is not None else Runner()
        self.snapshot = snapshot
        self.inbox, self.fixture = inbox, fixture
        self.restore, self.probe, self.activity = restore, probe, activity
        self.clock = clock
        self.pair = [self.cfg.source_uuid, self.cfg.backup_uuid]
        self.data = self.store.read()
        if self.data and self.data.get("pair") != self.pair:
            self.data = {}
        if self.data.get("state") in ACTIVE:
            if self.data.get("kind") in ("manual","scheduled","web"):
                self.data["last_real_state"]="interrupted"
            self.data.update(state="interrupted", message="Vorheriger Lauf wurde nicht abgeschlossen.", ended_at=iso_now())
            self.store.save(self.data)
        self.before_job=None
        self.fresh_health={}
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
                require_capacity(fs.f_bavail*(fs.f_frsize or fs.f_bsize))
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
            # Volatile, generation-bound: never reuse monotonic timestamps after restart.
            if self.cfg.smb_enabled:
                self.fresh_health[role]={"binding":asdict(binding),"level":r.level,
                                         "values":r.values,"smart_mono":monotonic()}
            self.data["health"]=result
            self.emit(force=True)
            if check_health(role,r.level,r.values,(manual and self.cfg.backup_allow_critical_source) or self.cfg.development_override()):
                self.data["rescue"]=True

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
                if self.before_job and kind!="policy_test": self.before_job(kind)
                self.run(kind)

    def run(self, kind):
        if self.worker.failed or self.stop.is_set():
            return
        if kind not in ("manual","scheduled","web","fixture","restore","policy_test"):
            raise ValueError("Unbekannter Sicherungsauftrag.")
        if kind in ("web","fixture","restore","policy_test") and not self.cfg.backup_web_password:
            raise ValueError("Webaufträge deaktiviert.")
        if kind=="manual" and not self.store.claim(self.cfg.backup_request_id):
            return
        manual=kind!="scheduled"
        self.started=monotonic()
        self.last_guard=-2
        last=self.data.get("last_success")
        last_fixture=self.data.get("last_fixture_success")
        last_restore=self.data.get("last_restore_success")
        last_policy=self.data.get("last_policy_success")
        recovery=self.data.get("smb_recovery_required",False)
        real=kind in ("manual","scheduled","web")
        last_real=self.data.get("last_real_state")
        # Existing 0.4.2 real success is accepted only if it was the last actual job.
        if last_real is None and self.data.get("kind") in ("manual","scheduled","web"):
            last_real=self.data.get("state")
        attempt=self.data.get("attempt_epoch") if kind in ("fixture","restore","policy_test") else self.clock()
        self.data={"pair":self.pair,"state":"checking","message":"","kind":kind,
                   "attempt_epoch":attempt,"started_at":iso_now(),"last_success":last,
                   "last_fixture_success":last_fixture,"last_restore_success":last_restore,
                   "last_policy_success":last_policy,"progress":{},
                   "last_real_state":"checking" if real else last_real,"smb_recovery_required":recovery}
        self.store.save(self.data)
        self.emit(force=True)
        logging.info("Sicherung gestartet (%s).",kind)
        success=None
        error=None
        phase="blocked"
        switched=False
        activity_started=False
        try:
            if kind=="policy_test":
                self.progress("policy_testing",{})
                success=self.probe()
            else:
                # The actual job uses the same policy functions as the isolated
                # self-test. A partial/RW pair may never begin a backup.
                require_ro_pair(self.worker.mounted)
                if kind=="restore":
                    confirmed_names(last_fixture)
                if self.activity:
                    self.activity.begin(kind)
                    activity_started=True
                self.health(manual)
                self.guard()
                if kind=="restore":
                    phase="failed"
                    # No mount transitions and no writes to either HDD.
                    success=self.restore(self.worker.mounted["backup"].target,
                                         self.cfg.source_uuid,last_fixture,self.guard,self.progress)
                    self.health(manual)
                    self.worker.verify_pair()
                    require_ro_pair(self.worker.mounted)
                else:
                    fs=os.statvfs(self.worker.mounted["backup"].target)
                    require_capacity(fs.f_bavail*(fs.f_frsize or fs.f_bsize))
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
            if activity_started:
                try:
                    self.activity.end()
                except (OSError,ValueError,RuntimeError) as err:
                    logging.error("Aktivitätsprotokoll konnte nicht abgeschlossen werden: %s",err)
                    error="Aktivitätsprotokoll nicht bestätigt."
                    phase="failed"
            duration=round(max(0,monotonic()-self.started),3)
            self.data["duration_seconds"]=duration
            if success is not None and error is None:
                result=success | {"at":iso_now(),"rescue":bool(self.data.get("rescue")),"duration_seconds":duration}
                messages={"fixture":"Testdateien und beide Generationen geprüft; keine Nutzdatensicherung.",
                          "restore":"Beide Testgenerationen unabhängig wiederhergestellt und Sollinhalte geprüft.",
                          "policy_test":"Sperrlogik-Selbsttest bestanden (simulierte Fälle, keine Hardwarezugriffe)."}
                keys={"fixture":"last_fixture_success","restore":"last_restore_success","policy_test":"last_policy_success"}
                self.data.update(state="success",message=messages.get(kind,"Dateibestand und SHA-256 geprüft."),progress=success)
                self.data[keys.get(kind,"last_success")]=result
            else:
                self.data.update(state=phase,message=error or "Sicherung nicht bestätigt.")
            if kind!="policy_test" and self.data["state"]!="success":
                self.data["smb_recovery_required"]=True
            if real:
                self.data["last_real_state"]=self.data["state"]
                self.data["smb_recovery_required"]=self.data["state"]!="success"
            self.data["ended_at"]=iso_now()
            self.store.save(self.data)
            self.emit(force=True)
            self.started=None
            logging.info("Sicherung beendet: %s",self.data["state"])
