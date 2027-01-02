"""Separate hardware process: no listener, no HTTP control channel, no mounts."""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime, timedelta
import logging
from localtime import local_time, setup_logging
import signal
from threading import Event
from time import monotonic
from inventory import scan,match_pair
from mount_core import Binding, LinuxBackend, MountError, CLONE_NEWNET
from mount_state import read_state, checked_capacity, state_record, iso_now, fresh
from privileges import restrict_caps, require_mount_profile, status_caps
from smart import Runner
from smart_state import write_smart
from block_io import Tracker, read_counters, observation
from standby_test import Claims, QUIET_SECONDS, SMART_MAX_AGE
from backup_state import hardware_lock
from backup_activity import read_activity, scope as activity_scope
from scsi_io import Tracker as ScsiTracker, read_counters as read_scsi, delta as scsi_delta

CAP_SYS_RAWIO=17
_UNSAMPLED=object()

class Worker:
    def __init__(self,config,runner,scanner=scan,mount_reader=read_state,publish=write_smart,clock=monotonic,io_reader=read_counters,claims=None,scsi_reader=read_scsi,activity_reader=read_activity):
        self.cfg=config
        self.runner=runner
        self.scanner=scanner
        self.mount_reader=mount_reader
        self.publish=publish
        self.clock=clock
        self.io_reader=io_reader
        self.io_trackers={}
        self.scsi_reader=scsi_reader
        self.activity_reader=activity_reader
        self.scsi_trackers={}
        self.claims=claims if claims is not None else Claims()
        self.test_finished=False
        self.test_claimed=False
        self.test_hold_until=None
        self.test_post_pending=False
        self.roles={}
        self.bindings={}
        self.devices={"source":config.source_device,"backup":config.backup_device}
        self.blocked=set()
        self.last_query={}
        self.last_full={}
        self.last_full_attempt={}
        self.failed=False

    def regular_deadline(self,role,now=None):
        # Use the caller's single monotonic snapshot for the due comparison.
        # An absent timestamp is immediately due, not a moving future deadline.
        if now is None:
            now=self.clock()
        power=(self.last_query[role]+self.cfg.power_interval(role)*60
               if role in self.last_query else now)
        interval=self.cfg.smart_interval_hours*3600
        if role not in self.last_full or now-self.last_full[role]>=interval:
            # Retry a skipped full read at a normal power slot or SMART interval.
            smart=(self.last_full_attempt[role]+interval
                   if role in self.last_full_attempt else now)
        else:
            smart=self.last_full[role]+interval
        return min(power,smart)

    def deadline_iso(self,deadline):
        return (datetime.fromisoformat(iso_now())+
                timedelta(seconds=max(0,deadline-self.clock()))).isoformat(timespec="seconds")

    def update_schedule(self,role,row):
        if role in self.blocked:
            row["next_ata_at"]=None
            row["next_ata_kind"]="blocked"
            return
        if role=="backup" and self.test_post_pending:
            row["next_ata_at"]=row["standby_test"].get("hold_until") or self.deadline_iso(self.test_hold_until)
            row["next_ata_kind"]="post_test"
            return
        deadline=self.regular_deadline(role)
        kind="regular"
        if role=="backup" and not self.test_finished and self.cfg.backup_standby_test_id:
            test=row.get("standby_test",{})
            io=row.get("block_io",{})
            if test.get("state") in ("waiting_io","ready") and io.get("state") in ("baseline","observed"):
                earliest=self.clock()+max(0,QUIET_SECONDS-io.get("quiet_seconds",0))
                if earliest<deadline:
                    deadline,kind=earliest,"possible_test"
        row["next_ata_at"]=self.deadline_iso(deadline)
        row["next_ata_kind"]=kind

    def record(self,state,message):
        if state=="monitoring":
            for role,row in self.roles.items():
                self.update_schedule(role,row)
        data=state_record(state,message,self.roles if state=="monitoring" else {})
        data["heartbeat_mono"]=self.clock()
        self.publish(data)

    def verify(self):
        matches=match_pair(self.cfg.source_uuid,self.cfg.backup_uuid,self.scanner())
        mstate,detail,_=checked_capacity(self.mount_reader(),self.cfg,matches,self.clock())
        if mstate!="mounted":
            raise MountError("Beide bestätigten Nur-Lese-Mounts erforderlich: "+detail)
        bindings={role:Binding.from_partition(m.partition) for role,m in zip(self.devices,matches)}
        # This version deliberately supports only direct whole-disk SATA filesystems.
        for role,m in zip(self.devices,matches):
            if m.partition.device_type!="disk":
                raise MountError("SMART setzt direkt formatierte USB-SATA-HDDs voraus.")
            LinuxBackend.selected_path(bindings[role],self.devices[role])
        if self.bindings and bindings!=self.bindings:
            raise MountError("Laufwerksgeneration geändert; SMART gestoppt.")
        return bindings

    def start(self):
        if self.cfg.error or not self.cfg.smart_enabled or not self.cfg.mount_enabled:
            raise MountError("SMART-/Mount-Konfiguration nicht freigegeben.")
        self.bindings=self.verify()
        for role,b in self.bindings.items():
            self.io_trackers[role]=Tracker()
            self.scsi_trackers[role]=ScsiTracker()
            self.roles[role]={"binding":asdict(b),"power":"unknown","level":"unknown","values":{},"command_history":[],
                              "timer_state":"pending" if self.cfg.standby_timer_enabled else "disabled"}
        request_id=self.cfg.backup_standby_test_id
        test={"id":request_id,"state":"disabled" if not request_id else "waiting_health"}
        self.roles["backup"]["standby_test"]=test
        if request_id:
            try:
                if self.claims.consumed(request_id):
                    self.test_finished=True
                    test["state"]="consumed"
            except (OSError,ValueError):
                self.test_finished=True
                test["state"]="claim_error"
        self.record("monitoring","SMART-Überwachung gestartet.")

    def command(self,role,operation,minutes=None):
        if operation=="standby_now" and (role!="backup" or not self.test_claimed):
            raise MountError("Direkter Standby nur für die bestätigte Backup-HDD mit verbrauchter Testnummer.")
        self.verify()
        row=self.roles[role]
        before=self.scsi_values(role)
        self.sample_scsi(role,values=before)
        event={"operation":operation,"start_at":iso_now()}
        if minutes is not None:
            event["minutes"]=minutes
        row["command_history"].append(event)
        row["command_history"]=row["command_history"][-24:]
        logging.info("%s: ATA START %s Zeit=%s",role,operation,local_time(event["start_at"]))
        try:
            reading=self.runner.run(operation,self.bindings[role],self.devices[role],minutes)
            self.verify()
            event.update(result=reading.power,smart=reading.level,
                         timer_ack=reading.timer_ok,standby_ack=reading.standby_ok)
            return reading
        except (OSError,RuntimeError,ValueError):
            event["result"]="error"
            raise
        finally:
            event["end_at"]=iso_now()
            after=self.scsi_values(role)
            event["scsi_delta"]=scsi_delta(before,after)
            # Close the command window even on failure. Never attribute its
            # aggregate requests (which may include concurrent I/O) to outsiders.
            self.sample_scsi(role,values=after,command_window=True)
            logging.info("%s: ATA ENDE %s Zeit=%s Ergebnis=%s SCSI-Fenster=%s",
                         role,operation,local_time(event["end_at"]),event.get("result","error"),event["scsi_delta"])

    def scsi_values(self,role):
        try:
            return self.scsi_reader(self.bindings[role])
        except (OSError,ValueError):
            return None

    def sample_scsi(self,role,*,values=_UNSAMPLED,command_window=False):
        if values is _UNSAMPLED:
            values=self.scsi_values(role)
        tracker=self.scsi_trackers[role]
        record=self.activity_reader() if self.cfg.backup_enabled and not command_window else None
        now=self.clock()
        classification=activity_scope(record,tracker.previous_mono,now) if self.cfg.backup_enabled and not command_window else None
        sample=tracker.sample(values,now,command_window=command_window,interval_scope=classification)
        previous=self.roles[role].get("scsi_io",{})
        self.roles[role]["scsi_io"]=sample
        if sample["state"]=="observed" and any(sample["interval"].values()):
            logging.info("%s: SCSI-Zähler geändert (%s): %s",role,
                         {"ata_window":"ATA-Befehlsfenster","backup_overlap":"zeitlich überlappend mit NCC-Auftrag (gemischt möglich)",
                          "unclassified":"Zuordnung unbestätigt","outside_ata":"außerhalb bekannter NCC-Aufträge"}.get(sample["interval_scope"],"unbekannt"),
                         sample["interval"])
        elif previous.get("state")!=sample["state"] and sample["state"]=="unknown":
            logging.info("%s: passive SCSI-Zähler nicht verfügbar.",role)
        if (sample["outside_ata"]["state"]=="repeated"
                and previous.get("outside_ata",{}).get("state")!="repeated"):
            logging.warning("%s: Wiederholte SCSI-Anforderungen außerhalb bekannter NCC-Aufträge; "
                            "mögliche Fremdzugriffe, Verursacher nicht bestimmt.",role)
        return sample

    def sample_io(self,role,*,timer_baseline=False):
        try:
            values=self.io_reader(self.bindings[role])
        except (OSError,ValueError):
            values=None
        sample=self.io_trackers[role].sample(values,self.clock(),timer_baseline=timer_baseline)
        prior=self.roles[role].get("block_io",{}).get("state")
        self.roles[role]["block_io"]=sample
        if sample["state"]=="observed" and sample["interval_activity"]:
            logging.info("%s: Block-I/O seit %s: %d Lese-, %d Schreib-, %d Flush-Vorgänge; %d min ohne beobachtete Aktivität.",
                         role,"Timer" if sample["scope"]=="timer" else "Messbasis",sample["reads"],sample["writes"],sample["flushes"],sample["quiet_seconds"]//60)
        elif sample["state"]=="unknown" and prior!="unknown":
            logging.info("%s: Passive Block-I/O-Zähler nicht verfügbar.",role)
        return sample

    def test_readiness(self,row,io):
        if "backup" in self.blocked:
            return "blocked"
        now=self.clock()
        vals=row.get("values",{})
        if (row["level"]!="ok" or not fresh(row.get("smart_mono"),now,SMART_MAX_AGE)
                or any(type(vals.get(k)) is not int or vals[k]!=0
                       for k in ("reallocated","pending","uncorrectable"))):
            return "waiting_health"
        # Test eligibility retains the stricter 2 h freshness bound, even if
        # normal power polling has a 24 h interval. Never use day-old health.
        if (row["power"]!="active_idle" or not fresh(row.get("power_mono"),now,
                 min(SMART_MAX_AGE,self.cfg.power_interval("backup")*60+180))):
            return "waiting_power"
        if (io.get("state")!="observed" or io.get("interval_activity") is not False
                or io.get("in_flight")!=0 or io.get("quiet_seconds",0)<QUIET_SECONDS):
            return "waiting_io"
        return "ready"

    def maybe_test_backup(self,row,io):
        """One additional guarded command, only after an explicit durable request."""
        if not self.cfg.backup_standby_test_id or self.test_finished:
            return False
        test=row["standby_test"]
        test["state"]=self.test_readiness(row,io)
        if test["state"]!="ready":
            return False

        self.verify()
        # Claim before any command: even a crash/timeout may not trigger a retry.
        self.test_finished=True
        try:
            if not self.claims.claim(test["id"]):
                test["state"]="consumed"
                return False
        except (OSError,ValueError):
            test["state"]="claim_error"
            logging.warning("backup: Standby-Testnummer konnte nicht dauerhaft beansprucht werden.")
            return False

        # A final passive comparison closes the gap as far as kernel counters
        # can show it. A changed/unknown sample consumes the request, no ATA.
        self.verify()
        try:
            current=self.io_reader(self.bindings["backup"])
        except (OSError,ValueError):
            current=None
        if current is None or current!=self.io_trackers["backup"].previous or current[8]!=0:
            test["state"]="aborted_activity"
            logging.warning("backup: Standby-Test abgebrochen (I/O oder Messung geändert).")
            return True

        hold_seconds=self.cfg.backup_standby_hold_hours*3600
        test.update(state="attempting",command_at=iso_now(),hold_minutes=hold_seconds//60)
        logging.info("backup: einmaliger Standby-Test %d; anschließend mindestens %d min keine ATA-Abfrage.",
                     test["id"],hold_seconds//60)
        self.record("monitoring","Einmaliger Backup-Standby-Test wird ausgeführt.")
        self.test_claimed=True
        try:
            r=self.command("backup","standby_now")
        finally:
            self.test_claimed=False
        now=self.clock()
        self.sample_scsi("backup")
        self.last_query["backup"]=now
        self.test_hold_until=now+hold_seconds
        test["hold_until"]=self.deadline_iso(self.test_hold_until)
        test["detail"]=r.detail
        if r.standby_ok:
            test["state"]="accepted"
            self.test_post_pending=True
            # The ACK is NOT proof of a sleeping disk.
            row.update(power="unknown",power_at=None,power_mono=now,
                       standby_observation="unknown",detail=r.detail)
        elif r.power=="standby":
            test["state"]="already_standby"
            self.test_post_pending=True
            row.update(power="standby",power_at=iso_now(),power_mono=now,
                       standby_observation="standby_reported",detail=r.detail)
        else:
            test["state"]="unconfirmed"
            self.blocked.add("backup")
            row.update(power="unknown",power_at=None,power_mono=now,
                       standby_observation="unknown",blocked=True,detail=r.detail)
        logging.info("backup: Standby-Test %d / %s – %s",test["id"],test["state"],r.detail)
        return True

    def tick(self):
        self.verify()
        for role,row in self.roles.items():
            # Always passive, including when further ATA commands are blocked.
            io=self.sample_io(role)
            self.sample_scsi(role)
            if role=="backup":
                if self.maybe_test_backup(row,io):
                    continue
                if self.test_hold_until is not None and self.clock()<self.test_hold_until:
                    continue
            if role in self.blocked:
                continue
            now=self.clock()
            post_test = role=="backup" and self.test_post_pending
            # An explicit post-test reading is due at the end of the hold,
            # even if the configured normal power interval is much longer.
            if not post_test and now<self.regular_deadline(role,now):
                continue
            full=role not in self.last_full or now-self.last_full[role]>=self.cfg.smart_interval_hours*3600
            # First reading after the quiet observation window is power-only.
            if post_test: full=False
            operation="full" if full else "power"
            r=self.command(role,operation)
            at=iso_now(); now=self.clock()
            self.last_query[role]=now
            row.update(power=r.power,power_at=at,power_mono=now,detail=r.detail)
            if post_test:
                self.test_post_pending=False
                if role not in self.last_full or now-self.last_full[role]>=self.cfg.smart_interval_hours*3600:
                    self.last_full_attempt[role]=now
                row["standby_test"].update(post_power=r.power,post_at=at)
                logging.info("backup: erste Energiezustandsprüfung nach Standby-Test: %s",r.power)
            if full:
                self.last_full_attempt[role]=now
                row["smart_attempt_at"]=at
                if r.power=="active_idle":
                    self.last_full[role]=now
                    # Last readings are retained on incomplete/failed attempts, but not declared healthy.
                    if r.values is not None or r.level=="critical":
                        row.update(level=r.level,values=r.values or {},smart_at=at,smart_mono=now)
                    else:
                        if row["level"] not in ("critical","warning"): row["level"]="unknown"
                elif r.power in ("unsupported","unknown"):
                    # Unknown power guard: no repeating ATA commands until restart.
                    self.blocked.add(role)
                    row["blocked"]=True
                    if row["level"] not in ("critical","warning"): row["level"]="unknown"
                    if row["timer_state"]=="pending": row["timer_state"]="unsupported"
            elif r.power in ("unsupported","unknown"):
                self.blocked.add(role)
                row["blocked"]=True
                if row["level"] not in ("critical","warning"): row["level"]="unknown"
                if row["timer_state"]=="pending": row["timer_state"]="unsupported"
            if (not post_test and r.power=="active_idle" and row["timer_state"]=="pending"
                    and row["level"]=="ok" and fresh(row.get("smart_mono"),now,SMART_MAX_AGE)):
                timer=self.command(role,"timer",self.cfg.standby_minutes)
                row["timer_at"]=iso_now()
                if timer.timer_ok:
                    row["timer_state"]="applied"
                    # No ordinary I/O before the ACK is attributed to the timer window.
                    io=self.sample_io(role,timer_baseline=True)
                elif timer.power=="standby":
                    row["timer_state"]="pending"
                else:
                    row["timer_state"]="error"
                    row["timer_detail"]=timer.detail
                    if timer.power in ("unknown","unsupported"):
                        self.blocked.add(role)
                        row["blocked"]=True
                        if row["level"] not in ("critical","warning"): row["level"]="unknown"
                row.update(power=timer.power,power_at=row["timer_at"],power_mono=self.clock())
                self.last_query[role]=self.clock()
            # Refresh the waiting label immediately after a new successful SMART/power
            # result; do not make the user wait for the next passive tick.
            if role=="backup" and self.cfg.backup_standby_test_id and not self.test_finished:
                row["standby_test"]["state"]=self.test_readiness(row,io)
            row["standby_observation"]=observation(row["power"],row["timer_state"],io,self.cfg.standby_minutes)
            logging.info("%s: %s / SMART %s / Standby-Timer %s / Beobachtung %s",
                         role,row["power"],row["level"],row["timer_state"],row["standby_observation"])
            if row.get("blocked") or row["level"] == "unknown" and r.power != "standby":
                logging.warning("%s: %s",role,r.detail)
            self.record("monitoring","SMART-/Energiezustand zwischengespeichert.")
        count=len(self.blocked)
        message=("ATA-Abfragen für beide Laufwerke bis zum Neustart ausgesetzt." if count==2 else
                 "ATA-Abfragen für ein Laufwerk bis zum Neustart ausgesetzt." if count==1 else
                 "SMART-Überwachung aktiv.")
        self.record("monitoring",message)

def main():
    from main import read_config
    setup_logging("NCC-SMART")
    stop=Event()
    def halt(*_): stop.set()
    signal.signal(signal.SIGTERM,halt); signal.signal(signal.SIGINT,halt)
    cfg=read_config()
    worker=Worker(cfg,Runner())
    try:
        require_mount_profile()
        backend=LinuxBackend()
        backend._checked(backend.lib.unshare(CLONE_NEWNET),"Privaten SMART-Netzwerk-Namespace erstellen")
        restrict_caps({1,CAP_SYS_RAWIO})
        if not status_caps()["CapEff"] & (1<<CAP_SYS_RAWIO):
            raise RuntimeError("SYS_RAWIO fehlt; SMART wird nicht ausgeführt.")
        logging.info("%s; nur feste SAT-Befehle, kein Netzwerk.",worker.runner.version())
        worker.runner.preflight(cfg.standby_minutes,cfg.standby_timer_enabled,bool(cfg.backup_standby_test_id))
        logging.info("Syntax-Selbsttest ohne Laufwerkszugriff bestanden.")
        # Mount worker starts concurrently. Wait without touching the hardware.
        deadline=monotonic()+120
        while not stop.is_set() and read_state().get("state")=="starting" and monotonic()<deadline:
            stop.wait(1)
        if stop.is_set():
            return 0
        tick=cfg.passive_io_interval_minutes*60
        if cfg.backup_enabled:
            # One hardware command stream; never race a backup mount transition.
            started=False
            while not stop.is_set():
                with hardware_lock() as locked:
                    if locked:
                        if not started:
                            worker.start()
                            started=True
                        worker.tick()
                stop.wait(tick if locked else 5)
        else:
            worker.start()
            worker.tick()
            while not stop.wait(tick):
                worker.tick()
        worker.record("stopped","SMART-Überwachung beendet.")
        return 0
    except (OSError,RuntimeError,ValueError) as err:
        worker.record("error",str(err)[:1000])
        logging.error("%s",err)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
