"""Offline 1.3 RC.1 QA clone. Refuse live sources, links, in-place changes and existing destinations."""
from argparse import ArgumentParser
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()


def verify_path(path):
    for entry in [*reversed(path.parents),path]:
        if entry.exists():
            st = entry.lstat()
            if st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or (entry.is_file() and st.st_nlink!=1):
                raise ValueError("Reparse point or hardlink in clone path")


def copy_library(source, target):
    import msvcrt
    verify_path(source)
    verify_path(target)
    if (target.exists() or target.is_relative_to(source) or source.is_relative_to(target)
            or not (source/"vanta.db").is_file() or (source/".reclaim").exists() and any((source/".reclaim").iterdir())):
        raise ValueError("Use a closed library and a new, separate destination")
    lock_path = source/"runtime.lock"
    verify_path(lock_path)
    if not lock_path.is_file():
        raise ValueError("Cannot establish broker lock. Supply a closed 1.3 library with runtime.lock.")
    with lock_path.open("r+b") as lock:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        try:
            target.mkdir(parents=True,exist_ok=False)
            (target/".qa-copy").write_text("no automatic job restart or monitors\n",encoding="ascii")
            for root,dirs,names in os.walk(source,onerror=lambda e: (_ for _ in ()).throw(e)):
                root = Path(root)
                for name in dirs+names:
                    verify_path(root/name)
                relative = root.relative_to(source)
                (target/relative).mkdir(exist_ok=True)
                for name in names:
                    if root==source and name in ("runtime.lock","runtime.dpapi",".qa-copy","vanta.db-shm"):
                        continue
                    src = root/name
                    dest = target/relative/name
                    shutil.copy2(src,dest)
                    if digest(src)!=digest(dest):
                        raise ValueError("Copy mismatch")
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
    # Open only the copy, including its matching WAL. The original remains the rollback point.
    with sqlite3.connect(target/"vanta.db") as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("Invalid SQLite copy")
        for table,cols in {"projects":["video_path","audio_path","chat_path","transcript_path","source_url"],
                           "clips":["export_path","thumbnail_path"]}.items():
            for col in cols:
                for key,value in db.execute(f"SELECT id,{col} FROM {table} WHERE {col} IS NOT NULL").fetchall():
                    old = Path(value)
                    if old.is_absolute() and old.is_relative_to(source):
                        new = target/old.relative_to(source)
                        db.execute(f"UPDATE {table} SET {col}=? WHERE id=?",(str(new),key))
    os.environ["VANTA_DATA_DIR"] = str(target)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from vanta_backend.core.jobs import JobStore
    store = JobStore()
    with sqlite3.connect(store.db_path) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Migration failed integrity checks")
        print(json.dumps({table:db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                          for table in ("projects","clips","jobs","project_archive")}))


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("source",type=Path)
    parser.add_argument("target",type=Path)
    args = parser.parse_args()
    copy_library(Path(os.path.abspath(args.source)),Path(os.path.abspath(args.target)))
