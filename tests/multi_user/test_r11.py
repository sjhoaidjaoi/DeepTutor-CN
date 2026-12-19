"""Regression checks use real local identity records under a disposable home."""
import asyncio
from datetime import timedelta
import secrets

import pytest
from fastapi import HTTPException

from deeptutor.api.routers import auth as api
from deeptutor.multi_user import device_credentials as devices, identity, revocation
from deeptutor.services import auth


@pytest.fixture
def account(mu_isolated_root, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(api, "AUTH_ENABLED", True)
    identity.SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(auth.AUTH_SECRET)
    revocation.initialize()
    identity.save_user("operator", "fixture")
    return identity.save_user("alice", auth.hash_password("test-password"), preset="learner")


def access(token):
    return asyncio.run(api.require_auth("Bearer " + token, None))


@pytest.mark.parametrize("change", ["disable", "password", "role", "delete"])
def test_stale_sessions(account, change):
    token = auth.create_token("alice")
    assert access(token).user_id == account["id"]
    _, code, pin = devices.issue_device_credential(
        user_id=account["id"], device_name="test", daily_limit_minutes=60,
        expires_at=devices.utc_now() + timedelta(days=1),
    )
    session = auth.authenticate_device(code, pin)
    assert session
    device_token = auth.create_token("alice", "user", account["id"],
                                     session.device_credential_id, session.device_session_nonce)
    assert access(device_token).user_id == account["id"]
    if change == "disable":
        data = identity.load_users()
        for value in (True, False):
            data["alice"]["disabled"] = value
            identity._write_users(data)
    elif change == "password":
        identity.set_password("alice", auth.hash_password("another-password"))
    elif change == "role":
        identity.set_role("alice", "admin")
        identity.set_role("alice", "user")
    else:
        assert identity.delete_user("alice")
        fresh = identity.save_user("alice", "fixture", preset="learner")
        assert fresh["id"] != account["id"]
    for stale in (token, device_token):
        assert auth.decode_token(stale) is None
        with pytest.raises(HTTPException) as error:
            access(stale)
        assert error.value.status_code == 401
    assert auth.authenticate_device(code, pin) is None
    assert access(auth.create_token("alice")).username == "alice"


def test_online_backup_with_pending_wal(account, mu_isolated_root):
    import sqlite3
    from contextlib import closing
    from scripts.campus_backup import build_backup
    from scripts.campus_restore import restore

    identity.SECRET_FILE.write_text(auth.AUTH_SECRET)
    data = mu_isolated_root / "data"
    db = data / "users" / account["id"] / "history.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE messages (value text)")
        writer.execute("INSERT INTO messages VALUES ('committed')")
        writer.commit()
        assert db.with_name(db.name + "-wal").stat().st_size > 0
        archive = build_backup(data, mu_isolated_root / "out")
        writer.execute("DELETE FROM messages")
        writer.commit()
    assert restore(archive, data, True) == 0
    with closing(sqlite3.connect(db)) as reader:
        assert reader.execute("SELECT * FROM messages").fetchall() == [("committed",)]


@pytest.mark.parametrize("old_full", [False, True])
def test_restore_preserves_authority(account, mu_isolated_root, old_full):
    import hashlib
    import tarfile
    from scripts.campus_backup import build_backup
    from scripts.campus_restore import restore

    data = mu_isolated_root / "data"
    identity.SECRET_FILE.write_text(auth.AUTH_SECRET)
    old = auth.create_token("alice")
    _, code, pin = devices.issue_device_credential(
        user_id=account["id"], device_name="test", daily_limit_minutes=60,
        expires_at=devices.utc_now() + timedelta(days=1),
    )
    assert auth.authenticate_device(code, pin)
    private = data / "users" / account["id"]
    private.mkdir(parents=True)
    (private / "history").write_text("private")
    revocation.revoke("prior", user_id="archived")
    if old_full:
        archive = mu_isolated_root / "full.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(data, arcname="data")
        archive.with_suffix(".tar.gz.sha256").write_text(hashlib.sha256(archive.read_bytes()).hexdigest())
    else:
        archive = build_backup(data, mu_isolated_root / "out")
    assert identity.delete_user("alice")
    revocation.revoke("prior", user_id="recent")
    assert restore(archive, data, True) == 0
    assert identity.get_user("alice") is None
    assert auth.authenticate_device(code, pin) is None
    assert revocation.is_revoked("prior", "recent") and revocation.is_revoked("prior", "archived")
    with pytest.raises(HTTPException):
        access(old)
    new = identity.save_user("alice", "fixture")
    assert new["id"] != account["id"]
    assert not (data / "users" / new["id"] / "history").exists()
    assert restore(archive, data, True) == 0
    assert access(auth.create_token("alice")).user_id == new["id"]
    assert auth.authenticate_device(code, pin) is None
    with pytest.raises(HTTPException):
        access(old)
    revocation.revoked_file().unlink()
    with pytest.raises(SystemExit, match="revocation"):
        restore(archive, data, True)


