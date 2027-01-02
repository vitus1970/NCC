"""Opt-in SMB test service. No network access for the mount/backup worker itself."""
from dataclasses import asdict
import ctypes
import os
from pathlib import Path
import signal
import stat
import subprocess
import time
import logging

from backup_policy import check_health, require_capacity
from backup_state import hardware_lock
from mount_core import CLONE_NEWNET, MountError
from mount_state import RUN_DIR, read_state, write_state, fresh, iso_now
from privileges import restrict_caps
from smart_state import read_smart

SMB_STATE=RUN_DIR/"smb-state.json"
ROOT=Path("/run/ncc-smb")
USER="nccshare"
UID=10002
PORT=1445
SHARE="NCC"
SHARE_DIR="NCC_Data"
CAPS={0,1,3,5,6,7}  # chown, DAC, fowner, kill, setgid, setuid; no mount/raw/NET_ADMIN
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C"}

def read_smb():
    return read_state(SMB_STATE)

def publish_smb(state, message, pair, *, writable=False, development=False):
    write_state({"state":state,"message":message,"pair":pair,"writable":writable,
                 "development":development,"heartbeat_mono":time.monotonic(),
                 "checked_at":iso_now()},SMB_STATE)

def write_gate(cfg, bindings, record, measured, data, now, job_health=None):
    """No disk commands. Fail closed on missing/currently blocked or stale health."""
    if not cfg.smb_enabled or not cfg.smb_write_enabled:
        return "Schreibtest nicht aktiviert."
    if data.get("last_real_state")!="success" or not data.get("last_success"):
        return "Erfolgreiche reguläre Nutzdatensicherung erforderlich (kein Testdatei-Lauf)."
    if data.get("smb_recovery_required"):
        return "Nach Störung ist eine neue erfolgreiche Nutzdatensicherung erforderlich."
    if record.get("state")!="monitoring" or not fresh(record.get("heartbeat_mono"),now,cfg.passive_io_interval_minutes*60+180):
        return "SMART-Überwachung nicht aktuell."
    rows=record.get("roles")
    if not isinstance(rows,dict):
        return "SMART-Diagnose unvollständig."
    for role in ("source","backup"):
        row=rows.get(role)
        if (not isinstance(row,dict) or row.get("binding")!=asdict(bindings[role])
                or row.get("blocked") is True):
            return "SMART nicht bestätigt: "+role
        # A regular backup also takes a complete hardware measurement. Prefer
        # a newer in-process result, but never override a blocked monitor.
        candidate=(job_health or {}).get(role,{})
        if (isinstance(candidate,dict) and candidate.get("binding")==asdict(bindings[role])
                and fresh(candidate.get("smart_mono"),now,cfg.smart_interval_hours*7200)
                and (not fresh(row.get("smart_mono"),now,cfg.smart_interval_hours*7200)
                     or candidate["smart_mono"]>row["smart_mono"])):
            row=candidate
        if not fresh(row.get("smart_mono"),now,cfg.smart_interval_hours*7200):
            return "SMART nicht bestätigt: "+role
        try:
            values=row.get("values") if isinstance(row.get("values"),dict) else {}
            check_health(role,row.get("level"),values,
                         role=="source" and cfg.development_override() and
                         values.get("pending")==1 and
                         values.get("reallocated")==0 and
                         values.get("uncorrectable")==0)
        except RuntimeError as err:
            return str(err)
    row=measured.get("backup",{})
    if not fresh(row.get("measured_mono"),now,cfg.capacity_interval_hours*3600+cfg.scan_interval_minutes*60+120):
        return "Backup-Speicherplatzmessung nicht aktuell."
    try:
        require_capacity(row.get("free_bytes"))
    except RuntimeError as err:
        return str(err)
    return ""

def prepare_share(source, create=False):
    """Never adopt, recursively chmod, follow a symlink, or expose the HDD root."""
    root=source.target
    path=root/SHARE_DIR
    if not path.exists() and not path.is_symlink():
        if not create: return None
        path.mkdir(mode=0o700)
        os.chown(path,UID,UID,follow_symlinks=False)
    st=path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_dev!=root.stat().st_dev
            or st.st_uid!=UID or st.st_gid!=UID or stat.S_IMODE(st.st_mode)!=0o700):
        raise MountError("NCC_Data ist kein bestätigtes privates SMB-Datenverzeichnis.")
    return path

