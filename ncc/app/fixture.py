"""Real, bounded two-generation copy test using private temporary synthetic files.
Never changes the physical source or its snapshot history.
"""
from pathlib import Path
import os
import tempfile
from uuid import UUID
from backup import BackupError, make_snapshot

SIZE=1024*1024

def fixture_run(destination, source_uuid, guard, publish, before_commit, *,
                snapshot=make_snapshot, tmp_root="/run/ncc"):
    with tempfile.TemporaryDirectory(prefix="fixture-",dir=tmp_root) as tmp:
        source=Path(tmp)
        stable=source/"unveraendert.bin"
        changed=source/"geaendert.txt"
        deleted=source/"spaeter-geloescht.txt"
        added=source/"neu.txt"
        stable.write_bytes(bytes(range(256))*(SIZE//256))
        changed.write_bytes(b"alte version\n")
        deleted.write_bytes(b"bleibt im ersten stand\n")
        for p in (stable,changed,deleted):
            os.chmod(p,0o600)
        stamp=changed.stat().st_mtime_ns
        def phase(number):
            return lambda state,fields:publish(state,fields|{"fixture_generation":number})
        guard()
        first=snapshot(source,destination,source_uuid,None,guard,phase(1),
                       before_commit=before_commit,fixture=True)
        changed.write_bytes(b"neue version\n")
        os.utime(changed,ns=(stamp,stamp))
        deleted.unlink()  # only synthetic temporary file, not any HDD entry
        added.write_bytes(b"neue datei\n")
        os.chmod(added,0o600)
        guard()
        second=snapshot(source,destination,source_uuid,first["snapshot"],guard,phase(2),
                        before_commit=before_commit,fixture=True)
        archive=Path(destination)/"NCC_Backup"/("fixture-"+str(UUID(source_uuid)))
        old,new=archive/first["snapshot"],archive/second["snapshot"]
        guard()
        linked=os.path.samestat((old/stable.name).stat(),(new/stable.name).stat())
        retained=(old/deleted.name).read_bytes()==b"bleibt im ersten stand\n" and not (new/deleted.name).exists()
        changed_ok=((old/changed.name).read_bytes()==b"alte version\n"
                    and (new/changed.name).read_bytes()==b"neue version\n"
                    and not os.path.samestat((old/changed.name).stat(),(new/changed.name).stat()))
        if not (linked and retained and changed_ok):
            raise BackupError("Test der Hardlinks, älteren Dateien oder Änderungen fehlgeschlagen.")
        return {"first_snapshot":first["snapshot"],"snapshot":second["snapshot"],
                "files":first["files"]+second["files"],"bytes":first["bytes"]+second["bytes"],
                "verified_files":first["verified_files"]+second["verified_files"],
                "unchanged_linked":linked,"deleted_retained":retained,"changed_retained":changed_ok,
                "fixture_generation":2}
