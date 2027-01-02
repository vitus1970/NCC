"""PID 1: supervise independent web and mount children; never listen on a socket."""
from __future__ import annotations
import logging
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time
from threading import Event

from main import read_config
from mount_state import RUN_DIR, write_state, read_state, state_record
from mount_core import MOUNT_ROOT
from privileges import restrict_caps
from smart_state import write_smart,read_smart
from backup_state import publish_backup

APP = Path("/opt/ncc")

def private_dir(path: Path, mode: int):
    path.mkdir(mode=mode, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != mode:
        raise RuntimeError(f"Unsicheres Laufzeitverzeichnis: {path}")

def main():
    if os.geteuid() != 0:
        raise RuntimeError("Launcher benötigt Root für den getrennten Einbindungsprozess.")
    os.umask(0o022)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [NCC-INIT] %(message)s")
    private_dir(RUN_DIR,0o755)
    private_dir(MOUNT_ROOT,0o700)
    for role in ("source","backup"):
        target=MOUNT_ROOT/role
        private_dir(target,0o700)
    cfg=read_config()
    write_state(state_record("starting" if cfg.mount_enabled else "disabled",
                             "Einbindungsprozess noch nicht gestartet." if cfg.mount_enabled else "Einbindung deaktiviert."))
    write_smart(state_record("starting" if cfg.mount_enabled and cfg.smart_enabled else "disabled",
                             "SMART-Prozess wird gestartet." if cfg.mount_enabled and cfg.smart_enabled else "SMART deaktiviert."))
    publish_backup({"state":"idle" if cfg.backup_enabled and not cfg.error else "disabled"})
    stop=Event()
    def halt(*_): stop.set()
    signal.signal(signal.SIGTERM,halt)
    signal.signal(signal.SIGINT,halt)
    procs=[]
    worker=None
    smart=None
    # Neither process needs Home Assistant API credentials or any inherited
    # application-specific environment values.
    env={"PATH":"/usr/local/bin:/usr/bin:/bin","PYTHONUNBUFFERED":"1","PYTHONDONTWRITEBYTECODE":"1"}
    try:
        if cfg.mount_enabled and not cfg.error:
            worker=subprocess.Popen([sys.executable,str(APP/"mount_worker.py")],env=env)
            procs.append(worker)
            if cfg.smart_enabled:
                smart=subprocess.Popen([sys.executable,str(APP/"smart_worker.py")],env=env)
                procs.append(smart)
        # Only the already-started workers may keep hardware capabilities. PID 1 and
        # subsequently started HTTP process cannot reacquire it via exec.
        # Keep SETUID/SETGID for the web process's irreversible UID drop.
        restrict_caps({1,5,6,7})  # DAC_OVERRIDE, KILL, SETGID, SETUID
        web=subprocess.Popen([sys.executable,str(APP/"main.py"),"--haos"],env=env)
        procs.append(web)
        while not stop.wait(1):
            if web.poll() is not None:
                logging.error("Webprozess beendet (Code %s). NCC wird beendet.",web.returncode)
                return 1
            if worker is not None and worker.poll() is not None:
                if read_state().get("state") not in ("error","stopped"):
                    write_state(state_record("error","Einbindungsprozess unerwartet beendet. Keine Freigabe."))
                logging.warning("Einbindungsprozess beendet (Code %s). Diagnose bleibt verfügbar.",worker.returncode)
                if cfg.backup_enabled:
                    publish_backup({"state":"failed","message":"Einbindungsprozess beendet. Sicherung nicht bestätigt."})
                worker=None
            if smart is not None and smart.poll() is not None:
                if read_smart().get("state") not in ("error","stopped"):
                    write_smart(state_record("error","SMART-Prozess unerwartet beendet."))
                logging.warning("SMART-Prozess beendet (Code %s). Nur-Lese-Mount bleibt unabhängig.",smart.returncode)
                smart=None
        return 0
    finally:
        # Worker receives SIGTERM and normally unmounts both filesystems.
        for p in procs:
            if p.poll() is None:
                p.terminate()
        deadline=time.monotonic()+12
        for p in procs:
            if p.poll() is None:
                try: p.wait(timeout=max(0.1,deadline-time.monotonic()))
                except subprocess.TimeoutExpired:
                    logging.error("Prozess reagiert nicht auf SIGTERM. Container-Namespace endet; kein forcierter Host-Unmount.")
                    p.kill()

if __name__=="__main__":
    raise SystemExit(main())
