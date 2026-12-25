"""Offline personal course snapshot. Stop the app first. Use trusted local media only.

python -m scripts.cn_study_recovery snapshot HOME NEW_BACKUP
python -m scripts.cn_study_recovery restore BACKUP NEW_HOME --digest SHA256
The digest must be kept separately. Never point this at a shared installation.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from scripts.campus_backup import _sha256_file, _snapshot_sqlite

DB = Path("data/user/cn_study.db")
KB = Path("data/knowledge_bases")
CONFIG = KB / "kb_config.json"
SCHEMA = "cn-study-local-1"
TABLES = {"courses", "citations", "doubts", "drills", "receipts", "review_plans",
          "review_events", "c1_events", "study_tasks", "study_commands",
          "course_lessons", "lesson_commands", "lesson_pages", "team_exposures", "team_runs", "material_tests"}


def _check(path: Path) -> None:
    if (path.absolute() != path.resolve() or path.is_symlink()
            or getattr(path, "is_junction", lambda: False)()
            or not (path.is_dir() or path.is_file() and path.stat().st_nlink == 1)):
        raise ValueError("Unsupported source or linked path")


def _inventory(root: Path) -> dict[str, str]:
    entries = {}
    for path in sorted(root.rglob("*")):
        _check(path)
        if not path.is_file() or path == root / "manifest.json":
            continue
        rel = path.relative_to(root)
        if rel not in (DB, CONFIG) and not (rel.is_relative_to(KB) and len(rel.parts) >= 5
                                           and rel.parts[3] == "raw"):
            raise ValueError("Unexpected backup file")
        entries[rel.as_posix()] = _sha256_file(path)
    if DB.as_posix() not in entries:
        raise ValueError("Missing study database")
    return entries


def _verify_data(root: Path) -> None:
    # Only inspect the standalone SQLite snapshot, never the live WAL via immutable.
    with closing(sqlite3.connect((root / DB).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute(
            "PRAGMA foreign_key_check"
        ).fetchone():
            raise ValueError("Invalid study database")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"courses", "doubts"} <= tables or tables - TABLES - {"sqlite_sequence"}:
            raise ValueError("Unrecognized study schema")
        for table in TABLES & tables:
            for owner, in db.execute(f"SELECT DISTINCT owner FROM {table}"):
                record = json.loads(owner)
                if not (isinstance(record, list) and len(record) == 3
                        and record[:2] == ["local-admin", None] and isinstance(record[2], str)):
                    raise ValueError("Use an account-aware backup for multi-user data")
    if (root / CONFIG).exists():
        _registry(root)


def _registry(root: Path) -> dict:
    registry = json.loads((root / CONFIG).read_bytes())["knowledge_bases"]
    if not isinstance(registry, dict):
        raise ValueError("Invalid knowledge base registry")
    local = {}
    for key, row in registry.items():
        if (not key or key in (".", "..") or any(c in key for c in ("/", "\\", ":"))
                or not isinstance(row, dict) or row.get("path", key) != key):
            raise ValueError("Only local knowledge bases are supported")
        local[key] = {k: row[k] for k in ("path", "description", "rag_provider")
                      if isinstance(row.get(k), str)}
    return {"knowledge_bases": local}


@contextmanager
def _publish(source: Path, dest: Path):
    _check(source)
    _check(dest.parent)
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    if dest.resolve().is_relative_to(source.resolve()):
        raise ValueError("Choose a separate destination")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staging = Path(tmp).resolve() / "stage"
        staging.mkdir(mode=0o700)
        yield staging
        # On Windows a scanner can transiently hold a just-verified SQLite file.
        # Never fall back to publishing files piecemeal or replacing a destination.
        for attempt in range(6):
            if dest.exists() or dest.is_symlink():
                raise FileExistsError(dest)
            try:
                staging.rename(dest)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or attempt == 5:
                    raise
                time.sleep(0.05 * 2**attempt)


def snapshot(home: Path, dest: Path) -> str:
    home = home.absolute()
    with _publish(home, dest) as staging:
        if any((home / "data" / p).exists() for p in (
            "system/auth/users.json", "system/auth/restore.pending", "users", "user/auth_users.json"
        )):
            raise ValueError("Shared or pending recovery state")
        _check(home / DB)
        _snapshot_sqlite(home / DB, staging / DB)
        if (home / CONFIG).exists():
            _check(home / CONFIG)
            registry = _registry(home)
            (staging / KB).mkdir(parents=True)
            (staging / CONFIG).write_text(json.dumps(registry, ensure_ascii=False), encoding="utf8")
            for name in registry["knowledge_bases"]:
                raw = KB / name / "raw"
                if not (home / raw).exists():
                    continue
                _check(home / raw)
                for item in (home / raw).rglob("*"):
                    _check(item)
                    if item.is_file():
                        target = staging / item.relative_to(home)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(item, target)
        _verify_data(staging)
        meta = {"format": SCHEMA, "files": _inventory(staging)}
        content = json.dumps(meta, sort_keys=True).encode()
        (staging / "manifest.json").write_bytes(content)
    return sha256(content).hexdigest()


def restore(bundle: Path, dest: Path, digest: str) -> None:
    bundle = bundle.absolute()
    with _publish(bundle, dest) as staging:
        _check(bundle / "manifest.json")
        content = (bundle / "manifest.json").read_bytes()
        if sha256(content).hexdigest() != digest:
            raise ValueError("Wrong manifest digest")
        expected = json.loads(content)
        actual = _inventory(bundle)
        if expected != {"format": SCHEMA, "files": actual}:
            raise ValueError("Backup inventory mismatch")
        # Copy only verified, enumerated paths. Never interpret manifest keys as paths.
        for name in actual:
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundle / name, target)
        if _inventory(staging) != actual:
            raise ValueError("Backup changed while copying")
        _verify_data(staging)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["snapshot", "restore"])
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--digest")
    args = parser.parse_args()
    if args.operation == "snapshot":
        print(snapshot(args.source, args.destination))
    elif args.digest:
        restore(args.source, args.destination, args.digest)
        print("Verified and restored into a new local home")
    else:
        parser.error("restore requires the separate --digest value")


if __name__ == "__main__":
    main()
