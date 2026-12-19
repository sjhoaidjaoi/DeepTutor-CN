"""T-06: Per-session logout revocation, WS query-token ban, 500 redaction, and login brute-force protection."""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, WebSocket
from fastapi.testclient import TestClient
import pytest

from deeptutor.api import main as api_main
from deeptutor.api.routers import auth as auth_router
from deeptutor.logging.configure import configure_logging
from deeptutor.logging.formatters import JsonlFormatter, SecretRedactionFilter
from deeptutor.multi_user import identity, revocation
from deeptutor.services import auth as auth_service


def _setup_campus_auth(monkeypatch):
    secret = "t06-campus-secret-material-at-least-32-bytes"
    identity.SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secret, encoding="utf-8")
    identity.save_user("operator", "pw-op", role="admin")
    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setenv("CAMPUS_ORIGIN", "https://campus.test")
    monkeypatch.setattr(auth_service, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_service, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_router, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", secret)


def test_t06_logout_revokes_only_current_session_while_other_device_stays_valid(mu_isolated_root, monkeypatch):
    _setup_campus_auth(monkeypatch)
    identity.save_user("alice", auth_service.hash_password("pw-alice-123"), role="user")

    app = FastAPI()
    app.include_router(auth_router.router, prefix="/api/auth")

    @app.get("/api/protected")
    async def protected(_p=Depends(auth_router.require_auth)):
        return {"ok": True}

    @app.websocket("/api/ws/ping")
    async def ws_ping(ws: WebSocket):
        ut = await auth_router.ws_require_auth(ws)
        if ut is auth_router.ws_auth_failed:
            return
        await ws.accept()
        await ws.send_text("pong")
        await ws.close()
        auth_router.reset_current_user(ut)

    with TestClient(app) as client_a, TestClient(app) as client_b:
        r_a = client_a.post(
            "/api/auth/login",
            json={"username": "alice", "password": "pw-alice-123"},
            headers={"origin": "https://campus.test"},
        )
        assert r_a.status_code == 200
        tok_a = client_a.cookies.get(auth_router._COOKIE_NAME)
        assert tok_a

        r_b = client_b.post(
            "/api/auth/login",
            json={"username": "alice", "password": "pw-alice-123"},
            headers={"origin": "https://campus.test"},
        )
        assert r_b.status_code == 200
        tok_b = client_b.cookies.get(auth_router._COOKIE_NAME)
        assert tok_b and tok_b != tok_a

        # Logout on device A revokes tok_a server-side, even if client replays raw token later.
        assert client_a.post("/api/auth/logout").status_code == 200
        assert client_a.get("/api/protected", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 401
        with pytest.raises(Exception):
            with client_a.websocket_connect(
                "/api/ws/ping",
                headers={"origin": "https://campus.test", "Authorization": f"Bearer {tok_a}"},
            ):
                pass

        # Device B session MUST remain valid.
        assert client_b.get("/api/protected").status_code == 200
        with client_b.websocket_connect("/api/ws/ping", headers={"origin": "https://campus.test"}) as ws_b:
            assert ws_b.receive_text() == "pong"

        # Account-wide password change still revokes device B too.
        assert identity.set_password("alice", auth_service.hash_password("pw-alice-new"))
        assert client_b.get("/api/protected").status_code == 401


def test_t06_ws_rejects_query_token_and_accepts_cookie_or_bearer(mu_isolated_root, monkeypatch):
    _setup_campus_auth(monkeypatch)
    rec = identity.save_user("bob", "pw-bob-123", role="user")
    tok = auth_service.create_token("bob", "user", rec["id"], generation=rec["generation"])

    app = FastAPI()

    @app.websocket("/api/ws/test")
    async def ws_test(ws: WebSocket):
        ut = await auth_router.ws_require_auth(ws)
        if ut is auth_router.ws_auth_failed:
            return
        await ws.accept()
        await ws.send_text("ok")
        await ws.close()
        auth_router.reset_current_user(ut)

    with TestClient(app) as client:
        # Query parameter ?token= MUST be refused in campus mode.
        with pytest.raises(Exception):
            with client.websocket_connect(
                f"/api/ws/test?token={tok}",
                headers={"origin": "https://campus.test"},
            ):
                pass
        # Even if valid cookie is present, carrying ?token= in URL is rejected.
        client.cookies.set(auth_router._COOKIE_NAME, tok)
        with pytest.raises(Exception):
            with client.websocket_connect(
                f"/api/ws/test?token={tok}",
                headers={"origin": "https://campus.test"},
            ):
                pass
        client.cookies.clear()
        # Authorization: Bearer header works.
        with client.websocket_connect(
            "/api/ws/test",
            headers={"origin": "https://campus.test", "Authorization": f"Bearer {tok}"},
        ) as ws:
            assert ws.receive_text() == "ok"


def test_t06_500_error_sanitized_and_log_filter_redacts_secrets(mu_isolated_root, monkeypatch, caplog):
    _setup_campus_auth(monkeypatch)

    app = FastAPI()
    app.middleware("http")(api_main.json_error_boundary)

    fake_secret = "sk-" + "secretvalue1234567890"
    fake_jwt = "eyJ" + "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payloadvalue.signaturevalue"

    @app.get("/boom")
    async def boom():
        raise RuntimeError(f"sqlite failure /app/data/system/auth/auth_secret api_key={fake_secret}")

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/boom")
    assert resp.status_code == 500
    body = resp.json()
    assert body["detail"] == "Internal server error"
    assert "error_id" in body and body["error_id"]
    assert "RuntimeError" not in resp.text
    assert "auth_secret" not in resp.text
    assert fake_secret[:8] not in resp.text

    rec = logging.LogRecord(
        name="deeptutor.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg=f"Failed header Authorization: Bearer {fake_jwt} key={fake_secret} password=mysecretpw",
        args=(),
        exc_info=None,
    )
    assert SecretRedactionFilter().filter(rec) is True
    formatted = JsonlFormatter().format(rec)
    assert "signaturevalue" not in formatted
    assert fake_secret not in formatted
    assert "mysecretpw" not in formatted
    assert "[REDACTED" in formatted

    cfg = configure_logging(force=True)
    assert cfg is not None


def test_t06_campus_login_rate_limit_blocks_bruteforce(mu_isolated_root, monkeypatch):
    _setup_campus_auth(monkeypatch)
    identity.save_user("carol", "correct-password-1", role="user")

    app = FastAPI()
    app.include_router(auth_router.router, prefix="/api/auth")

    with TestClient(app) as client:
        for _ in range(5):
            r = client.post(
                "/api/auth/login",
                json={"username": "carol", "password": "wrong"},
                headers={"origin": "https://campus.test"},
            )
            assert r.status_code == 401
        r6 = client.post(
            "/api/auth/login",
            json={"username": "carol", "password": "wrong"},
            headers={"origin": "https://campus.test"},
        )
        assert r6.status_code == 429
        assert int(r6.headers["retry-after"]) >= 1
        # Even the right password is throttled during lockout window.
        r7 = client.post(
            "/api/auth/login",
            json={"username": "carol", "password": "correct-password-1"},
            headers={"origin": "https://campus.test"},
        )
        assert r7.status_code == 429