def samba_config(root, share, writable, port=PORT, interfaces=""):
    # All paths and account are fixed by NCC, no user interpolation into smb.conf.
    return f"""[global]
    server role = standalone server
    security = user
    workgroup = WORKGROUP
    netbios name = NCC
    map to guest = Never
    restrict anonymous = 2
    server min protocol = SMB3_00
    server signing = mandatory
    smb encrypt = required
    smb ports = {port}
    disable netbios = yes
    dns proxy = no
    hostname lookups = no
    load printers = no
    printing = bsd
    printcap name = /dev/null
    disable spoolss = yes
    usershare max shares = 0
    host msdfs = no
    private dir = {root}/private
    state directory = {root}/state
    cache directory = {root}/cache
    lock directory = {root}/lock
    pid directory = {root}/pid
    ncalrpc dir = {root}/rpc
    passdb backend = tdbsam:{root}/private/passdb.tdb
    log file = {root}/log/smbd.log
    max log size = 128
    logging = file
    log level = 0
    {("interfaces = "+interfaces+chr(10)+"    bind interfaces only = yes") if interfaces else ""}
[{SHARE}]
    path = {share}
    valid users = {USER}
    force user = {USER}
    force group = {USER}
    guest ok = no
    read only = {"no" if writable else "yes"}
    follow symlinks = no
    wide links = no
    smb2 leases = no
    oplocks = no
    strict sync = yes
    sync always = yes
    create mask = 0600
    force create mode = 0600
    directory mask = 0700
    force directory mode = 0700
"""

