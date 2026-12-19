"""T-10: Campus deployment config hardening, preflight checks, and complete backup/restore with external monotonic anchor."""
from __future__ import annotations

import json
from pathlib import Path
import re
import secrets
import sqlite3
import tarfile

import pytest

from deeptutor.multi_user import identity, revocation, session_revocation
from scripts import campus_backup, campus_preflight, campus_restore

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t10_deployment_assets_hardened_and_aligned():
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG NPM_REGISTRY=" in dockerfile
    assert "ARG PIP_INDEX_URL=" in dockerfile
    assert "ARG APT_MIRROR=" in dockerfile
    assert re.search(r"(?m)^USER deeptutor$", dockerfile)

    compose = (REPO_ROOT / "deploy/campus/docker-compose.campus.yml").read_text(encoding="utf-8")
    assert 'user: "${PUID:-1000}:${PGID:-1000}"' in compose
    assert "cap_drop:" in compose and "- ALL" in compose
    assert "BACKEND_WORKERS: \"1\"" in compose
    assert "mem_limit:" in compose and "cpus:" in compose

    nginx = (REPO_ROOT / "deploy/campus/nginx.campus.conf").read_text(encoding="utf-8")
    next_cfg = (REPO_ROOT / "web/next.config.js").read_text(encoding="utf-8")
    assert "210 * 1024 * 1024" in next_cfg
    assert "client_max_body_size 210m;" in nginx
    assert "Strict-Transport-Security" in nginx
    assert "limit_req_zone" in nginx and "limit_req zone=campus_login" in nginx
    assert "limit_req_status 429;" in nginx
    assert "proxy_buffering off;" in nginx

    logrotate = (REPO_ROOT / "deploy/campus/logrotate.conf").read_text(encoding="utf-8")
    assert "/app/data/user/logs/*.jsonl" in logrotate


def test_t10_preflight_checks_actual_sqlite_locations(tmp_path):
    data_dir = tmp_path / "data"
    (data_dir / "user" / "logs").mkdir(parents=True)
    for rel in ("user/chat_history.db", "user/usage.sqlite3", "user/model-budget.sqlite3"):
        (data_dir / rel).write_bytes(b"")

    findings = {item["check"]: item for item in campus_preflight.run_checks(data_dir)}
    assert findings["sqlite:user/chat_history.db"]["status"] == "OK"
    assert findings["sqlite:user/usage.sqlite3"]["status"] == "OK"
    assert findings["sqlite:user/model-budget.sqlite3"]["status"] == "OK"
    assert findings["logs-dir"]["status"] == "OK"


