"""Offline F1 acceptance, synthetic data only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import secrets
import subprocess
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth
from deeptutor.core.context import UnifiedContext
from deeptutor.core.errors import AccessError
from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user import identity, revocation, session_revocation as sessions
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.runtime.orchestrator import ChatOrchestrator
from deeptutor.services import auth as service
from deeptutor.services.session import TurnRuntimeManager, get_session_store
from deeptutor.tools import file_tools
from scripts import campus_backup, campus_restore
from tests.multi_user.test_v01_t10_deploy_and_backup import _seed_sqlite, _read_sqlite


@pytest.fixture
def home(mu_isolated_root, monkeypatch):
    identity.AUTH_DIR.mkdir(parents=True)
    secret = secrets.token_hex(32)
    identity.SECRET_FILE.write_text(secret)
    revocation.initialize()
    identity.save_user("operator", "fixture", role="admin")
    identity.save_user("alice", "fixture", role="user")
    identity.save_user("bob", "fixture", role="user")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setenv("CAMPUS_ORIGIN", "https://campus.test")
    monkeypatch.setattr(service, "AUTH_SECRET", secret)
    for m in (auth, service):
        monkeypatch.setattr(m, "AUTH_ENABLED", True)
        monkeypatch.setattr(m, "POCKETBASE_ENABLED", False)
    return mu_isolated_root


@pytest.mark.parametrize("error", [PermissionError, OSError])
def test_logout_storage_failure(home, monkeypatch, error):
    app = FastAPI()
    app.include_router(auth.router)

    def fail(*args):
        raise error("unavailable")

    monkeypatch.setattr(sessions, "publish", fail)
    with TestClient(app) as client:
        client.cookies.set(auth._COOKIE_NAME, service.create_token("alice", "user"))
        response = client.post("/logout")
        assert response.status_code == 503
        assert "set-cookie" not in response.headers
        assert response.json().get("ok") is not True


@pytest.mark.parametrize("bad", [None, "{", "{}", "[]", '{"a":true}', '{"a":NaN}'])
def test_strict_ledger(home, bad):
    path = sessions.revoked_sessions_file()
    sessions.revoke_session("device")
    if bad is None:
        path.unlink()
    else:
        path.write_text(bad)
    with pytest.raises(AccessError):
        sessions.is_session_revoked("device")
    with pytest.raises(AccessError):
        sessions.revoke_session("other")
    assert not path.exists() if bad is None else path.read_text() == bad


@pytest.mark.parametrize("missing", [False, True])
def test_legacy_migration(home, missing):
    path = sessions.revoked_sessions_file()
    if missing:
        path.unlink()
    else:
        path.write_text('{"old":9999999999}')
    previous = identity.SECRET_FILE.read_bytes()
    sessions.migrate_offline(path.parent)
    revocation.verify_authority(path.parent)
    assert previous != identity.SECRET_FILE.read_bytes()
    assert sessions.is_session_revoked("old") == (not missing)
    with pytest.raises(ValueError):
        sessions.migrate_offline(path.parent)


def test_parallel_logout_and_reopen(home):
    keys = [f"device-{i}" for i in range(12)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(sessions.revoke_session, keys + keys))
    assert set(sessions.export_revoked_sessions()) == set(keys)
    program = ("from pathlib import Path; import sys; "
               "from deeptutor.multi_user.session_revocation import read_sessions; "
               "assert set(read_sessions(Path(sys.argv[1]))) == set(sys.argv[2:])")
    subprocess.run([sys.executable, "-c", program, str(sessions.revoked_sessions_file()), *keys],
                   check=True, timeout=30)


def test_restore_live_policy_and_budget(home):
    data = home / "data"
    uid = identity.get_user("alice")["id"]
    removed = identity.save_user("old", "fixture")["id"]
    grant = data / "system/grants" / (uid + ".json")
    grant.parent.mkdir(parents=True, exist_ok=True)
    grant.write_text("granted")
    assert identity.set_role("bob", "teacher")
    ledgers = [data / x for x in ("system/model-budget.sqlite3", "user/model-budget.sqlite3",
                                  "user/usage.sqlite3", f"users/{uid}/user/usage.sqlite3")]
    for path in ledgers:
        _seed_sqlite(path, "kv", "12")
    archive = campus_backup.build_backup(data, home / "backup")
    grant.unlink()
    assert identity.set_role("bob", "user")
    assert identity.delete_user("old")
    assert identity.set_disabled("alice", True)
    sessions.revoke_session("device")
    bob = data / "users" / identity.get_user("bob")["id"] / "new"
    bob.parent.mkdir(parents=True, exist_ok=True)
    bob.write_text("unchanged")
    for path in ledgers:
        _seed_sqlite(path, "kv", "42")
    assert campus_restore.restore(archive, data, True) == 0
    assert revocation.is_revoked("old", removed) and not identity.get_user("old")
    assert identity.get_user("alice")["disabled"]
    assert not grant.exists() and sessions.is_session_revoked("device")
    assert all(_read_sqlite(path, "kv") == "42" for path in ledgers)
    assert bob.read_text() == "unchanged"
    assert identity.get_user("bob")["role"] == "user"


@pytest.mark.asyncio
async def test_four_file_tools_closed_before_resolution(home, monkeypatch):
    scope = dict(_allowed_dir=str(home), _workspace_dir=str(home))
    tools = [file_tools.ReadFileTool(), file_tools.WriteFileTool(),
             file_tools.EditFileTool(), file_tools.ListDirTool()]
    with monkeypatch.context() as m:
        m.setattr(file_tools, "_resolve_workspace_path", lambda *_: pytest.fail("unexpected IO"))
        for tool in tools:
            result = await tool.execute(path="sample", **scope)
            assert not result.success and "disabled" in result.content
    monkeypatch.delenv("DEEPTUTOR_CAMPUS")
    assert (await tools[1].execute(path="sample", content="abc", **scope)).success
    assert (await tools[2].execute(path="sample", old_text="abc", new_text="xyz", **scope)).success
    assert "xyz" in (await tools[0].execute(path="sample", **scope)).content
    assert "sample" in (await tools[3].execute(path=".", **scope)).content


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["deep_solve", "mastery_path", "immersive_reading",
                                  "deep_research", "deep_question", "visualize", "audio_overview"])
async def test_pending_turn_denied(home, name):
    with user_context(job_identity(identity.get_user("alice")["id"])):
        context = UnifiedContext(user_message="fixture", active_capability=name,
                                 knowledge_bases=["personal"] if name == "deep_research" else [])
        events = [e async for e in ChatOrchestrator().handle(context)]
        assert any(e.type == StreamEventType.ERROR and "disabled" in e.content for e in events)
        runtime = TurnRuntimeManager(get_session_store())
        try:
            with pytest.raises(PermissionError, match="disabled"):
                await runtime.start_turn({"content": "fixture", "capability": name})
            assert not await runtime.has_live_executions()
        finally:
            await runtime.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name,prompt", [("chat", "Explain"), ("chat", "Plan"),
                                         ("chat", "Hello"), ("ask_questions", "Interview")])
async def test_logout_during_capability(home, monkeypatch, name, prompt):
    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
    from deeptutor.multi_user.execution import checkpoint

    actor = replace(job_identity(identity.get_user("alice")["id"]), session_id="first")
    from deeptutor.multi_user import grants, model_access

    profile = {"id": "local", "binding": "openai", "name": "Offline", "api_key": "fixture",
               "base_url": "http://127.0.0.1:1/v1", "api_format": "openai_chat",
               "models": [{"id": "mock", "model": "offline", "name": "Offline"}]}
    catalog = {"version": 1, "services": {"llm": {"profiles": [profile],
               "active_profile_id": "local", "active_model_id": "mock"}}}
    monkeypatch.setattr(model_access.ModelCatalogService, "load", lambda self: catalog)
    grants.save_grant(actor.id, {"models": {"llm": [{"profile_id": "local", "model_ids": ["mock"]}]}})
    other = replace(actor, session_id="second")
    entered, release = asyncio.Event(), asyncio.Event()

    async def offline(self, context, stream):
        checkpoint()
        assert context.user_message == prompt
        assert bool(context.metadata.get("ask_questions_mode")) == (name == "ask_questions")
        entered.set()
        await release.wait()
        checkpoint()
        await stream.content("late-result")

    monkeypatch.setattr(AgenticChatPipeline, "run", offline)
    with user_context(actor):
        store = get_session_store()
        runtime = TurnRuntimeManager(store)
        try:
            session, turn = await runtime.start_turn({"content": prompt, "capability": name})
            await asyncio.wait_for(entered.wait(), 10)
            task = runtime._executions[turn["id"]].task
            sessions.revoke_session("first")
            release.set()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 10)
            with pytest.raises(PermissionError):
                await runtime.start_turn({"content": "stale"})
            with user_context(other):
                assert (await store.get_turn(turn["id"]))["status"] == "cancelled"
                assert "late-result" not in str(await store.get_turn_events(turn["id"]))
                assert "late-result" not in str(await store.get_session(session["id"]))
        finally:
            await runtime.close()


def test_targeted_restore_isolates_existing_users(home):
    data = home / "data"
    a, b = (identity.get_user(name)["id"] for name in ("alice", "bob"))
    notes = [data / "users" / uid / "user/workspace/note.txt" for uid in (a, b)]
    for note in notes:
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("before")
    ledger = data / "users" / a / "user/usage.sqlite3"
    _seed_sqlite(ledger, "kv", "12")
    archive = campus_backup.build_backup(data, home / "copies")
    for note in notes:
        note.write_text("current")
    _seed_sqlite(ledger, "kv", "42")
    assert campus_restore.restore(archive, data, True, user_id=a) == 0
    assert [p.read_text() for p in notes] == ["before", "current"]
    assert _read_sqlite(ledger, "kv") == "42"
    assert identity.set_disabled("alice", True)
    with pytest.raises(SystemExit, match="not active"):
        campus_restore.restore(archive, data, True, user_id=a)


def test_session_read_error(home, monkeypatch):
    from pathlib import Path

    original = Path.read_text
    target = sessions.revoked_sessions_file()

    def read(path, *args, **kwargs):
        if path == target:
            raise PermissionError
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    with pytest.raises(AccessError):
        sessions.is_session_revoked("device")


def test_mounted_campus_candidates(home):
    from deeptutor.api.module_routes import mount_module_routes
    from deeptutor.api.router_loader import RouterLoader
    from starlette.websockets import WebSocketDisconnect

    app = FastAPI()
    mount_module_routes(app, RouterLoader(app, lazy=True))
    with TestClient(app) as client:
        for name in ("alice", "operator"):
            client.cookies.set(auth._COOKIE_NAME, service.create_token(name, identity.get_user(name)["role"]))
            for path in ("/api/calendar/calendars", "/api/task-board", "/api/partners",
                         "/api/partner-groups", "/api/mastery-paths/topics", "/api/reading/library/materials",
                         "/api/memory/overview", "/api/books/health", "/api/learning-journal",
                         "/api/question-notebook/practice/summary", "/api/personas",
                         "/api/dashboard/learning-index"):
                assert client.get(path).status_code == 403, path
            for path in ("/ws/questions/mimic", "/ws/questions/generate", "/ws/mastery-paths",
                         "/ws/books", "/ws/questions/judge"):
                with pytest.raises(WebSocketDisconnect) as exc:
                    with client.websocket_connect(path):
                        pytest.fail("pending campus route accepted")
                assert exc.value.code == 1008


@pytest.mark.asyncio
async def test_closed_tools_during_local_workspace_updates(home, monkeypatch):
    """A local writer publishes regular files while both actors see the same deny policy."""
    from threading import Barrier

    tools = [file_tools.ReadFileTool(), file_tools.WriteFileTool(),
             file_tools.EditFileTool(), file_tools.ListDirTool()]
    scope = dict(_workspace_dir=str(home), _allowed_dir=str(home))
    monkeypatch.setattr(file_tools, "_resolve_workspace_path", lambda *_: pytest.fail("unexpected IO"))
    sync = Barrier(2, timeout=10)
    folder = home / "draft"
    folder.mkdir()

    def publish():
        for i in range(8):
            sync.wait()
            temp = home / "tmp-note"
            temp.write_text(str(i))
            temp.replace(folder / "note")
            folder.rename(home / f"version-{i}")
            folder.mkdir()
            sync.wait()

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(publish)
        for i in range(8):
            name = ("alice", "bob")[i % 2]
            with user_context(job_identity(identity.get_user(name)["id"])):
                sync.wait()
                results = await asyncio.gather(*(tool.execute(path="draft/note", **scope) for tool in tools))
                sync.wait()
                assert all(not r.success and "disabled" in r.content for r in results)
                assert (home / f"version-{i}/note").read_text() == str(i)
        future.result()
