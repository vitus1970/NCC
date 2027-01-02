"""Private persistent job metadata and read-only web telemetry; independent of the bounded web request pipe."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile
from mount_state import RUN_DIR, read_state, write_state

BACKUP_PATH = RUN_DIR / "backup-state.json"
DATA = Path("/data/ncc-backup")
LOCK_PATH = RUN_DIR / "backup-ata.lock"

def read_backup():
    return read_state(BACKUP_PATH)

def publish_backup(data):
    write_state(data, BACKUP_PATH)

@contextmanager
def hardware_lock(path=LOCK_PATH):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


class JobStore:
    """Root-only durable state. Claim before any disk operation, even after restart."""
    def __init__(self, root=DATA):
        self.root = root
        root.mkdir(mode=0o700, exist_ok=True)
        st = root.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700:
            raise RuntimeError("Unsicheres Sicherungs-Metadatenverzeichnis.")
        self.path = root / "state.json"

    def read(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        except FileNotFoundError:
            return {}
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o600:
                raise RuntimeError("Unsichere Sicherungs-Metadaten.")
            raw = f.read(65537)
        if len(raw) > 65536:
            raise RuntimeError("Sicherungs-Metadaten zu groß.")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise RuntimeError("Sicherungs-Metadaten ungültig.")
        return data

    def sync_dir(self):
        fd = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def save(self, data):
        fd, tmp = tempfile.mkstemp(prefix=".state-", dir=self.root)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, ensure_ascii=False, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            self.sync_dir()
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def consumed(self, ident):
        if type(ident) is not int or not 1 <= ident <= 9999:
            raise ValueError("Ungültige Sicherungsnummer.")
        return os.path.lexists(self.root / f"manual-{ident:04d}.lock")

    def claim(self, ident):
        if self.consumed(ident):
            return False
        try:
            fd = os.open(self.root / f"manual-{ident:04d}.lock",
                         os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            return False
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        self.sync_dir()
        return True
