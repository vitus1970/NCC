"""Read-only restore rehearsal for the two fixed synthetic snapshot generations.

Neither HDD is ever written or remounted. Restore into a new private runtime
directory and compare against expected contents, not merely the archived copy.
"""
from pathlib import Path
import hashlib
import os
import stat
import tempfile
from uuid import UUID
from backup import BackupError, SNAPSHOT, digest, run_rsync
from fixture import SIZE

def spec(content):
    return len(content),hashlib.sha256(content).digest()

STABLE = spec(bytes(range(256))*(SIZE//256))
EXPECTED = (
    {"unveraendert.bin":STABLE, "geaendert.txt":spec(b"alte version\n"),
     "spaeter-geloescht.txt":spec(b"bleibt im ersten stand\n")},
    {"unveraendert.bin":STABLE, "geaendert.txt":spec(b"neue version\n"),
     "neu.txt":spec(b"neue datei\n")},
)

def confirmed_names(record):
    if not isinstance(record,dict) or not all(record.get(k) is True for k in
            ("unchanged_linked","deleted_retained","changed_retained")):
        raise BackupError("Zuerst einen erfolgreichen Testdatei-Lauf ausführen.")
    names=(record.get("first_snapshot"),record.get("snapshot"))
    if names[0]==names[1] or not all(isinstance(n,str) and SNAPSHOT.fullmatch(n) for n in names):
        raise BackupError("Testgenerationen nicht eindeutig bestätigt.")
    return names

def check_directory(path, device):
    st=path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_dev!=device or st.st_uid!=os.geteuid()
            or stat.S_IMODE(st.st_mode)!=0o700):
        raise BackupError("Unsicheres Testarchiv oder fremdes Dateisystem.")
    return path

def check_files(path, expected, device, guard):
    """Bounded flat layout, exact names/sizes and independently known hashes."""
    check_directory(path,device)
    seen=set()
    size=0
    with os.scandir(path) as entries:
        for entry in entries:
            guard()
            name=entry.name
            if name not in expected or name in seen:
                raise BackupError("Unerwartete Datei im Testbestand.")
            st=entry.stat(follow_symlinks=False)
            length,expected_hash=expected[name]
            if (not stat.S_ISREG(st.st_mode) or st.st_dev!=device
                    or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o600
                    or st.st_size!=length):
                raise BackupError("Testdatei: Typ, Größe oder Berechtigung unerwartet.")
            if digest(Path(entry.path),st,guard)!=expected_hash:
                raise BackupError("Testdatei: SHA-256 stimmt nicht mit Sollinhalt überein.")
            seen.add(name)
            size+=st.st_size
    if seen!=set(expected):
        raise BackupError("Testdateibestand unvollständig.")
    return len(seen),size

def restore_fixture(backup, source_uuid, record, guard, publish, *,
                    copier=run_rsync, tmp_root="/run/ncc"):
    names=confirmed_names(record)
    backup=Path(backup)
    guard()
    device=backup.stat().st_dev
    archive=check_directory(backup/"NCC_Backup",device)
    archive=check_directory(archive/("fixture-"+str(UUID(source_uuid))),device)
    files=size=0
    with tempfile.TemporaryDirectory(prefix="restore-",dir=tmp_root) as tmp:
        target=Path(tmp)
        local_dev=target.stat().st_dev
        for number,(name,expected) in enumerate(zip(names,EXPECTED),1):
            guard()
            original=check_directory(archive/name,device)
            count,total=check_files(original,expected,device,guard)
            stage=target/str(number)
            stage.mkdir(mode=0o700)
            publish("restoring",{"fixture_generation":number,"files":count,"bytes":total})
            copier(original,stage,None,guard,
                   lambda percent,transferred:publish("restoring",{"fixture_generation":number,
                         "files":count,"bytes":total,"percent":percent,"transferred_bytes":transferred}))
            publish("restore_verifying",{"fixture_generation":number,"files":count,"bytes":total})
            checked,checked_size=check_files(stage,expected,local_dev,guard)
            # No hardlink to the backup archive, even on a test filesystem.
            for name in expected:
                if os.path.samestat((original/name).stat(),(stage/name).stat()):
                    raise BackupError("Wiederherstellung ist keine unabhängige Kopie.")
            files+=checked
            size+=checked_size
            guard()
    return {"files":files,"bytes":size,"verified_files":files,"generations":2,
            "original_contents_verified":True,"independent_copies":True,
            "first_snapshot":names[0],"snapshot":names[1]}