@pytest.mark.asyncio
async def test_task_results_and_revocation(account, monkeypatch):
    from deeptutor.api.routers.knowledge import stream_task_logs
    from deeptutor.api.utils.task_id_manager import TaskIDManager
    from deeptutor.api.utils.task_log_stream import get_task_stream_manager
    from deeptutor.api.utils.progress_broadcaster import ProgressBroadcaster
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.multi_user.paths import user_context
    from deeptutor.runtime.registry.capability_registry import CapabilityRegistry
    from deeptutor.runtime.registry.tool_registry import ToolRegistry
    from deeptutor.services.memory.consolidator.runs import get_run_manager
    from unittest.mock import AsyncMock

    identity.save_user("bob", "fixture")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    users = [user_from_token_payload(await api.require_auth("Bearer " + auth.create_token(name), None)) for name in ("alice", "bob")]
    events = ProgressBroadcaster.get_instance()
    ws = AsyncMock()
    started = asyncio.Event()

    async def run(emit):
        await emit({"message": "private"})
        started.set()
        await asyncio.sleep(20)

    with user_context(users[0]):
        task_id = TaskIDManager.get_instance().generate_task_id("upload", "same")
        get_task_stream_manager().emit_complete(task_id, "private")
        assert (await stream_task_logs(task_id)).status_code == 200
        await events.connect("same", ws)
        job = await get_run_manager().start(layer="L2", key="chat", mode="update", runner=run)
        await asyncio.wait_for(started.wait(), 5)
        assert get_run_manager().get(job.id) is job
    with user_context(users[1]):
        assert get_run_manager().get(job.id) is None
        assert not await get_run_manager().cancel(job.id)
        with pytest.raises(KeyError):
            await get_run_manager().undo_last(job.id)
        assert not TaskIDManager.get_instance().get_task_metadata(task_id)
        assert TaskIDManager.get_instance().generate_task_id("upload", "same") != task_id
        with pytest.raises(HTTPException) as error:
            await stream_task_logs(task_id)
        assert error.value.status_code == 404
        assert not get_task_stream_manager().subscribe(task_id)[1]
        await events.broadcast("same", {"marker": "bob"})
        ws.send_json.assert_not_called()
    with user_context(users[0]):
        await events.broadcast("same", {"marker": "alice"})
        ws.send_json.assert_awaited_once()
        await events.disconnect("same", ws)
        identity.set_password("alice", "reset")
        await asyncio.wait_for(asyncio.shield(job._task), 5)
        assert job.status == "cancelled"
        with pytest.raises(PermissionError):
            CapabilityRegistry().get("chat")
        with pytest.raises(PermissionError):
            await ToolRegistry().execute("rag", query="private", kb_name="same")
    identity.set_role("bob", "admin")
    with user_context(user_from_token_payload(await api.require_auth("Bearer " + auth.create_token("bob", "admin"), None))):
        identity.set_role("bob", "user")
        with pytest.raises(PermissionError):
            await ToolRegistry().execute("exec")


