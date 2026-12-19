#!/usr/bin/env python3
"""Campus beta restore: unpack a ``campus_backup.py`` tarball into ``data/``.

Usage:
    python3 scripts/campus_restore.py backups/deeptutor-campus-YYYYmmdd-HHMMSS.tar.gz [--yes]

Safety:
    * refuses to run while the app answers on the frontend/backend ports;
    * writes a pre-restore snapshot of the current data tree first;
    * preserves live deployment state and merges archived tombstones.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import socket
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROBE_PORTS = (3782, 8001)


def _port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _active_deeptutor_processes(data_dir: Path) -> list[int]:
    """Detect live DeepTutor server processes even on non-default ports."""
    import os

    pids: list[int] = []
    self_pid = os.getpid()
    try:
        import psutil
    except ImportError:
        psutil = None  # type: ignore[assignment]
    if psutil is None:
        return pids
    target_home = str(data_dir.parent.resolve())
    target_data = str(data_dir.resolve())
    for proc in psutil.process_iter(["pid", "cmdline", "cwd", "environ"]):
        try:
            pid = int(proc.info["pid"])
            if pid == self_pid:
                continue
            cmdline = " ".join(proc.info.get("cmdline") or [])
            if not cmdline:
                continue
            is_server = (
                "deeptutor.api.main" in cmdline
                or "deeptutor start" in cmdline
                or "deeptutor serve" in cmdline
            )
            if not is_server:
                continue
            cwd = str(proc.info.get("cwd") or "")
            env = proc.info.get("environ") or {}
            home = str(env.get("DEEPTUTOR_HOME") or "")
            if (
                target_home in cmdline
                or target_data in cmdline
                or target_home in cwd
                or home == target_home
            ):
                pids.append(pid)
        except Exception:
            continue
    return pids


def _verify_checksum(archive: Path) -> str:
    sidecar = archive.with_suffix(".tar.gz.sha256")
    if not sidecar.exists():
        raise SystemExit("missing backup checksum")
    expected = sidecar.read_text(encoding="utf-8").split()[0].strip()
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if expected != actual:
        raise SystemExit(f"checksum mismatch: expected {expected}, got {actual}")
    print("checksum: OK")
    return actual


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _verify_manifest(extracted: Path, expected_type: str) -> dict:
    import json

    manifest_file = extracted / "backup-manifest.json"
    if not manifest_file.is_file():
        if expected_type != "app_data":
            raise SystemExit("missing backup-manifest.json in archive")
        print(
            "warning: legacy app_data archive without backup-manifest.json; "
            "verifying via archive sha256 and live authority protections"
        )
        return {}
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise SystemExit("invalid backup-manifest.json")
    actual_type = str(manifest.get("backup_type") or "app_data")
    if actual_type != expected_type:
        raise SystemExit(
            f"backup_type mismatch: archive is {actual_type!r}, restore requested {expected_type!r}"
        )
    files = manifest.get("files")
    if isinstance(files, dict):
        actual_paths = {
            p.relative_to(extracted).as_posix()
            for p in extracted.rglob("*")
            if p.is_file() and p != manifest_file
        }
        expected_paths = set(files.keys())
        if actual_paths != expected_paths:
            raise SystemExit("backup manifest file set mismatch")
        for rel_posix, meta in files.items():
            target = extracted / rel_posix
            if not target.is_file() or _sha256_file(target) != meta.get("sha256"):
                raise SystemExit(f"backup file hash mismatch: {rel_posix}")
    return manifest


def _verify_external_anchor(
    *,
    anchor_ledger: Path | None,
    data_dir: Path,
    archive_sha256: str,
    manifest: dict,
) -> None:
    import json

    if anchor_ledger is None or not anchor_ledger.is_file():
        raise SystemExit("full_volume restore requires an external monotonic anchor ledger")
    resolved_ledger = anchor_ledger.resolve()
    if resolved_ledger == data_dir or resolved_ledger.is_relative_to(data_dir):
        raise SystemExit("external anchor ledger MUST reside outside data_dir")
    ledger = json.loads(resolved_ledger.read_text(encoding="utf-8"))
    entries = ledger.get("entries") if isinstance(ledger, dict) else None
    if not isinstance(entries, list) or not entries:
        raise SystemExit("external anchor ledger has no verified entries")
    latest = entries[-1]
    latest_seq = int(ledger.get("latest_seq") or 0)
    if int(latest.get("seq") or 0) != latest_seq:
        raise SystemExit("external anchor ledger sequence mismatch")
    if int(manifest.get("backup_seq") or 0) < latest_seq:
        raise SystemExit("refusing whole-volume rollback: archive is older than external anchor")
    if (
        latest.get("archive_sha256") != archive_sha256
        or latest.get("authority_digest") != manifest.get("authority_digest")
    ):
        raise SystemExit("external anchor mismatch: unverified whole-volume snapshot")


def restore(
    archive: Path,
    data_dir: Path,
    assume_yes: bool,
    *,
    backup_type: str = "app_data",
    anchor_ledger: Path | None = None,
    user_id: str | None = None,
) -> int:
    data_dir = data_dir.resolve()
    if backup_type not in {"app_data", "full_volume"}:
        raise SystemExit(f"Invalid backup_type: {backup_type!r}")
    if not archive.is_file():
        raise SystemExit(f"archive not found: {archive}")
    busy = [port for port in PROBE_PORTS if _port_busy(port)]
    if busy:
        raise SystemExit(
            f"ports {busy} still answer; stop the service first "
            "(`python3 scripts/docker_compose.py down` or `deeptutor stop`)"
        )
    active_pids = _active_deeptutor_processes(data_dir)
    if active_pids:
        raise SystemExit(
            f"active DeepTutor server processes {active_pids} detected; stop the service before restore"
        )
    archive_sha256 = _verify_checksum(archive)
    if not assume_yes:
        reply = input(f"Restore {archive.name} into {data_dir}? [y/N] ").strip().lower()
        if reply not in {"y", "yes"}:
            print("aborted")
            return 1

    sys.path.insert(0, str(PROJECT_ROOT))
    from deeptutor.multi_user.revocation import merge_for_restore, verify_authority, read_ledger
    from deeptutor.multi_user.session_revocation import merge_revoked_sessions, read_sessions
    from deeptutor.multi_user.store import locked, publish, unique_object
    import json
    from deeptutor.core.errors import AccessError
    from deeptutor.utils.fs_paths import extended_path, copy_file

    auth = data_dir / "system/auth"
    if not (auth / "users.json").is_file() or not (auth / "auth_secret").is_file():
        raise SystemExit("Missing live identity authority; cannot establish revocation state")
    pending = auth / "restore.pending"
    try:
        with locked(auth):
            if pending.exists():
                raise SystemExit("Incomplete recovery requires offline reconciliation")
            verify_authority(auth)
            read_sessions(auth / "revoked_sessions.json")
            if len((auth / "auth_secret").read_text("utf8").strip()) < 32:
                raise SystemExit("Invalid signing material")
            users = json.loads((auth / "users.json").read_text("utf8"), object_pairs_hook=unique_object)
            if not isinstance(users, dict) or not users:
                raise SystemExit("Invalid live identity authority")
            seen = set()
            for row in users.values():
                uid = row["id"]
                if (not isinstance(uid, str) or not uid.isascii()
                        or not uid.replace("_", "").replace("-", "").isalnum()
                        or uid.casefold() in seen or not row.get("generation")):
                    raise SystemExit("Invalid account identifier or generation")
                seen.add(uid.casefold())
    except (AccessError, OSError, TypeError, KeyError, ValueError) as exc:
        raise SystemExit("Cannot verify live identity or revocation state") from exc
    if user_id is not None and not any(
        row["id"] == user_id and not row.get("disabled") for row in users.values()
    ):
        raise SystemExit("Requested user is not active")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safety = data_dir.parent / f"data.pre-restore-{stamp}"

    with tempfile.TemporaryDirectory(prefix="deeptutor-restore-") as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            for entry in members:
                parts = entry.name.split("/")
                if (parts[0] != "data" or ".." in parts or "\\" in entry.name
                        or ":" in entry.name or not (entry.isfile() or entry.isdir())):
                    raise SystemExit("Unsafe backup member")
            tar.extractall(tmp, members=members, filter="data")
        extracted = Path(tmp) / "data"
        if not extracted.is_dir():
            raise SystemExit("archive has no data/ root")
        manifest = _verify_manifest(extracted, backup_type)
        if backup_type == "full_volume":
            _verify_external_anchor(
                anchor_ledger=anchor_ledger,
                data_dir=data_dir,
                archive_sha256=archive_sha256,
                manifest=manifest,
            )

            # A matching backup anchor cannot certify changes since the backup.
            raise SystemExit("Campus V0.1 full_volume restore disabled")

        if data_dir.exists():
            shutil.copytree(extended_path(data_dir), extended_path(safety), symlinks=True)
            print(f"pre-restore snapshot: {safety}")

        archived = extracted / "system/auth/revoked.json"
        archived_sessions = extracted / "system/auth/revoked_sessions.json"
        try:
            if archived.exists():
                read_ledger(archived)
            sessions = read_sessions(archived_sessions, legacy=True) if archived_sessions.exists() else {}
            with locked(auth):
                verify_authority(auth)
                if pending.exists() or users != json.loads(
                    (auth / "users.json").read_text("utf8"), object_pairs_hook=unique_object
                ):
                    raise SystemExit("Authority changed during recovery")
                publish(pending, {"snapshot": safety.name})
                merge_for_restore(auth / "revoked.json", archived)
                merge_revoked_sessions(sessions, path=auth / "revoked_sessions.json")
        except (AccessError, OSError, ValueError) as exc:
            raise SystemExit("Cannot verify revocation state") from exc

        # The archive cannot roll back authentication settings or the deployment
        # database. Restore only known content paths, never arbitrary top levels.
        paths = [
            "knowledge_bases",
            "user/workspace",
            "user/runtime_state",
            "memory",
            "partners",
            "user/chat_history.db",
            "user/cn_study.db",
            "user/web-source-sync.sqlite",
        ]
        # An account restore must never overwrite unrelated account content.
        if user_id is not None:
            paths = ["users/" + user_id]
        else:
            paths.extend("users/" + row["id"] for row in users.values() if not row.get("disabled"))
        for rel in paths:
            item = extracted / rel
            if not item.exists():
                continue
            target = data_dir / rel
            if target.resolve() != target or item.resolve() != item:
                raise SystemExit("Refusing linked restore path")
            # Overlay content only. Never follow existing links or restore
            # stale database journals and per-account credential settings.
            for source in item.rglob("*") if item.is_dir() else [item]:
                if source.is_dir():
                    continue
                relative = source.relative_to(item)
                if ({"settings", "grants", "auth", "audit"} & {part.casefold() for part in relative.parts}
                        or source.name.casefold() in {"usage.sqlite3", "model-budget.sqlite3", "request_budget.sqlite3"}
                        or source.name.endswith(("-shm", "-wal", "-journal"))):
                    continue
                dest = target / relative if item.is_dir() else target
                if dest.resolve() != dest or (dest.exists() and dest.stat().st_nlink != 1):
                    raise SystemExit("Refusing linked destination")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with source.open("rb") as stream:
                    if stream.read(16) == b"SQLite format 3\x00":
                        for suffix in ("-shm", "-wal", "-journal"):
                            Path(str(dest) + suffix).unlink(missing_ok=True)
                copy_file(source, dest)
            print(f"restored: {target}")

    with locked(auth):
        verify_authority(auth)
        pending.unlink()
    print("restore complete; start the service and run the health check")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    parser.add_argument("--backup-type", choices=("app_data", "full_volume"), default="app_data")
    parser.add_argument("--anchor-ledger", type=Path, default=None)
    parser.add_argument("--user-id", help="restore only this active user instead of all application content")
    args = parser.parse_args(argv)
    return restore(
        args.archive.resolve(),
        args.data_dir.resolve(),
        args.yes,
        backup_type=args.backup_type,
        user_id=args.user_id,
        anchor_ledger=args.anchor_ledger,
    )


if __name__ == "__main__":
    sys.exit(main())
