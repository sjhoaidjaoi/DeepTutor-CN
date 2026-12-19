#!/usr/bin/env python3
"""Campus beta backup: online SQLite snapshots + data tree, packed to a tarball.

Usage:
    python3 scripts/campus_backup.py [--data-dir data] [--out-dir backups]

The tarball contains ``data/`` with consistent SQLite copies (taken via
``sqlite3.Connection.backup`` so WAL mode never yields a torn file), the
knowledge bases, runtime settings, account content and deletion history. Secrets are
*not* filtered: this is a data backup requiring the live identity store, so store it with ``600``
permissions and never commit it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SQLITE_FILES = (
    "user/chat_history.db",
    "user/cn_study.db",
    "user/usage.sqlite3",
    "user/model-budget.sqlite3",
    "system/model-budget.sqlite3",
    "user/web-source-sync.sqlite",
    "system/login_rate_limit.sqlite3",
    "system/session_handoff.sqlite3",
)
# Directories copied verbatim (relative to the data dir).
COPY_DIRS = (
    Path("knowledge_bases"),
    Path("user/settings"),
    Path("user/workspace"),
    Path("user/runtime_state"),
    Path("memory"),
    Path("partners"),
    Path("system/grants"),
    Path("system/audit"),
    Path("users"),
)
BACKUP_TYPES = ("app_data", "full_volume")


def _snapshot_sqlite(src: Path, dest: Path) -> None:
    """Copy a live SQLite database with the backup API (WAL-safe)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _copy_content(source: str, dest: str):
    with open(source, "rb") as stream:
        if stream.read(16) == b"SQLite format 3\x00":
            _snapshot_sqlite(Path(source), Path(dest))
            return dest
    return shutil.copy2(source, dest)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _compute_authority_digest(data_dir: Path) -> str:
    h = hashlib.sha256()
    for rel in (
        "system/auth/revoked.json",
        "system/auth/revoked_sessions.json",
        "system/auth/users.json",
        "system/auth/revoked.initialized",
    ):
        p = data_dir / rel
        if p.is_file():
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def _update_anchor_ledger(
    ledger_path: Path,
    *,
    seq: int,
    created_at: str,
    archive_name: str,
    archive_sha256: str,
    authority_digest: str,
    backup_type: str,
) -> dict[str, object]:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, object] = {"latest_seq": 0, "entries": []}
    if ledger_path.exists():
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
            raise SystemExit(f"Corrupt external anchor ledger: {ledger_path}")
        existing = raw
    prev_seq = int(existing.get("latest_seq") or 0)
    if seq <= prev_seq:
        raise SystemExit(f"Non-monotonic backup sequence {seq} <= {prev_seq}")
    entries = list(existing["entries"])  # type: ignore[arg-type]
    entry = {
        "seq": seq,
        "created_at": created_at,
        "archive_name": archive_name,
        "archive_sha256": archive_sha256,
        "authority_digest": authority_digest,
        "backup_type": backup_type,
    }
    entries.append(entry)
    payload = {"latest_seq": seq, "entries": entries}
    tmp = ledger_path.with_name(f".{ledger_path.name}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ledger_path)
    return payload


def build_backup(
    data_dir: Path,
    out_dir: Path,
    *,
    backup_type: str = "app_data",
    anchor_ledger: Path | None = None,
) -> Path:
    if backup_type not in BACKUP_TYPES:
        raise SystemExit(f"Invalid backup_type {backup_type!r}; expected one of {BACKUP_TYPES}")
    if not data_dir.is_dir():
        raise SystemExit(f"data directory not found: {data_dir}")
    if anchor_ledger is not None:
        resolved_ledger = anchor_ledger.resolve()
        resolved_data = data_dir.resolve()
        if resolved_ledger == resolved_data or resolved_ledger.is_relative_to(resolved_data):
            raise SystemExit("External anchor ledger MUST be stored outside data_dir")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    archive = out_dir / f"deeptutor-campus-{stamp}.tar.gz"

    seq = 1
    if anchor_ledger is not None and anchor_ledger.exists():
        prev = json.loads(anchor_ledger.read_text(encoding="utf-8"))
        seq = int(prev.get("latest_seq") or 0) + 1

    authority_digest = _compute_authority_digest(data_dir)
    created_at = datetime.now().isoformat(timespec="seconds")

    with tempfile.TemporaryDirectory(prefix="deeptutor-backup-") as tmp:
        staging = Path(tmp) / "data"
        staging.mkdir(parents=True)
        manifest: dict[str, object] = {
            "version": 2,
            "created_at": created_at,
            "backup_type": backup_type,
            "backup_seq": seq if anchor_ledger is not None else 0,
            "authority_digest": authority_digest,
            "source_data_dir": str(data_dir),
            "sqlite_snapshots": [],
            "copied_dirs": [],
            "missing": [],
            "files": {},
        }
        for name in SQLITE_FILES:
            src = data_dir / name
            if not src.exists():
                manifest["missing"].append(str(src))  # type: ignore[union-attr]
                continue
            if src.resolve() != src.absolute() or not src.is_file() or src.stat().st_nlink != 1:
                raise SystemExit("Linked SQLite backup content is not supported")
            _snapshot_sqlite(src, staging / name)
            manifest["sqlite_snapshots"].append(name)  # type: ignore[union-attr]
        for rel in COPY_DIRS:
            src = data_dir / rel
            if not src.exists():
                continue
            if src.resolve() != src.absolute() or any(
                p.is_symlink() or getattr(p, "is_junction", lambda: False)()
                for p in src.rglob("*")
            ):
                raise SystemExit("Linked backup content is not supported")
            shutil.copytree(
                src,
                staging / rel,
                copy_function=_copy_content,
                ignore=shutil.ignore_patterns("*-wal", "*-shm", "*-journal"),
            )
            manifest["copied_dirs"].append(str(rel))  # type: ignore[union-attr]

        for ledger_rel in ("system/auth/revoked.json", "system/auth/revoked_sessions.json"):
            src_ledger = data_dir / ledger_rel
            if src_ledger.exists():
                (staging / ledger_rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src_ledger, staging / ledger_rel)

        files_index: dict[str, dict[str, object]] = {}
        for item in sorted(staging.rglob("*")):
            if not item.is_file():
                continue
            rel_posix = item.relative_to(staging).as_posix()
            files_index[rel_posix] = {
                "sha256": _sha256_file(item),
                "size": item.stat().st_size,
            }
        manifest["files"] = files_index

        (staging / "backup-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(staging, arcname="data")

    digest = _sha256_file(archive)
    archive.with_suffix(".tar.gz.sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="utf-8"
    )
    if anchor_ledger is not None:
        _update_anchor_ledger(
            anchor_ledger.resolve(),
            seq=seq,
            created_at=created_at,
            archive_name=archive.name,
            archive_sha256=digest,
            authority_digest=authority_digest,
            backup_type=backup_type,
        )
    print(f"backup: {archive}")
    print(f"sha256: {digest}")
    print(f"type:   {backup_type}")
    print(f"size:   {archive.stat().st_size / (1024 * 1024):.1f} MiB")
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "backups")
    parser.add_argument("--backup-type", choices=BACKUP_TYPES, default="app_data")
    parser.add_argument("--anchor-ledger", type=Path, default=None)
    args = parser.parse_args()
    build_backup(
        args.data_dir.resolve(),
        args.out_dir.resolve(),
        backup_type=args.backup_type,
        anchor_ledger=args.anchor_ledger,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
