"""Opt-in local snapshots. No source writes, deletes, restore or file server."""
from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
from time import monotonic
import uuid

from mount_core import MountError
from privileges import restrict_caps, CAP_DAC_OVERRIDE

RSYNC = "/usr/bin/rsync"
SNAPSHOT = re.compile(r"snapshot-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32}\Z")
RESERVE = 64 * 1024**2
CHUNK = 1024 * 1024
MAX_RUN = 48 * 3600

class BackupError(RuntimeError):
    pass


def private_dir(path, device):
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_dev != device
            or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700):
        raise BackupError("Sicherungsverzeichnis nicht eindeutig privat/auf Backup-HDD.")
    return path


def tree(root, device, guard, *, exclude_lost=False):
    """Stable lexical depth-first sequence, reject every nonregular entry."""
    def walk(directory, relative):
        guard()
        with os.scandir(directory) as entries:
            names = sorted(entries, key=lambda e: os.fsencode(e.name))
        for entry in names:
            if exclude_lost and not relative and entry.name == "lost+found":
                continue
            guard()
            st = entry.stat(follow_symlinks=False)
            path = relative + (entry.name,)
            if st.st_dev != device:
                raise BackupError("Fremdes Dateisystem im Sicherungsbaum.")
            if stat.S_ISDIR(st.st_mode):
                yield path, "dir", st
                yield from walk(Path(entry.path), path)
            elif stat.S_ISREG(st.st_mode):
                yield path, "file", st
            else:
                raise BackupError("Symbolischer Link oder Spezialdatei; Sicherung abgebrochen.")
    yield from walk(root, ())


def digest(path, expected, guard):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        signature = lambda st: (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        if signature(before) != signature(expected) or not stat.S_ISREG(before.st_mode):
            raise BackupError("Datei während Sicherung verändert.")
        h = hashlib.sha256()
        while True:
            guard()
            block = os.read(fd, CHUNK)
            if not block:
                break
            h.update(block)
        if signature(os.fstat(fd)) != signature(before):
            raise BackupError("Datei während Integritätsprüfung verändert.")
        return h.digest()
    finally:
        os.close(fd)


def compare_trees(source, target, src_dev, dst_dev, guard, progress):
    from itertools import zip_longest
    files = size = 0
    for a, b in zip_longest(tree(source, src_dev, guard, exclude_lost=True),
                            tree(target, dst_dev, guard)):
        if a is None or b is None or a[:2] != b[:2]:
            raise BackupError("Datei-/Verzeichnisstruktur stimmt nicht überein.")
        rel, kind, st = a
        if kind == "file":
            if st.st_size != b[2].st_size or digest(source.joinpath(*rel), st, guard) != digest(target.joinpath(*rel), b[2], guard):
                raise BackupError("SHA-256-Prüfung fehlgeschlagen.")
            files += 1
            size += st.st_size
            progress(files, size)
    return files, size


def rsync_args(source, stage, reference=None):
    cmd = [RSYNC, "-rtp", "--checksum", "--one-file-system", "--no-links", "--no-specials",
           "--no-devices", "--chmod=Du=rwx,Dgo=,Fu=rw,Fgo=", "--exclude=/lost+found",
           "--no-inc-recursive", "--info=progress2", "--outbuf=N", "--fsync"]
    if reference is not None:
        cmd.append("--link-dest=" + str(reference))
    return cmd + ["--", str(source) + "/", str(stage) + "/"]


def run_rsync(source, stage, reference, guard, progress, *, restrict=True):
    # No shell, no remote access, no delete/inplace. Child retains only DAC_OVERRIDE.
    cmd = rsync_args(source, stage, reference)
    try:
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 env={"PATH":"/usr/bin:/bin", "LC_ALL":"C"}, start_new_session=True,
                                 preexec_fn=(lambda: restrict_caps({CAP_DAC_OVERRIDE})) if restrict else None)
    except subprocess.SubprocessError as err:
        raise BackupError("Rsync-Prozess konnte nicht sicher gestartet werden.") from err
    sel = selectors.DefaultSelector()
    sel.register(child.stdout, selectors.EVENT_READ)
    buf = b""
    try:
        while sel.get_map():
            guard()
            for key, _ in sel.select(0.5):
                data = os.read(key.fd, 8192)
                if not data:
                    sel.unregister(key.fileobj)
                    continue
                buf += data
                lines = re.split(rb"[\r\n]", buf)
                buf = lines.pop()[-512:]
                for line in lines:
                    # Only numeric transfer progress; never expose filenames.
                    match = re.match(rb"\s*([0-9,]+)\s+(\d{1,3})%", line)
                    if match:
                        progress(min(100, int(match.group(2))), int(match.group(1).replace(b",", b"")))
        while child.poll() is None:
            guard()
            try:
                child.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
        if child.returncode != 0:
            raise BackupError(f"Rsync fehlgeschlagen (Exit {child.returncode}).")
    finally:
        sel.close()
        if child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired as err:
                    raise BackupError("Rsync reagiert nicht; Mount darf nicht freigegeben werden.") from err
        child.stdout.close()


