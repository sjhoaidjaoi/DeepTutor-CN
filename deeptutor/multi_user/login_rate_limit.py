"""SQLite WAL sliding-window login brute-force rate limiter for campus mode."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import time

from fastapi import HTTPException, Request, status

from . import paths
from .campus import campus

USER_IP_LIMIT = 5
IP_LIMIT = 20
WINDOW_SECONDS = 300


def _limiter_db_path() -> Path:
    return Path(paths.SYSTEM_ROOT) / "login_rate_limit.sqlite3"


def client_ip_from_request(request: Request | None) -> str:
    if request is None:
        return "unknown"
    host = request.client.host if request.client and request.client.host else ""
    # Only honor forwarded peer headers when coming directly from local reverse proxy.
    if host in {"127.0.0.1", "::1"}:
        forwarded = request.headers.get("x-real-ip") or ""
        if forwarded.strip():
            return forwarded.strip().split(",")[0].strip()
    return host or "unknown"


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS login_attempts (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               scope TEXT NOT NULL,
               key TEXT NOT NULL,
               created_at REAL NOT NULL
           )"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_key ON login_attempts(scope, key, created_at)"
    )
    return conn


def assert_login_allowed(
    client_ip: str,
    username: str,
    *,
    user_ip_limit: int = USER_IP_LIMIT,
    ip_limit: int = IP_LIMIT,
    window_seconds: int = WINDOW_SECONDS,
) -> None:
    if not campus():
        return
    now = time.time()
    cutoff = now - window_seconds
    norm_user = str(username or "").strip().casefold()
    norm_ip = str(client_ip or "unknown").strip() or "unknown"
    with closing(_connect(_limiter_db_path())) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM login_attempts WHERE created_at < ?", (cutoff,))
        user_rows = conn.execute(
            "SELECT created_at FROM login_attempts WHERE scope='user_ip' AND key=? AND created_at >= ? ORDER BY created_at ASC",
            (f"{norm_ip}|{norm_user}", cutoff),
        ).fetchall()
        ip_rows = conn.execute(
            "SELECT created_at FROM login_attempts WHERE scope='ip' AND key=? AND created_at >= ? ORDER BY created_at ASC",
            (norm_ip, cutoff),
        ).fetchall()
        conn.execute("COMMIT")

    retry_after = 0
    if len(user_rows) >= user_ip_limit:
        retry_after = max(retry_after, int(window_seconds - (now - float(user_rows[0][0]))) + 1)
    if len(ip_rows) >= ip_limit:
        retry_after = max(retry_after, int(window_seconds - (now - float(ip_rows[0][0]))) + 1)
    if retry_after > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(max(1, retry_after))},
        )


def record_login_failure(client_ip: str, username: str) -> None:
    if not campus():
        return
    now = time.time()
    norm_user = str(username or "").strip().casefold()
    norm_ip = str(client_ip or "unknown").strip() or "unknown"
    with closing(_connect(_limiter_db_path())) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO login_attempts(scope, key, created_at) VALUES (?, ?, ?)",
            ("user_ip", f"{norm_ip}|{norm_user}", now),
        )
        conn.execute(
            "INSERT INTO login_attempts(scope, key, created_at) VALUES (?, ?, ?)",
            ("ip", norm_ip, now),
        )
        conn.execute("COMMIT")


def clear_login_failures(client_ip: str, username: str) -> None:
    if not campus():
        return
    norm_user = str(username or "").strip().casefold()
    norm_ip = str(client_ip or "unknown").strip() or "unknown"
    path = _limiter_db_path()
    if not path.exists():
        return
    with closing(_connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM login_attempts WHERE scope='user_ip' AND key=?",
            (f"{norm_ip}|{norm_user}",),
        )
        conn.execute("COMMIT")