@pytest.mark.asyncio
async def test_vectors_tools_and_citations(account, monkeypatch):
    from llama_index.core import VectorStoreIndex, Settings
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.schema import TextNode
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.multi_user.paths import user_context
    from deeptutor.multi_user.knowledge_access import current_kb_manager, resolve_kb_document_path
    from deeptutor.services.rag.index_versioning import legacy_storage_dir
    from deeptutor.services.rag.linked_kb import assert_path_allowed
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
    from deeptutor.services.rag.service import RAGService
    from deeptutor.tools.builtin import RAGTool
    from deeptutor.tools.rag_tool import rag_search
    from pathlib import Path

    identity.save_user("bob", "fixture")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda self: None)
    users = [user_from_token_payload(await api.require_auth("Bearer " + auth.create_token(name), None)) for name in ("alice", "bob")]
    roots = {}
    for user in users:
        with user_context(user):
            manager = current_kb_manager()
            roots[user.id] = Path(manager.base_dir)
            kb = roots[user.id] / "same"
            (kb / "raw").mkdir(parents=True)
            (kb / "raw" / "notes.txt").write_text(user.username)
            manager.register_knowledge_base("same", description="test")
            from deeptutor.services.rag.live_document import receipt

            source = kb / "raw" / "notes.txt"
            index = VectorStoreIndex([
                TextNode(text=user.username + " private study",
                         metadata=dict(file_path=str(source), **receipt(kb, source))),
                TextNode(text="unverified legacy text"),
            ])
            index.storage_context.persist(persist_dir=str(legacy_storage_dir(kb)))

    for user, other in (users, users[::-1]):
        with user_context(user):
            foreign = roots[other.id]
            doc = resolve_kb_document_path("same", "notes.txt")
            assert doc.read_text() == user.username
            assert resolve_kb_document_path("same", str(foreign / "same/raw/notes.txt")) is None
            with pytest.raises(ValueError):
                assert_path_allowed(str(foreign))
            result = await rag_search("private study", "same", provider="llamaindex", rewrite=False)
            assert "unverified legacy text" not in str(result)
            assert user.username in result["content"] and other.username not in str(result)
            with pytest.raises((ValueError, PermissionError)):
                await RAGService(str(foreign)).search("private", "same")
            denied = await RAGTool().execute(query="study", kb_name="same", kb_base_dir=str(foreign))
            assert not denied.success and other.username not in denied.content


@pytest.mark.asyncio
async def test_turn_owner_and_live_cancellation(account, monkeypatch):
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.session import get_session_store, TurnRuntimeManager

    started = asyncio.Event()
    stopped = asyncio.Event()

    class OfflineEngine:
        async def execute(self, context):
            started.set()
            try:
                await asyncio.sleep(60)
                yield None
            finally:
                stopped.set()

    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    owner = user_from_token_payload(await api.require_auth(
        "Bearer " + auth.create_token("operator", "admin"), None))
    other = user_from_token_payload(await api.require_auth(
        "Bearer " + auth.create_token("alice"), None))
    with user_context(owner):
        store = get_session_store()
        runtime = TurnRuntimeManager(store, turn_engine=OfflineEngine())
        session, turn = await runtime.start_turn({
            "type": "start_turn", "content": "offline cancellation test",
            "client_submission_id": "r11-offline", "language": "en",
        })
        try:
            await asyncio.wait_for(started.wait(), 15)
            with user_context(other):
                assert await get_session_store().get_session(session["id"]) is None
                assert await get_session_store().get_turn(turn["id"]) is None
                with pytest.raises(PermissionError):
                    await runtime.cancel_turn(turn["id"])
                with pytest.raises(PermissionError):
                    await anext(runtime.subscribe_turn(turn["id"]))
            identity.set_disabled("operator", True)
            await asyncio.wait_for(stopped.wait(), 5)
            for _ in range(100):
                if (await store.get_turn(turn["id"]))["status"] == "cancelled":
                    break
                await asyncio.sleep(0.05)
            assert (await store.get_turn(turn["id"]))["status"] == "cancelled"
        finally:
            await runtime.close()


