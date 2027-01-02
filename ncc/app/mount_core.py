"""Private mount primitives; source RW only for the explicitly enabled SMB service."""
from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import re
import stat
import struct
from dataclasses import dataclass, asdict
from pathlib import Path
from uuid import UUID

from inventory import NAME_RE, Partition, normalize_uuid

MOUNT_ROOT = Path("/run/ncc-mounts")
RO, NOSUID, NODEV, NOEXEC = 1, 2, 4, 8
MS_REC, MS_PRIVATE = 0x4000, 0x40000
CLONE_NEWNS, CLONE_NEWNET = 0x00020000, 0x40000000
BLKGETDISKSEQ = 0x80081280  # Linux _IOR(0x12,128,__u64), ARM64 and AMD64
OPEN_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW
REQUIRED_FLAGS = frozenset(("ro", "nosuid", "nodev", "noexec"))

class MountError(RuntimeError):
    """Safe diagnostic text; callers never fall back to a less restricted mode."""


@dataclass(frozen=True)
class Binding:
    uuid: str
    major_minor: str
    physical_key: str
    diskseq: int
    name: str

    @classmethod
    def from_partition(cls, part: Partition):
        if (not part.is_usb or part.filesystem != "ext4" or part.layout_conflict
                or not part.udev_available or not normalize_uuid(part.uuid)
                or not NAME_RE.fullmatch(part.name) or type(part.diskseq) is not int
                or part.diskseq <= 0):
            raise MountError("USB-/EXT4-Identität oder Kernel-DISKSEQ nicht eindeutig.")
        return cls(part.uuid, part.major_minor, part.physical_key, part.diskseq, part.name)


def validate_superblock(data: bytes, expected_uuid: str) -> None:
    """Check primary EXT4 metadata; this is deliberately not a full filesystem check.

    Reject unclean, recovery-needed, externally journaled and orphaned filesystem
    states rather than skipping a required repair or accessing another device.
    """
    if len(data) != 1024:
        raise MountError("EXT4-Superblock nicht vollständig lesbar.")
    u16 = lambda off: struct.unpack_from("<H", data, off)[0]
    u32 = lambda off: struct.unpack_from("<I", data, off)[0]
    if u16(0x38) != 0xEF53:
        raise MountError("EXT4-Magic fehlt.")
    if str(UUID(bytes=bytes(data[0x68:0x78]))) != normalize_uuid(expected_uuid):
        raise MountError("UUID im EXT4-Superblock stimmt nicht mit der Konfiguration überein.")
    state = u16(0x3A)
    compat, incompat = u32(0x5C), u32(0x60)
    if state != 1 or incompat & 0x4 or u32(0xE8):
        raise MountError("Dateisystem nicht sauber beendet / Journal-Wiederherstellung erforderlich. Keine Reparatur durch NCC.")
    # HAS_JOURNAL without an internal journal inode, external journal dev or JOURNAL_DEV.
    if incompat & 0x8 or u32(0xE4) or (compat & 0x4 and not u32(0xE0)):
        raise MountError("Externes oder nicht eindeutig internes EXT4-Journal nicht unterstützt.")


@dataclass(frozen=True)
class MountInfo:
    mount_id: int
    major_minor: str
    root: str
    target: str
    options: frozenset[str]
    filesystem: str
    super_options: frozenset[str]
    shared: bool


