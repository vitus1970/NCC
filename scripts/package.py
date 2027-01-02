"""Create the existing NCC release ZIP layout from an explicit source allowlist."""
from __future__ import annotations
from pathlib import Path
import argparse
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ("config.yaml", "apparmor.txt", "Dockerfile", ".dockerignore",
         "README.md", "DOCS.md", "DESIGN.md", "CHANGELOG.md", "smb_entry.c")


def package(test_log: Path) -> Path:
    config = (ROOT / "ncc/config.yaml").read_text(encoding="utf-8")
    match = re.search(r'^version:\s*"?(\d+\.\d+\.\d+)"?\s*$', config, re.MULTILINE)
    if not match:
        raise ValueError("Keine eindeutige Versionsnummer in ncc/config.yaml.")
    version = match.group(1)
    if not test_log.is_file() or test_log.is_symlink():
        raise ValueError("Testprotokoll fehlt.")
    entries = [ROOT / "START_HIER.txt", *(ROOT / "ncc" / name for name in FILES)]
    for pattern in ("ncc/app/*.py", "ncc/tests/test_*.py", "ncc/translations/*.yaml", "vorschau/*.html"):
        found = sorted(ROOT.glob(pattern))
        if not found:
            raise ValueError(f"Quelldateien fehlen: {pattern}")
        entries.extend(found)
    if any(not p.is_file() or p.is_symlink() for p in entries):
        raise ValueError("Quelldatei fehlt oder ist ein symbolischer Link.")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / f"NCC_{version}.zip"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(entries):
            z.write(path, path.relative_to(ROOT).as_posix())
        z.write(test_log, "TESTERGEBNIS.txt")
    with zipfile.ZipFile(target) as z:
        if z.testzip() is not None:
            raise RuntimeError("ZIP-Prüfung fehlgeschlagen.")
        if "ncc/config.yaml" not in z.namelist():
            raise RuntimeError("Add-on-Manifest fehlt.")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-log", required=True, type=Path)
    args = parser.parse_args()
    print(package(args.test_log))
