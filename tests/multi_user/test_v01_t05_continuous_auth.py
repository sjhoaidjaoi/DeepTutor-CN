"""T-05: Continuous authorization across SSE, NDJSON, binary, WebSocket, Partner Groups, and plugin runtime."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi import Depends, FastAPI, Request, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth as auth_router
from deeptutor.api.session_guard import SessionGuard
from deeptutor.multi_user import identity, revocation
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.plugins.runtime import PluginRuntimeError, _WorkerClient
from deeptutor.runtime.registry.capability_registry import CapabilityRegistry
from deeptutor.services import auth as auth_service
from deeptutor.services.partner_groups.manager import GroupMemberSnapshot, PartnerGroupManager
from deeptutor.services.partner_groups.models import PartnerGroupConfig
from deeptutor.services.partner_groups.store import (
    GroupTranscriptStore,
    PartnerGroupStore,
    PartnerInvocationStore,
)


def _setup_campus_auth(monkeypatch, tmp_path):
    secret = "t05-campus-secret-material-at-least-32-bytes"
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


def _issue_token_for(username: str) -> tuple[str, str]:
    rec = identity.load_users()[username]
    uid = rec["id"]
    token = auth_service.create_token(
        username,
        rec["role"],
        uid,
        generation=rec["generation"],
    )
    return uid, token


@pytest.mark.parametrize(
    "media_type,path",
    [
        ("text/event-stream", "/stream/sse"),
        ("application/x-ndjson", "/stream/ndjson"),
        ("application/ndjson", "/stream/ndjson2"),
        ("audio/mpeg", "/stream/audio"),
        ("application/octet-stream", "/stream/bin"),
        ("text/plain", "/stream/chunked"),
    ],
)
@pytest.mark.parametrize("change", ["disable", "logout"])
def test_t05_session_guard_aborts_all_streaming_types_on_revocation(
    change, mu_isolated_root, monkeypatch, tmp_path, media_type, path
):
    _setup_campus_auth(monkeypatch, tmp_path)
    identity.save_user("alice", "pw-123", role="user")
    uid, token = _issue_token_for("alice")

    app = FastAPI()

    @app.get(path)
    async def _stream(request: Request, _auth=Depends(auth_router.require_auth)):
        async def gen():
            yield b"chunk-1\n"
            await asyncio.sleep(0.02)
            if change == "logout":
                from fastapi import Response

                assert await auth_router.logout(request, Response()) == {"ok": True}
            else:
                assert identity.set_disabled("alice", True)
            await asyncio.sleep(0.02)
            yield b"chunk-2-secret-after-revoke\n"

        headers = {"Content-Type": media_type} if media_type == "text/plain" else None
        return StreamingResponse(gen(), media_type=media_type, headers=headers)

    guarded = SessionGuard(app)
    received = bytearray()
    disconnected = asyncio.Event()

    async def run_asgi() -> None:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [
                (b"cookie", f"{auth_router._COOKIE_NAME}={token}".encode()),
                (b"origin", b"https://campus.test"),
            ],
        }

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                received.extend(message.get("body", b""))

        try:
            await guarded(scope, receive, send)
        finally:
            disconnected.set()

    asyncio.run(asyncio.wait_for(run_asgi(), timeout=10.0))
    assert b"chunk-1\n" in bytes(received)
    assert b"chunk-2-secret-after-revoke" not in bytes(received)


def test_t05_session_guard_aborts_websocket_after_revocation(mu_isolated_root, monkeypatch, tmp_path):
    _setup_campus_auth(monkeypatch, tmp_path)
    identity.save_user("bob", "pw-123", role="user")
    _uid, token = _issue_token_for("bob")

    app = FastAPI()

    @app.websocket("/ws/live")
    async def _ws(ws: WebSocket):
        ut = await auth_router.ws_require_auth(ws)
        if ut is auth_router.ws_auth_failed:
            return
        await ws.accept()
        try:
            msg1 = await ws.receive_text()
            await ws.send_text(f"echo:{msg1}")
            assert identity.set_password("bob", auth_service.hash_password("new-pw-456"))
            await ws.receive_text()
            await ws.send_text("should-never-reach")
        finally:
            auth_router.reset_current_user(ut)

    guarded = SessionGuard(app)
    with TestClient(guarded) as client:
        client.cookies.set(auth_router._COOKIE_NAME, token)
        with client.websocket_connect("/ws/live", headers={"origin": "https://campus.test"}) as ws:
            ws.send_text("hello")
            assert ws.receive_text() == "echo:hello"
            ws.send_text("after-reset")
            with pytest.raises(Exception):
                ws.receive_text()


@pytest.mark.asyncio
async def test_t05_partner_group_live_turn_stops_and_refuses_persist_on_revocation(
    mu_isolated_root, monkeypatch, tmp_path
):
    _setup_campus_auth(monkeypatch, tmp_path)
    uid = identity.save_user("carol", "pw-123", role="user")["id"]
    actor = job_identity(uid)

    store = PartnerGroupStore()
    mgr = PartnerGroupManager()
    mgr.store = store
    group = PartnerGroupConfig(
        group_id="g-t05",
        name="Study Group",
        member_ids=["p1", "p2"],
        discussion_mode="sequential",
        owner_id=uid,
    )

    with user_context(actor):
        store.save(group)
        entered = asyncio.Event()
        release = asyncio.Event()
        calls: list[str] = []

        async def fake_reply(**kwargs):
            calls.append(kwargs["partner_id"])
            if len(calls) == 1:
                entered.set()
                await release.wait()
            return SimpleNamespace(
                event_id="evt-1",
                turn_id=kwargs["turn_id"],
                session_key=kwargs["session_key"],
                role="partner",
                content="reply",
                author_id=kwargs["partner_id"],
                author_name=kwargs["partner_id"],
                created_at="2026-01-01T00:00:00Z",
                to_dict=lambda: {"event_id": "evt-1", "content": "reply"},
            )

        monkeypatch.setattr(mgr, "_require", lambda gid: group)
        monkeypatch.setattr(
            mgr,
            "_member_snapshot",
            lambda g: GroupMemberSnapshot(
                members=(
                    {"partner_id": "p1", "name": "P1", "description": ""},
                    {"partner_id": "p2", "name": "P2", "description": ""},
                ),
                configs={"p1": SimpleNamespace(name="P1"), "p2": SimpleNamespace(name="P2")},
                aliases={"p1": "p1", "p2": "p2"},
            ),
        )
        monkeypatch.setattr(mgr, "_run_partner_reply", fake_reply)

        live = mgr.start_live_turn(
            "g-t05",
            content="Discuss question",
            session_key="s1",
            mentions=["p1", "p2"],
        )
        await asyncio.wait_for(entered.wait(), timeout=5.0)
        assert identity.set_disabled("carol", True)
        release.set()
        try:
            await asyncio.wait_for(live.task, timeout=5.0)
        except asyncio.CancelledError:
            pass

        # Second partner speaker must not have executed; only user_message persisted.
        assert calls == ["p1"]
        assert any(f.get("type") in {"error", "cancelled"} for f in live.frames)
        transcript_items = GroupTranscriptStore(store.group_dir("g-t05")).messages("s1")
        assert all(item.role != "partner" for item in transcript_items)
        # Keep PartnerInvocationStore imported cleanly for sanity.
        assert PartnerInvocationStore(store.group_dir("g-t05")) is not None


@pytest.mark.asyncio
async def test_t05_capability_registry_and_plugin_worker_blocked_in_campus(
    mu_isolated_root, monkeypatch, tmp_path
):
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    called = []
    import deeptutor.runtime.registry.capability_registry as cap_reg

    monkeypatch.setattr(cap_reg, "load_entry_point_group", lambda *a, **k: called.append(a))
    reg = CapabilityRegistry()
    reg.load_plugins()
    assert called == []

    client = _WorkerClient(
        python_path=Path("python"),
        venv_path=tmp_path,
        module="dummy_plugin.worker",
        permissions={},
    )
    with pytest.raises(PluginRuntimeError, match="Campus extensions disabled"):
        client.request("ping")
    with pytest.raises(PluginRuntimeError, match="Campus extensions disabled"):
        await client.request_async("ping", {})
    with pytest.raises(PluginRuntimeError, match="Campus extensions disabled"):
        async for _ in client.stream("ping", {}):
            pass
