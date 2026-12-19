from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import subagents as subagents_router
from deeptutor.capabilities.handoff.capability import HandoffCapability, HandoffError
from deeptutor.capabilities.subagent.binding import connection_for_turn
from deeptutor.core.context import UnifiedContext
from deeptutor.multi_user.paths import user_context
from deeptutor.services.subagent import process as subagent_process
from deeptutor.services.subagent import registry as subagent_registry
from deeptutor.services.subagent import sessions as subagent_sessions
from tests.multi_user.test_r2_documents import students  # noqa: F401


def _student_and_admin(students_fixture):
    from deeptutor.multi_user import identity
    from deeptutor.multi_user.models import CurrentUser
    from deeptutor.multi_user.paths import scope_for_user

    student = students_fixture[0]
    identity.save_user("op_t01", "hash", role="admin")
    name, rec = next(
        (n, r) for n, r in identity.load_users().items() if n == "op_t01"
    )
    admin = CurrentUser(
        rec["id"], name, "admin", scope_for_user(rec["id"], is_admin=True), generation=rec["generation"]
    )
    return student, admin


def test_subagents_http_routes_return_403_in_campus_for_student_and_admin(students, monkeypatch):
    student, admin = _student_and_admin(students)
    app = FastAPI()
    app.include_router(subagents_router.router, prefix="/api/subagents")
    app.dependency_overrides[subagents_router.require_admin] = lambda: None

    calls = [
        ("GET", "/api/subagents/detect", None),
        ("GET", "/api/subagents/backends/options", None),
        ("POST", "/api/subagents/backends/codex/sync", None),
        ("GET", "/api/subagents/connections", None),
        ("POST", "/api/subagents/connections", {"name": "c1", "agent_kind": "claude_code", "cwd": ""}),
        ("DELETE", "/api/subagents/connections/c1", None),
        ("POST", "/api/subagents/connections/c1/message", {"message": "hi"}),
        ("GET", "/api/subagents/settings", None),
        ("PUT", "/api/subagents/settings", {"consult_budget": 1}),
    ]

    with TestClient(app) as client:
        for actor in (student, admin):
            with user_context(actor):
                for method, path, body in calls:
                    resp = client.request(method, path, json=body)
                    assert resp.status_code == 403, f"{actor.role} {method} {path} -> {resp.status_code}"
                    assert resp.json()["detail"] == "Campus extensions disabled"


@pytest.mark.asyncio
async def test_subagent_registry_process_and_sdk_blocked_without_spawning(students, monkeypatch):
    async def fail_spawn(*args, **kwargs):
        raise AssertionError("Subprocess must not be spawned in campus mode")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_spawn)

    with user_context(students[0]):
        assert await subagent_registry.detect_all() == []
        ok, detail = await subagent_process.probe_version(["python", "--version"])
        assert ok is False
        assert "campus" in detail.lower()

        backend = subagent_registry.get_backend("claude_code")
        assert backend is not None
        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await backend.consult("hello", cwd=None)

        with pytest.raises(PermissionError, match="disabled in campus mode"):
            async for _ in subagent_process.stream_process_lines([sys.executable, "-c", "print(1)"]):
                pass


@pytest.mark.asyncio
async def test_subagent_binding_handoff_and_session_restart_blocked_in_campus(
    students, monkeypatch, tmp_path
):
    from deeptutor.multi_user import knowledge_access

    fake_meta = {
        "name": "legacy-codex",
        "type": "subagent",
        "agent_kind": "codex",
        "cwd": "",
    }
    monkeypatch.setattr(
        knowledge_access,
        "resolve_kb_metadata",
        lambda ref: fake_meta if ref == "legacy-codex" else None,
    )
    monkeypatch.setattr(
        subagent_sessions,
        "_path",
        lambda: tmp_path / "subagent_sessions.json",
    )
    subagent_sessions.remember_session(
        subagent_sessions.session_key("chat-1", "legacy-codex"),
        "sess-persisted-123",
        kind="codex",
        cwd="",
    )

    with user_context(students[0]):
        ctx = UnifiedContext(user_message="hi", knowledge_bases=["legacy-codex"], session_id="chat-1")
        assert connection_for_turn(ctx) is None
        assert subagent_sessions.get_session(subagent_sessions.session_key("chat-1", "legacy-codex")) is None

        cap = HandoffCapability()
        with pytest.raises(HandoffError, match="disabled in campus mode"):
            await cap._subagent(ctx, SimpleNamespace(), "legacy-codex")


@pytest.mark.asyncio
async def test_personal_mode_sanitizes_host_secrets_from_child_env(monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_CAMPUS", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "secret-must-not-leak")
    monkeypatch.setenv("DEEPTUTOR_AUTH_SECRET", "super-secret-value")
    monkeypatch.setenv("SAFE_PERSONAL_FLAG", "kept-123")

    script = (
        "import json, os; "
        "print(json.dumps({k: os.environ.get(k) for k in "
        "['OPENAI_API_KEY', 'DEEPTUTOR_AUTH_SECRET', 'SAFE_PERSONAL_FLAG', 'EXPLICIT_ARG']}))"
    )
    rows = [
        item
        async for item in subagent_process.stream_process_lines(
            [sys.executable, "-c", script],
            env={"EXPLICIT_ARG": "allowed"},
        )
    ]
    stdout_lines = [line for ch, line in rows if ch == "stdout"]
    assert len(stdout_lines) == 1
    captured = json.loads(stdout_lines[0])
    assert captured["OPENAI_API_KEY"] is None
    assert captured["DEEPTUTOR_AUTH_SECRET"] is None
    assert captured["SAFE_PERSONAL_FLAG"] == "kept-123"
    assert captured["EXPLICIT_ARG"] == "allowed"
