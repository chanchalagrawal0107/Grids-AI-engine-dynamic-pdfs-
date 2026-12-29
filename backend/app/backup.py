"""Backup and restore of everything the engine stores (database + tenant files).

  python -m app.backup create <archive.tar.gz> [--with-voices]
  python -m app.backup restore <archive.tar.gz> [--force]

The database is copied with SQLite's online backup API, so a backup can be taken while the service runs.
Restore refuses to overwrite a data directory that already has tenants unless --force is given (stop the service first).
"""
import json
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from .config import VERSION, Settings
from .db import connect


def create(out: Path, with_voices: bool = False) -> dict:
    data = Settings().data_dir
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "grids.db"
        src, dst = connect(data / "grids.db"), sqlite3.connect(snap)
        try:
            src.backup(dst)  # consistent snapshot of a live database
            manifest = {"version": VERSION, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "migrations": [r[0] for r in dst.execute("SELECT name FROM schema_migrations ORDER BY name")],
                        "tenants": dst.execute("SELECT COUNT(*) FROM tenants").fetchone()[0], "documents": dst.execute("SELECT COUNT(*) FROM documents").fetchone()[0]}
        finally:
            src.close()
            dst.close()
        (Path(tmp) / "manifest.json").write_text(json.dumps(manifest, indent=1))
        with tarfile.open(out, "w:gz") as tar:
            tar.add(Path(tmp) / "manifest.json", "manifest.json")
            tar.add(snap, "grids.db")
            for name in ["tenants", ".signing_key"] + (["voices"] if with_voices else []):
                if (data / name).exists():
                    tar.add(data / name, name)
    return manifest


def restore(archive: Path, force: bool = False) -> dict:
    data = Settings().data_dir
    db = data / "grids.db"
    if db.exists() and not force:
        conn = connect(db)
        try:
            if conn.execute("SELECT name FROM sqlite_master WHERE name = 'tenants'").fetchone() and conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]:
                raise SystemExit(f"{data} already has data: stop the service and pass --force to replace it")
        finally:
            conn.close()
    data.mkdir(parents=True, exist_ok=True)
    for f in ("grids.db-wal", "grids.db-shm"):  # stale WAL files would be replayed onto the restored database
        (data / f).unlink(missing_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        manifest = json.load(tar.extractfile("manifest.json"))
        tar.extractall(data, filter="data")  # the "data" filter refuses absolute paths, links out of the target and device files
    (data / "manifest.json").unlink(missing_ok=True)
    return manifest


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "create":
        print(json.dumps(create(Path(argv[1]), "--with-voices" in argv)))
        return 0
    if len(argv) >= 2 and argv[0] == "restore":
        print(json.dumps(restore(Path(argv[1]), "--force" in argv)))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
