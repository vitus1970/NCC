"""One-shot diagnostic request. Only an exclusive, durable claim permits a command.

The claim is on the HA add-on's private /data metadata, never on a USB disk.
A consumed ID is deliberately not reused, including after a worker crash.
"""
from pathlib import Path
import os
import stat

DATA_ROOT = Path("/data")
QUIET_SECONDS = 30 * 60
HOLD_SECONDS = 120 * 60
SMART_MAX_AGE = 2 * 3600


def valid_id(value):
    return type(value) is int and 0 <= value <= 9999


class Claims:
    def __init__(self, root=DATA_ROOT):
        self.root = root

    def _path(self, request_id):
        if not valid_id(request_id) or request_id == 0:
            raise ValueError("Ungültige Standby-Testnummer.")
        return self.root / f"ncc-standby-test-{request_id:04d}.lock"

    def consumed(self, request_id):
        try:
            self._path(request_id).lstat()
        except FileNotFoundError:
            return False
        return True  # including malformed entries/symlinks: fail closed

    def claim(self, request_id):
        path = self._path(request_id)
        # Open the directory before creation; fsync the new entry before ATA.
        directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            st=os.fstat(directory)
            if st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)&0o022:
                raise PermissionError("Unsicheres Add-on-Datenverzeichnis.")
            try:
                fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                             os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=directory)
            except FileExistsError:
                return False
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            os.fsync(directory)
            return True
        finally:
            os.close(directory)