@pytest.mark.asyncio
async def test_persistent_jobs_reauthorize(account, monkeypatch, tmp_path):
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.cron.executor import execute_job
    from deeptutor.services.cron.service import CronOwner, CronSchedule, CronService
    from deeptutor.services.web_source.scheduler import WebSourceSyncScheduler

    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    actor = user_from_token_payload(await api.require_auth("Bearer " + auth.create_token("alice"), None))
    path = tmp_path / "cron.db"
    service = CronService(path)
    schedule = CronSchedule(kind="every", every_seconds=3600)
    with user_context(actor):
        with pytest.raises(PermissionError):
            service.add_job(name="wrong", message="wrong", schedule=schedule,
                            owner=CronOwner(kind="chat", user_id="other"))
        job = service.add_job(name="test", message="test", schedule=schedule,
                              owner=CronOwner(kind="chat", user_id=actor.id, is_admin=False))
    loaded = CronService(path).get_job(job.id)
    assert loaded.owner.user_id == actor.id and loaded.owner.generation == actor.generation
    identity.set_disabled("alice", True)
    assert (await execute_job(loaded))[0] == "skipped"
    with pytest.raises(PermissionError):
        WebSourceSyncScheduler()._manager_for_owner(actor.id)
    identity.set_disabled("alice", False)
    assert (await execute_job(loaded)) == ("skipped", "owner authorization changed")


def test_migration_and_external_suspension(mu_isolated_root, monkeypatch):
    import json
    from jose import jwt

    # This fixture predates generation and the campus checkpoint. A sealed
    # campus store must instead reject external edits (test_r2_recovery).
    monkeypatch.setattr(auth, "AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(api, "AUTH_ENABLED", True)
    identity.save_user("operator", "fixture")
    account = identity.save_user("alice", auth.hash_password("test-password"), preset="learner")
    path = identity.USERS_FILE
    users = json.loads(path.read_text())
    del users["alice"]["generation"]
    path.write_text(json.dumps(users))
    assert auth.authenticate("alice", "test-password").user_id == account["id"]
    token = auth.create_token("alice")
    assert access(token).user_id == account["id"]
    claims = jwt.decode(token, auth.AUTH_SECRET, algorithms=["HS256"])
    del claims["gen"]
    assert auth.decode_token(jwt.encode(claims, auth.AUTH_SECRET, algorithm="HS256")) is None
    for flag in (True, False):
        users = json.loads(path.read_text())
        users["alice"]["disabled"] = flag
        path.write_text(json.dumps(users))
        assert auth.decode_token(token) is None
    assert auth.authenticate("alice", "test-password").user_id == account["id"]


def test_pre_reset_handoff_is_not_a_refresh_token(account, monkeypatch, tmp_path):
    from tests.api.test_session_handoff import _handoff_client

    client, _ = _handoff_client(tmp_path, monkeypatch)
    private = {"x-deeptutor-frontend-host": "private.example:8443",
               "Authorization": "Bearer " + auth.create_token("alice")}
    public = {"x-deeptutor-frontend-host": "app.example"}
    path = "/api/auth/session-handoff"
    created = client.post(path, headers=private, json={"public_origin": "https://app.example"})
    assert created.status_code == 200
    exchange = client.post(path + "/exchange", headers=public, json={"code": created.json()["code"]})
    assert exchange.status_code == 200
    identity.set_password("alice", "changed")
    failed = client.post(path + "/complete", headers=public, json={"ticket": exchange.json()["ticket"]})
    assert failed.status_code == 400
    assert "set-cookie" not in failed.headers


@pytest.mark.asyncio
async def test_same_caption_request_stays_private(account, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.llm import image_caption_cache as cache
    from deeptutor.services.llm.config import LLMConfig

    identity.save_user("bob", "fixture")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    # Even if the deployment uses a common parse cache root.
    monkeypatch.setattr(cache, "get_path_service", lambda: SimpleNamespace(
        get_parse_cache_root=lambda: tmp_path))
    client = SimpleNamespace(config=LLMConfig(model="offline", api_key="fixture"),
                             complete=AsyncMock(side_effect=["first", "second", "fresh"]))

    async def read(name):
        payload = await api.require_auth("Bearer " + auth.create_token(name), None)
        with user_context(user_from_token_payload(payload)):
            return await cache.complete_image_caption(
                client, "caption", system_prompt="offline", image_data="AA==",
                image_mime_type="image/png", image_filename="same.png")

    assert await read("alice") == "first"
    assert await read("bob") == "second"
    assert await read("alice") == "first"
    assert await read("bob") == "second"
    identity.set_password("alice", "new")
    assert await read("alice") == "fresh"
    assert client.complete.await_count == 3