def _seed_sqlite(path: Path, table: str, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {table} (k TEXT PRIMARY KEY, v TEXT)")
        conn.execute(f"INSERT OR REPLACE INTO {table}(k, v) VALUES (?, ?)", ("key", value))
        conn.commit()
    finally:
        conn.close()


def _read_sqlite(path: Path, table: str) -> str:
    conn = sqlite3.connect(str(path))
    try:
        return str(conn.execute(f"SELECT v FROM {table} WHERE k='key'").fetchone()[0])
    finally:
        conn.close()


def test_t10_backup_and_restore_cover_all_stores_and_merge_session_revocations(
    mu_isolated_root, monkeypatch
):
    data = mu_isolated_root / "data"
    auth = identity.AUTH_DIR
    auth.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    revocation.initialize()
    identity.save_user("operator", "pw-op", role="admin")
    identity.save_user("alice", "pw-a", role="user")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")

    _seed_sqlite(data / "user/chat_history.db", "kv", "chat-v1")
    _seed_sqlite(data / "user/usage.sqlite3", "kv", "usage-v1")
    _seed_sqlite(data / "user/model-budget.sqlite3", "kv", "budget-v1")
    _seed_sqlite(data / "user/web-source-sync.sqlite", "kv", "websync-v1")
    _seed_sqlite(data / "user/runtime_state/calendar/calendar.sqlite", "kv", "cal-v1")
    _seed_sqlite(data / "user/runtime_state/task-board/tasks.sqlite", "kv", "task-v1")
    (data / "memory").mkdir(parents=True, exist_ok=True)
    (data / "memory/notes.md").write_text("mem-v1", encoding="utf-8")
    (data / "partners/p1").mkdir(parents=True, exist_ok=True)
    (data / "partners/p1/config.json").write_text('{"name":"P1"}', encoding="utf-8")
    (data / "system/grants").mkdir(parents=True, exist_ok=True)
    (data / "system/grants/g1.json").write_text('{"kb":"course"}', encoding="utf-8")
    (data / "system/audit").mkdir(parents=True, exist_ok=True)
    (data / "system/audit/events.jsonl").write_text('{"event":"ok"}\n', encoding="utf-8")
    session_revocation.revoke_session("jti-archived-1", exp=9_999_999_999.0)

    archive = campus_backup.build_backup(data, mu_isolated_root / "backups")

    # Mutate data post-backup and add a newer live session revocation.
    _seed_sqlite(data / "user/model-budget.sqlite3", "kv", "budget-v2")
    _seed_sqlite(data / "user/runtime_state/calendar/calendar.sqlite", "kv", "cal-lost")
    _seed_sqlite(data / "user/runtime_state/task-board/tasks.sqlite", "kv", "task-lost")
    (data / "memory/notes.md").write_text("mem-lost", encoding="utf-8")
    (data / "system/grants/g1.json").unlink()
    session_revocation.revoke_session("jti-live-2", exp=9_999_999_999.0)

    assert campus_restore.restore(archive, data, True) == 0
    assert _read_sqlite(data / "user/model-budget.sqlite3", "kv") == "budget-v2"
    assert _read_sqlite(data / "user/runtime_state/calendar/calendar.sqlite", "kv") == "cal-v1"
    assert _read_sqlite(data / "user/runtime_state/task-board/tasks.sqlite", "kv") == "task-v1"
    assert (data / "memory/notes.md").read_text(encoding="utf-8") == "mem-v1"
    assert (data / "partners/p1/config.json").read_text(encoding="utf-8") == '{"name":"P1"}'
    assert not (data / "system/grants/g1.json").exists()
    assert "events.jsonl" in [p.name for p in (data / "system/audit").iterdir()]
    # Both archived and newer live session revocations must survive restore.
    assert session_revocation.is_session_revoked("jti-archived-1") is True
    assert session_revocation.is_session_revoked("jti-live-2") is True


def test_t10_full_volume_rollback_blocked_and_process_detection(mu_isolated_root, monkeypatch):
    data = mu_isolated_root / "data"
    auth = identity.AUTH_DIR
    auth.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    revocation.initialize()
    identity.save_user("operator", "pw-op", role="admin")
    (data / "user/workspace").mkdir(parents=True, exist_ok=True)
    (data / "user/workspace/doc.txt").write_text("v1", encoding="utf-8")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")

    ledger = mu_isolated_root / "external_anchor" / "anchor-ledger.json"
    archive_1 = campus_backup.build_backup(
        data, mu_isolated_root / "backups", backup_type="full_volume", anchor_ledger=ledger
    )
    (data / "user/workspace/doc.txt").write_text("v2", encoding="utf-8")
    archive_2 = campus_backup.build_backup(
        data, mu_isolated_root / "backups", backup_type="full_volume", anchor_ledger=ledger
    )

    # 1. Missing external anchor MUST block full_volume restore.
    with pytest.raises(SystemExit, match="external monotonic anchor"):
        campus_restore.restore(archive_2, data, True, backup_type="full_volume")

    # 2. Mixing app_data and full_volume modes MUST be rejected.
    with pytest.raises(SystemExit, match="backup_type mismatch"):
        campus_restore.restore(archive_1, data, True, backup_type="app_data")

    # 3. Attempting to roll back to older archive_1 against latest anchor MUST fail!
    with pytest.raises(SystemExit, match="rollback|anchor"):
        campus_restore.restore(
            archive_1, data, True, backup_type="full_volume", anchor_ledger=ledger
        )

    # 4. External anchor inside data_dir MUST be rejected.
    inside_ledger = data / "anchor-ledger.json"
    inside_ledger.write_text(ledger.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(SystemExit, match="outside data_dir"):
        campus_restore.restore(
            archive_2, data, True, backup_type="full_volume", anchor_ledger=inside_ledger
        )

    # 5. Active running worker process detection blocks restore even if ports appear free.
    monkeypatch.setattr(campus_restore, "_active_deeptutor_processes", lambda _d: [99999])
    with pytest.raises(SystemExit, match="active DeepTutor server processes"):
        campus_restore.restore(
            archive_2, data, True, backup_type="full_volume", anchor_ledger=ledger
        )
    monkeypatch.undo()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")

    # 6. Even the latest backup cannot certify post-backup changes.
    (data / "user/workspace/doc.txt").write_text("v3", encoding="utf-8")
    with pytest.raises(SystemExit, match="full_volume restore disabled"):
        campus_restore.restore(
            archive_2, data, True, backup_type="full_volume", anchor_ledger=ledger
        )
    assert (data / "user/workspace/doc.txt").read_text(encoding="utf-8") == "v3"


def test_t10_tampered_manifest_file_inside_valid_checksum_archive_rejected(
    mu_isolated_root, monkeypatch, tmp_path
):
    data = mu_isolated_root / "data"
    auth = identity.AUTH_DIR
    auth.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    revocation.initialize()
    identity.save_user("operator", "pw-op", role="admin")
    (data / "user/workspace").mkdir(parents=True, exist_ok=True)
    (data / "user/workspace/a.txt").write_text("clean", encoding="utf-8")
    archive = campus_backup.build_backup(data, mu_isolated_root / "backups")

    # Re-pack archive with a modified payload file while updating .sha256 sidecar, leaving manifest stale.
    unpack = tmp_path / "unpack"
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(unpack, filter="data")
    (unpack / "data/user/workspace/a.txt").write_text("tampered", encoding="utf-8")
    tampered = tmp_path / "tampered.tar.gz"
    with tarfile.open(tampered, "w:gz") as tar:
        tar.add(unpack / "data", arcname="data")
    import hashlib

    digest = hashlib.sha256(tampered.read_bytes()).hexdigest()
    tampered.with_suffix(".tar.gz.sha256").write_text(f"{digest}  {tampered.name}\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="backup file hash mismatch"):
        campus_restore.restore(tampered, data, True)
