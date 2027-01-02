"""Actual production entry, profile and namespace transition, without real disks."""
import os
import signal
import time
from pathlib import Path
from threading import Event

from mount_core import LinuxBackend
from privileges import require_mount_profile,restrict_caps
from smb_service import Samba,UID

require_mount_profile()
Path("/run/ncc-mounts").mkdir(mode=0o711)
Path("/run/ncc-mounts/source").mkdir(mode=0o755)
Path("/run/ncc-mounts/source/NCC_Data").mkdir(mode=0o700)
os.chown("/run/ncc-mounts/source/NCC_Data",UID,UID)
fd=os.open("/proc/self/ns/net",os.O_RDONLY|os.O_CLOEXEC)
restrict_caps({0,1,3,5,6,7,8,17,21},lock_privileges=False)
LinuxBackend().prepare()
samba=Samba(fd)
stop=Event()
signal.signal(signal.SIGTERM,lambda *_:stop.set())
try:
    samba.start(Path("/run/ncc-mounts/source/NCC_Data"),"Ncc-CI-Only-Password",True)
    print("PROFILE_SMB_READY",flush=True)
    stop.wait(90)
finally:
    samba.stop()
    os.close(fd)
