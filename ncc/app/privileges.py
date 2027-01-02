"""Small Linux capability helpers. Only used in HAOS processes, never demo."""
from __future__ import annotations
import ctypes
import os
import platform
from pathlib import Path

CAP_SYS_ADMIN = 21
CAP_SETPCAP = 8
CAP_DAC_OVERRIDE = 1
PR_CAPBSET_DROP = 24
PR_SET_NO_NEW_PRIVS = 38

def status_caps():
    fields = dict(line.split(":",1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    return {key:int(fields[key].strip(),16) for key in ("CapEff","CapPrm","CapInh","CapBnd","CapAmb")}

def no_new_privs():
    lib = ctypes.CDLL(None,use_errno=True)
    lib.prctl.argtypes=[ctypes.c_int,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong]
    if lib.prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)!=0:
        raise RuntimeError("no_new_privs konnte nicht aktiviert werden.")

def restrict_caps(keep: set[int], *, lock_privileges=True):
    """Drop all unwanted capabilities from bounding, effective and permitted sets.
    Linux AArch64/AMD64 use the v3 capability ABI. No privilege is added.
    """
    cap = status_caps()
    requested = sum(1 << x for x in keep)
    lib = ctypes.CDLL(None,use_errno=True)
    lib.prctl.argtypes=[ctypes.c_int,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong]
    drop = cap["CapBnd"] & ~requested
    for bit in range(64):
        if drop & (1<<bit):
            if lib.prctl(PR_CAPBSET_DROP,bit,0,0,0)!=0:
                raise RuntimeError(f"Capability {bit} konnte nicht aus Bounding Set entfernt werden.")
    class Header(ctypes.Structure):
        _fields_=[("version",ctypes.c_uint32),("pid",ctypes.c_int)]
    class Data(ctypes.Structure):
        _fields_=[("effective",ctypes.c_uint32),("permitted",ctypes.c_uint32),("inheritable",ctypes.c_uint32)]
    header=Header(0x20080522,0)
    data=(Data*2)()
    for i in range(2):
        data[i].effective=(cap["CapEff"] & requested)>>(32*i) & 0xFFFFFFFF
        data[i].permitted=(cap["CapPrm"] & requested)>>(32*i) & 0xFFFFFFFF
        data[i].inheritable=0
    if hasattr(lib,"capset"):
        result=lib.capset(ctypes.byref(header),ctypes.byref(data))
    else:
        # musl may not export capset; syscall ABI verified for the two declared image architectures.
        nr={"x86_64":126,"aarch64":91}.get(platform.machine())
        if nr is None:
            raise RuntimeError("Linux-Capability-ABI für Architektur unbekannt.")
        result=lib.syscall(ctypes.c_long(nr),ctypes.byref(header),ctypes.byref(data))
    if result!=0:
        raise RuntimeError(f"Capabilities konnten nicht eingeschränkt werden: {os.strerror(ctypes.get_errno())}.")
    after=status_caps()
    if any(after[k] & ~requested for k in ("CapEff","CapPrm","CapBnd","CapInh","CapAmb")):
        raise RuntimeError("Capability-Einschränkung nicht bestätigt.")
    if lock_privileges: no_new_privs()

def require_mount_profile():
    current=Path("/proc/self/attr/current").read_text().strip("\x00\n ")
    # Supervisor prefixes the slug (e.g. local_ncc). Do not mount without enforcement.
    name,sep,mode=current.rpartition(" ")
    if not sep or mode!="(enforce)" or not (name=="ncc" or name.endswith("_ncc")):
        raise RuntimeError("NCC-AppArmor-Profil nicht im Enforcing-Modus; keine Einbindung.")