class Samba:
    def __init__(self, netfd, root=ROOT, *, test=False):
        self.netfd,self.root,self.test=netfd,root,test
        self.proc=None
        self.pgid=None

    def setup(self, share, password, writable):
        self.root.mkdir(mode=0o700,exist_ok=True)
        for directory in (self.root, *(self.root/n for n in ("private","state","cache","lock","pid","rpc","log"))):
            directory.mkdir(mode=0o700,exist_ok=True)
            st=directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=0o700:
                raise MountError("Unsicheres SMB-Laufzeitverzeichnis.")
        conf=self.root/"smb.conf"
        fd=os.open(conf,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"w") as f:
            config=samba_config(self.root, share,writable, interfaces="127.0.0.1" if self.test else "lo eth0")
            if self.test: config=config.replace("log level = 0","log level = 3")
            f.write(config)
        try:
            subprocess.run(["/usr/bin/testparm","-s",str(conf)],env=ENV,stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,check=True,timeout=10)
            subprocess.run(["/usr/bin/smbpasswd","-s","-a","-c",str(conf),USER],
                           input=(password+"\n"+password+"\n").encode(),env=ENV,stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,check=True,timeout=10)
        except (subprocess.SubprocessError,OSError) as exc:
            raise MountError("SMB-Konfiguration oder Kennwort konnte nicht eingerichtet werden.") from exc
        return conf

    def enter_network(self):
        # Runs in the child only. Enter original *container* network namespace,
        # retain private mounts, then irrevocably drop SYS_ADMIN and SYS_RAWIO.
        lib=ctypes.CDLL(None,use_errno=True)
        if self.netfd is not None:
            if lib.setns(self.netfd,CLONE_NEWNET)!=0:
                raise OSError("Container-Netzwerk-Namespace nicht verfügbar")
            os.close(self.netfd)
        restrict_caps(CAPS,lock_privileges=False)

    def listens(self):
        # Passive process inspection: verify the listening socket belongs to the
        # exact daemon, not merely that the PID exists or another port is open.
        if not self.running(): return False
        proc=Path(f"/proc/{self.proc.pid}")
        sockets=set()
        for f in (proc/"fd").iterdir():
            try:
                link=os.readlink(f)
                if link.startswith("socket:[") and link.endswith("]"): sockets.add(link[8:-1])
            except FileNotFoundError:
                continue
        for name in ("tcp","tcp6"):
            try: rows=(proc/"net"/name).read_text().splitlines()[1:]
            except FileNotFoundError: continue
            for line in rows:
                a=line.split()
                if len(a)>9 and a[1].endswith(f":{PORT:04X}") and a[3]=="0A" and a[9] in sockets:
                    return True
        return False

    def start(self, share, password, writable):
        if self.proc is not None:
            raise MountError("SMB-Prozess bereits aktiv.")
        conf=self.setup(share,password,writable)
        try:
            args=(["/usr/sbin/smbd","--foreground","--no-process-group","--configfile="+str(conf)]
                  if self.test else ["/usr/local/bin/ncc-smb-entry"])
            self.proc=subprocess.Popen(args,
                        env=ENV,start_new_session=True,pass_fds=(self.netfd,) if self.netfd is not None else (),
                        preexec_fn=None if self.test else self.enter_network,
                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.pgid=self.proc.pid
            deadline=time.monotonic()+8
            while self.running() and time.monotonic()<deadline and not self.listens():
                time.sleep(0.1)
            if not self.listens():
                raise MountError("SMB-Listener konnte nicht bestätigt werden.")
            if not self.test:
                current=Path(f"/proc/{self.proc.pid}/attr/current").read_text().strip("\x00\n ")
                if not current.endswith("//smb (enforce)"):
                    raise MountError("Separates SMB-AppArmor-Profil nicht bestätigt.")
                status=Path(f"/proc/{self.proc.pid}/status").read_text()
                fields=dict(line.split(":",1) for line in status.splitlines() if ":" in line)
                if (fields.get("NoNewPrivs","").strip()!="1" or any(
                        int(fields[k].strip(),16)&~sum(1<<n for n in CAPS)
                        for k in ("CapEff","CapPrm","CapBnd","CapInh","CapAmb"))):
                    raise MountError("SMB-Capabilities nicht bestätigt.")
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as err:
            self.stop()
            raise MountError("SMB-Start nicht bestätigt: Profil, Netzwerk oder Dienst prüfen.") from err

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.pgid is None: return
        pgid=self.pgid
        try:
            os.killpg(pgid,signal.SIGTERM)
        except ProcessLookupError:
            pass
        if self.proc:
            try: self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired: pass
        # Always close all forked SMB workers, not just the listening parent.
        try:
            os.killpg(pgid,signal.SIGKILL)
        except ProcessLookupError:
            pass
        if self.proc:
            self.proc.wait(timeout=3)
        deadline=time.monotonic()+3
        while True:
            live=False
            for entry in Path("/proc").iterdir():
                if not entry.name.isdecimal(): continue
                try:
                    fields=(entry/"stat").read_text().rsplit(")",1)[1].split()
                    if int(fields[2])==pgid and fields[0]!="Z": live=True
                except (FileNotFoundError,ProcessLookupError,PermissionError,ValueError,IndexError):
                    continue
            if not live: break
            if time.monotonic()>=deadline:
                raise MountError("SMB-Sitzungen nicht vollständig beendet.")
            time.sleep(0.05)
        self.proc=self.pgid=None

class SmbService:
    def __init__(self, worker, controller, netfd, *, samba=None, smart=read_smart, publisher=publish_smb, clock=time.monotonic):
        self.worker,self.controller,self.cfg=worker,controller,worker.config
        self.samba=samba if samba is not None else Samba(netfd)
        self.smart,self.publisher,self.clock=smart,publisher,clock
        self.mode="off"
        self.last_reason=None
        self.start_failed=False
        self.missing_share=False
        self.pair=[self.cfg.source_uuid,self.cfg.backup_uuid]

    def publish(self,mode,reason):
        if (mode,reason)!=(self.mode,self.last_reason):
            logging.info("SMB %s – %s",mode,reason)
        self.mode,self.last_reason=mode,reason
        self.publisher(mode,reason,self.pair,writable=mode=="rw",development=self.cfg.development_override())

    def close(self):
        try:
            self.publish("off","SMB beendet; keine Benutzerzugriffe.")
        finally:
            self.samba.stop()

    def latch(self):
        self.controller.data["smb_recovery_required"]=True
        self.controller.store.save(self.controller.data)

    def before_job(self,kind):
        self.close()
        if self.worker.mounted["source"].writable:
            self.worker.switch_source(False)

    def tick(self):
        # Verify *before* checking the gate or acquiring the ATA lock; no media I/O.
        try:
            bindings=self.worker.verify_pair()
        except (OSError,RuntimeError,ValueError):
            self.close()
            self.latch()
            raise
        if self.mode in ("ro","rw") and not self.samba.running():
            self.close()
            self.latch()
            raise MountError("SMB-Prozess unerwartet beendet.")
        reason=write_gate(self.cfg,bindings,self.smart(),self.worker.measured,self.controller.data,self.clock(),
                          self.controller.fresh_health if isinstance(self.controller.fresh_health,dict) else {})
        if self.mode=="rw" and reason:
            # Close active sessions immediately; require a new real verified backup
            # even if a transient SMART failure disappears afterwards.
            self.close()
            self.latch()
            # Remount RO without waiting for a competing SMART lock? Mount/ATA
            # transitions must be serialized; if locked, service is already off.
        if self.start_failed:
            self.publish("off",self.last_reason or "SMB-Start fehlgeschlagen.")
            return
        if reason and self.missing_share:
            self.publish("off",reason)
            return
        want="ro" if reason else "rw"
        if self.mode==want and self.samba.running():
            self.publish(want,reason or "SMB-Schreibtest aktiv; Sicherung zeitversetzt.")
            return
        with hardware_lock() as locked:
            if not locked:
                return
            self.close()
            try:
                self.worker.switch_source(want=="rw")
                share=prepare_share(self.worker.mounted["source"],create=want=="rw")
                self.worker.verify_pair()
                if share is None:
                    self.missing_share=True
                    self.publish("off",reason or "SMB-Datenordner fehlt.")
                    return
                self.missing_share=False
                self.samba.start(share,self.cfg.smb_password,want=="rw")
                self.worker.verify_pair()
                self.publish(want,reason or "SMB-Schreibtest aktiv; Sicherung zeitversetzt.")
            except (OSError,RuntimeError,ValueError) as err:
                self.close()
                if self.worker.mounted.get("source") and self.worker.mounted["source"].writable:
                    self.worker.switch_source(False)
                self.start_failed=True
                self.publish("off","SMB-Start fehlgeschlagen; Schreibzugriff gesperrt. "+str(err)[:160])