def unescape_mountinfo(s: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def parse_mountinfo(text: str) -> list[MountInfo]:
    entries = []
    for line in text.splitlines():
        try:
            left, right = line.split(" - ", 1)
            a, b = left.split(), right.split()
            if len(a) < 6 or len(b) != 3:
                raise ValueError("fields")
            entries.append(MountInfo(int(a[0]), a[2], unescape_mountinfo(a[3]),
                            unescape_mountinfo(a[4]), frozenset(a[5].split(",")),
                            b[0], frozenset(b[2].split(",")),
                            any(f.startswith("shared:") for f in a[6:])))
        except (ValueError, IndexError) as err:
            raise MountError("Kernel-Mounttabelle nicht eindeutig lesbar.") from err
    if not entries:
        raise MountError("Kernel-Mounttabelle leer.")
    return entries


def verify_mount(entries: list[MountInfo], target: Path, binding: Binding,
                 expected_id: int | None = None, *, writable=False, allow_source_write=False) -> MountInfo:
    found = [m for m in entries if m.target == str(target)]
    if len(found) != 1:
        raise MountError("Mount fehlt oder Mountpunkt ist mehrfach belegt.")
    m = found[0]
    wanted, forbidden = ("rw", "ro") if writable else ("ro", "rw")
    if writable and target != MOUNT_ROOT / "backup" and not (allow_source_write and target == MOUNT_ROOT / "source"):
        raise MountError("Schreib-Mount nur am privaten Backup-Ziel erlaubt.")
    if (m.major_minor != binding.major_minor or m.filesystem != "ext4"
            or m.root != "/" or not (REQUIRED_FLAGS - {"ro"} | {wanted}) <= m.options
            or wanted not in m.super_options or forbidden in m.options or forbidden in m.super_options
            or m.shared or (expected_id is not None and m.mount_id != expected_id)):
        raise MountError("Mount-Identität, Dateisystem oder Nur-Lese-Mountoptionen stimmen nicht.")
    return m


def capacity_values(fs, *, writable=False) -> dict:
    unit = fs.f_frsize or fs.f_bsize
    if (type(unit) is not int or unit <= 0 or fs.f_blocks <= 0
            or not 0 <= fs.f_bavail <= fs.f_bfree <= fs.f_blocks
            or bool(fs.f_flag & os.ST_RDONLY) == writable):
        raise MountError("Dateisystem-Kapazität oder Read-only-Flag nicht plausibel.")
    return {"total_bytes": fs.f_blocks * unit, "free_bytes": fs.f_bavail * unit,
            "used_bytes": (fs.f_blocks - fs.f_bfree) * unit,
            "reserved_bytes": (fs.f_bfree - fs.f_bavail) * unit}


@dataclass(frozen=True)
class Mounted:
    role: str
    binding: Binding
    target: Path
    mount_id: int
    writable: bool = False


class LinuxBackend:
    """Root helper only. Fixed mounts in separate namespaces; RW only for authorized roles."""
    def __init__(self, *, allow_source_write=False):
        self.allow_source_write=allow_source_write
        self.lib = ctypes.CDLL(None, use_errno=True)
        self.lib.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                                  ctypes.c_ulong, ctypes.c_char_p]
        self.lib.mount.restype = ctypes.c_int
        self.lib.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self.lib.umount2.restype = ctypes.c_int
        self.lib.unshare.argtypes = [ctypes.c_int]
        self.lib.unshare.restype = ctypes.c_int
        self.isolated = False
        self.owned: list[Mounted] = []
        self.pending_targets: list[Path] = []

    @staticmethod
    def _checked(result: int, operation: str):
        if result != 0:
            e = ctypes.get_errno()
            raise MountError(f"{operation}: {os.strerror(e)} (errno={e}).")

    @staticmethod
    def entries() -> list[MountInfo]:
        return parse_mountinfo(Path("/proc/self/mountinfo").read_text())

    def prepare(self):
        if os.geteuid() != 0:
            raise MountError("Einbindungsprozess hat keine Root-Rechte.")
        self._checked(self.lib.unshare(CLONE_NEWNS | CLONE_NEWNET), "Private Mount-/Netzwerk-Namespace erstellen")
        # Never propagate a diagnostic mount to the host or the HTTP process.
        self._checked(self.lib.mount(None, b"/", None, MS_REC | MS_PRIVATE, None),
                      "Mount-Namespace privat setzen")
        if any(m.shared for m in self.entries()):
            raise MountError("Mount-Namespace enthält weiterhin geteilte Mounts.")
        self.isolated = True

    @staticmethod
    def selected_path(binding: Binding, selection: str) -> Path:
        expected = Path("/dev") / binding.name
        if not selection.startswith("/dev/"):
            raise MountError("Kein Blockgerät für die Rolle ausgewählt.")
        try:
            resolved = Path(selection).resolve(strict=True)
        except (OSError, RuntimeError) as err:
            raise MountError("Ausgewählter Gerätepfad nicht im Container sichtbar.") from err
        if resolved != expected:
            raise MountError("Ausgewähltes Blockgerät stimmt nicht mit der UUID-Zuordnung überein.")
        return expected

    @staticmethod
    def _fd_identity(fd: int, binding: Binding):
        st = os.fstat(fd)
        if not stat.S_ISBLK(st.st_mode) or f"{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}" != binding.major_minor:
            raise MountError("Geräte-ID am geöffneten Blockgerät stimmt nicht.")
        data = bytearray(8)
        fcntl.ioctl(fd, BLKGETDISKSEQ, data, True)
        if struct.unpack("=Q", data)[0] != binding.diskseq:
            raise MountError("Blockgerät wurde seit der Inventarisierung neu verbunden.")

    def _probe(self, path: Path, binding: Binding):
        # Linux O_EXCL without O_CREAT on block devices fails if already in use
        # (e.g. another filesystem mount); no write access is requested.
        try:
            fd = os.open(path, OPEN_FLAGS | os.O_EXCL)
        except OSError as err:
            if err.errno == errno.EBUSY:
                raise MountError("Blockgerät bereits in Benutzung; keine weitere Einbindung.") from err
            raise
        try:
            self._fd_identity(fd, binding)
            validate_superblock(os.pread(fd, 1024, 1024), binding.uuid)
        finally:
            os.close(fd)

    def mount(self, role: str, binding: Binding, selection: str, *, writable=False) -> Mounted:
        if not self.isolated or role not in ("source", "backup"):
            raise MountError("Einbindungsumgebung nicht freigegeben.")
        if writable and role != "backup" and not (role=="source" and self.allow_source_write):
            raise MountError("Produktiv-HDD nicht für SMB-Schreibtest freigegeben.")
        path = self.selected_path(binding, selection)
        target = MOUNT_ROOT / role
        st = target.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o700:
            raise MountError("Mountpunkt nicht als privates Root-Verzeichnis bestätigt.")
        if any(m.target == str(target) or m.major_minor == binding.major_minor for m in self.entries()):
            raise MountError("Mountpunkt oder Blockgerät bereits belegt.")
        self._probe(path, binding)
        # Reopen as read-only, pin inode for mount(2), recheck UUID and attachment.
        # There remains a small kernel-level hotplug race: after mount verify again.
        fd = os.open(path, OPEN_FLAGS)
        try:
            self._fd_identity(fd, binding)
            validate_superblock(os.pread(fd, 1024, 1024), binding.uuid)
            self._checked(self.lib.mount(f"/proc/self/fd/{fd}".encode(), os.fsencode(target),
                        b"ext4", (0 if writable else RO) | NOSUID | NODEV | NOEXEC,
                        b"errors=remount-ro" if writable else b"noload"),
                        f"Mount {role} ({'rw' if writable else 'ro'})")
            # Record ownership immediately, including if post-verification fails.
            self.pending_targets.append(target)
            self._fd_identity(fd, binding)
            info = verify_mount(self.entries(), target, binding, writable=writable, allow_source_write=self.allow_source_write)
            mounted = Mounted(role, binding, target, info.mount_id, writable)
            self.owned.append(mounted)
            self.pending_targets.remove(target)
            return mounted
        finally:
            os.close(fd)

    def verify(self, mounted: Mounted, binding: Binding):
        if mounted.binding != binding:
            raise MountError("Laufwerksidentität hat sich geändert.")
        return verify_mount(self.entries(), mounted.target, binding, mounted.mount_id, writable=mounted.writable, allow_source_write=self.allow_source_write)

    def measure(self, mounted: Mounted) -> dict:
        self.verify(mounted, mounted.binding)
        # Open the verified mount itself, not just the pathname for statvfs;
        # fstatvfs operates on this descriptor, never on a fallback directory.
        fd = os.open(mounted.target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            st = os.fstat(fd)
            if f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}" != mounted.binding.major_minor:
                raise MountError("Mountpunkt zeigt auf ein anderes Dateisystem.")
            values = capacity_values(os.fstatvfs(fd), writable=mounted.writable)
            self.verify(mounted, mounted.binding)
            return values
        finally:
            os.close(fd)

    def unmount(self, mounted: Mounted):
        if mounted not in self.owned:
            raise MountError("Kein eigener Mount.")
        self.verify(mounted, mounted.binding)
        self._checked(self.lib.umount2(os.fsencode(mounted.target), 0), "Aushängen " + mounted.role)
        self.owned.remove(mounted)
        if any(m.target == str(mounted.target) for m in self.entries()):
            raise MountError("Mountziel nach Aushängen weiterhin belegt.")

    def close(self) -> list[str]:
        # Only unmount our own private targets; never a host or foreign mount.
        errors = []
        for m in reversed(self.owned):
            try:
                matching = [x for x in self.entries() if x.target == str(m.target)]
                if not matching:
                    continue
                if len(matching) != 1 or matching[0].mount_id != m.mount_id:
                    raise MountError("Mount-ID beim Aushängen verändert; kein fremder Unmount.")
                self._checked(self.lib.umount2(os.fsencode(m.target), 0), f"Aushängen {m.role}")
            except (OSError, MountError) as err:
                errors.append(str(err))
        for target in reversed(self.pending_targets):
            try:
                # The only process in this isolated namespace created this mount.
                if any(m.target == str(target) for m in self.entries()):
                    self._checked(self.lib.umount2(os.fsencode(target), 0), "Aushängen nach Mount-Prüffehler")
            except (OSError, MountError) as err:
                errors.append(str(err))
        self.owned.clear()
        self.pending_targets.clear()
        return errors