def sync_disk(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
        lib = ctypes.CDLL(None, use_errno=True)
        if lib.syncfs(fd) != 0:
            raise OSError(ctypes.get_errno(), "syncfs fehlgeschlagen")
    finally:
        os.close(fd)


def make_snapshot(source, destination, source_uuid, previous, guard, publish, *,
                  copier=run_rsync, syncer=sync_disk, before_commit=lambda:None, fixture=False):
    """Publish a new, checked snapshot exclusively. Older snapshots never edited."""
    source, destination = Path(source), Path(destination)
    guard()
    src_dev, dst_dev = source.stat().st_dev, destination.stat().st_dev
    # In production the mount backend additionally verifies both kernel mount IDs.
    root = private_dir(destination / "NCC_Backup", dst_dev)
    archive = private_dir(root / (("fixture-" if fixture else "source-") + str(uuid.UUID(source_uuid))), dst_dev)
    reference = None
    if previous:
        if not SNAPSHOT.fullmatch(previous):
            raise BackupError("Ungültiger vorheriger Sicherungsstand.")
        reference = archive / previous
        st = reference.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_dev != dst_dev
                or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700):
            raise BackupError("Vorheriger Sicherungsstand nicht bestätigt.")
        # Validate layout before passing any paths to rsync link-dest.
        for _ in tree(reference, dst_dev, guard):
            pass
    files = size = 0
    publish("scanning", {})
    for _, kind, st in tree(source, src_dev, guard, exclude_lost=True):
        if kind == "file":
            files += 1
            size += st.st_size
    fs = os.statvfs(archive)
    if fs.f_bavail * (fs.f_frsize or fs.f_bsize) < RESERVE + (size if reference is None else 0):
        raise BackupError("Nicht ausreichend freier Backup-Speicher.")
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex
    stage, final = archive / ("incomplete-" + suffix), archive / ("snapshot-" + suffix)
    stage.mkdir(mode=0o700)
    publish("copying", {"files":files, "bytes":size, "percent":0})
    copier(source, stage, reference, guard,
           lambda percent, transferred: publish("copying", {"files":files, "bytes":size, "percent":percent,"transferred_bytes":transferred}))
    guard()
    publish("verifying", {"files":files, "bytes":size, "verified_files":0})
    checked, verified_size = compare_trees(source, stage, src_dev, dst_dev, guard,
                       lambda n, b: publish("verifying", {"files":files,"bytes":size,"verified_files":n,"verified_bytes":b}))
    if (checked, verified_size) != (files, size):
        raise BackupError("Quellbestand hat sich geändert.")
    # Recheck hardware before publishing the verified generation.
    before_commit()
    # Flush data and directory entries before and after the atomic publication.
    guard()
    publish("committing", {"files":files, "bytes":size, "verified_files":checked})
    syncer(stage)
    guard()
    if os.path.lexists(final):
        raise BackupError("Sicherungsziel existiert bereits.")
    stage.rename(final)
    syncer(archive)
    guard()
    return {"snapshot":final.name, "files":files, "bytes":size, "verified_files":checked}
