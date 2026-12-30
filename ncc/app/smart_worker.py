"""Separate hardware process: no listener, no HTTP control channel, no mounts."""
from __future__ import annotations
from dataclasses import asdict
import logging
import signal
from threading import Event
from time import monotonic
from inventory import scan,match_pair
from mount_core import Binding, LinuxBackend, MountError, CLONE_NEWNET
from mount_state import read_state, checked_capacity, state_record, iso_now
from privileges import restrict_caps, require_mount_profile, status_caps
from smart import Runner
from smart_state import write_smart
from block_io import Tracker, read_counters, observation

CAP_SYS_RAWIO=17

class Worker:
    def __init__(self,config,runner,scanner=scan,mount_reader=read_state,publish=write_smart,clock=monotonic,io_reader=read_counters):
        self.cfg=config
        self.runner=runner
        self.scanner=scanner
        self.mount_reader=mount_reader
        self.publish=publish
        self.clock=clock
        self.io_reader=io_reader
        self.io_trackers={}
        self.roles={}
        self.bindings={}
        self.devices={"source":config.source_device,"backup":config.backup_device}
        self.blocked=set()
        self.last_query={}
        self.last_full={}
        self.failed=False

    def record(self,state,message):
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
            self.roles[role]={"binding":asdict(b),"power":"unknown","level":"unknown","values":{},
                              "timer_state":"pending" if self.cfg.standby_timer_enabled else "disabled"}
        self.record("monitoring","SMART-Überwachung gestartet.")

    def command(self,role,operation,minutes=None):
        self.verify()
        reading=self.runner.run(operation,self.bindings[role],self.devices[role],minutes)
        self.verify()
        return reading

    def sample_io(self,role,*,timer_baseline=False):
        try:
            values=self.io_reader(self.bindings[role])
        except (OSError,ValueError):
            values=None
        sample=self.io_trackers[role].sample(values,self.clock(),timer_baseline=timer_baseline)
        self.roles[role]["block_io"]=sample
        if sample["state"]=="observed":
            logging.info("%s: Block-I/O seit %s: %d Lese-, %d Schreib-, %d Flush-Vorgänge; %d min ohne beobachtete Aktivität.",
                         role,"Timer" if sample["scope"]=="timer" else "Messbasis",sample["reads"],sample["writes"],sample["flushes"],sample["quiet_seconds"]//60)
        elif sample["state"]=="unknown":
            logging.info("%s: Passive Block-I/O-Zähler nicht verfügbar.",role)
        return sample

    def tick(self):
        self.verify()
        for role,row in self.roles.items():
            # Always passive, including when further ATA commands are blocked.
            io=self.sample_io(role)
            if role in self.blocked:
                continue
            now=self.clock()
            if role in self.last_query and now-self.last_query[role]<self.cfg.power_interval_minutes*60:
                continue
            full=role not in self.last_full or now-self.last_full[role]>=self.cfg.smart_interval_hours*3600
            operation="full" if full else "power"
            r=self.command(role,operation)
            at=iso_now(); now=self.clock()
            self.last_query[role]=now
            row.update(power=r.power,power_at=at,power_mono=now,detail=r.detail)
            if full:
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
            if r.power=="active_idle" and row["timer_state"]=="pending" and row["level"]=="ok":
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
    logging.basicConfig(level=logging.INFO,format="%(asctime)s [NCC-SMART] %(message)s")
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
        worker.runner.preflight(cfg.standby_minutes,cfg.standby_timer_enabled)
        logging.info("Syntax-Selbsttest ohne Laufwerkszugriff bestanden.")
        # Mount worker starts concurrently. Wait without touching the hardware.
        deadline=monotonic()+120
        while not stop.is_set() and read_state().get("state")=="starting" and monotonic()<deadline:
            stop.wait(1)
        if stop.is_set():
            return 0
        worker.start()
        worker.tick()
        tick=min(cfg.scan_interval_minutes,cfg.power_interval_minutes,30)*60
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
