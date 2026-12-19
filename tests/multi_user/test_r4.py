import asyncio
import shutil
from types import SimpleNamespace

import pytest

from deeptutor.api.routers import knowledge
from deeptutor.core.errors import AccessError
from deeptutor.multi_user.paths import user_context
from deeptutor.multi_user import identity
from deeptutor.services.rag.live_document import receipt, purge_retired
from deeptutor.services.rag.index_versioning import legacy_storage_dir
from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
from scripts.r2_documents import document
from .test_r2_documents import students
from .test_r3_documents import local, setup_kb, build, search


@pytest.mark.asyncio
async def test_retirement(local, monkeypatch):
    for actor in local:
        with user_context(actor):
            kb = setup_kb()
            if actor == local[0]:
                first = kb
            path = kb / "raw" / "course.pdf"
            path.write_bytes(document("private study " + actor.username, "pdf"))
            await build(kb, path)
            assert actor.username in (await search(kb, False))["content"]
    with user_context(local[1]):
        old = receipt(kb, path)
        with monkeypatch.context() as patch:
            def fail(*args, **kwargs):
                raise OSError("busy")
            patch.setattr(shutil, "rmtree", fail)
            knowledge._delete_kb("course")
        assert not kb.exists()
        ticket, = kb.parent.parent.glob(".retired-kb-*")
        assert (ticket / "raw" / path.name).is_file()
        with pytest.raises(AccessError, match="not found"):
            await knowledge.serve_kb_raw_file("course", path.name, old["document_version"])
    with user_context(local[0]):
        with pytest.raises(PermissionError):
            purge_retired(ticket)
        assert "alice" in (await search(first, False))["content"]
    with user_context(local[1]):
        purge_retired(ticket)
        purge_retired(ticket)
        assert not ticket.exists()


@pytest.mark.asyncio
async def test_index_delete(local, monkeypatch):
    from deeptutor.services.rag.pipelines.llamaindex import storage
    from deeptutor.knowledge.add_documents import remove_raw_document

    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "course.pdf"
        path.write_bytes(document("private study", "pdf"))
        await build(kb, path)
        doc = SimpleNamespace(metadata=dict(receipt(kb, path), file_path=str(path)))
        store = legacy_storage_dir(kb)
        original = storage.verify_persisted_index
        def race(folder):
            original(folder)
            remove_raw_document(kb, path)
        monkeypatch.setattr(storage, "verify_persisted_index", race)
        with pytest.raises((OSError, ValueError, PermissionError)):
            await LlamaIndexPipeline()._publish_verified(kb, store, None, [doc])
        assert not (store / "meta.json").exists()
        assert not (await search(kb, False))["sources"]


@pytest.mark.asyncio
async def test_closed_extensions(students):
    from deeptutor.plugins import runtime
    from deeptutor.runtime.registry.tool_registry import ToolRegistry
    from deeptutor.partners.channels.manager import ChannelManager

    with user_context(students[0]):
        assert not runtime.runtime_plugin_records(object())
        assert not runtime.entry_point_can_load(object(), "tools")
        with pytest.raises(runtime.PluginRuntimeError):
            runtime._run_worker([], input="", env={}, cwd=None)
        await ChannelManager._start_channel(None, "configured", object())
        for name in ("exec", "web_search", "mcp"):
            with pytest.raises(PermissionError):
                await ToolRegistry().execute(name, enabled=True, is_admin=True)


@pytest.mark.asyncio
async def test_cache_commit(students):
    from deeptutor.services.singleflight_cache import AsyncSingleFlightTTLCache

    with user_context(students[0]):
        cache = AsyncSingleFlightTTLCache(ttl_seconds=60, limit=4, value_timestamp=lambda _: 0)
        async def produce():
            await asyncio.sleep(0)
            return "late"
        def decide(value):
            identity.set_password("alice", "replacement")
            return True
        with pytest.raises(PermissionError):
            await cache.get_or_create("key", produce, cache_when=decide)
        assert not cache.values


def test_direct_api(students):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from deeptutor.api.routers import plugins, mcp_settings, space_cli_apps, space_mcp

    app = FastAPI()
    for prefix, module in (("/plugins", plugins), ("/mcp", mcp_settings),
                           ("/cli", space_cli_apps), ("/space", space_mcp)):
        app.include_router(module.router, prefix=prefix)
    with user_context(students[0]), TestClient(app) as client:
        for prefix, module in (("/plugins", plugins), ("/mcp", mcp_settings),
                               ("/cli", space_cli_apps), ("/space", space_mcp)):
            route = next(r for r in module.router.routes if "{" not in r.path)
            response = client.request(sorted(route.methods)[0], prefix + route.path,
                                      params={"enabled": "true", "is_admin": "true"})
            assert response.status_code == 403, response.text
            assert response.json()["detail"] == "Campus extensions disabled"


@pytest.mark.asyncio
async def test_vector_maintenance(local, monkeypatch):
    import json
    from deeptutor.services import file_io
    from deeptutor.services.rag.live_document import compact_vectors_offline
    from deeptutor.knowledge.add_documents import remove_raw_document

    for actor in local:
        with user_context(actor):
            kb = setup_kb()
            path = kb / "raw" / "course.pdf"
            path.write_bytes(document("private study " + actor.username, "pdf"))
            await build(kb, path)
            target = legacy_storage_dir(kb) / "default__vector_store.json"
            assert json.loads(target.read_bytes())["embedding_dict"]
            if actor == local[0]:
                first = kb
                continue
            remove_raw_document(kb, path)
            with monkeypatch.context() as patch:
                def fail(*args):
                    raise OSError("busy")
                patch.setattr(file_io, "atomic_write_json", fail)
                with pytest.raises(OSError, match="busy"):
                    compact_vectors_offline(kb)
            assert not (await search(kb, False))["sources"]
            assert compact_vectors_offline(kb) > 0
            assert not json.loads(target.read_bytes())["embedding_dict"]
            assert compact_vectors_offline(kb) == 0
            with pytest.raises((PermissionError, AccessError)):
                compact_vectors_offline(first)
    with user_context(local[0]):
        assert "alice" in (await search(first, False))["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("timing", ["queued", "running"])
async def test_partner_stream_rechecks(students, monkeypatch, timing):
    from deeptutor.api.routers import partners

    calls = []
    async def send(*args, **kwargs):
        calls.append("started")
        identity.set_password("alice", "new")
        return "private response"

    monkeypatch.setattr(partners, "can_use_partner", lambda _: True)
    monkeypatch.setattr(partners, "get_partner_manager", lambda: SimpleNamespace(send_message=send))
    with user_context(students[0]):
        stream = partners._partner_chat_stream(
            "local", partners.ChatMessageRequest(content="study"), students[0].id
        )
        assert "session" in await anext(stream)
        if timing == "queued":
            identity.set_disabled("alice", True)
            identity.set_disabled("alice", False)
        assert [event async for event in stream] == []
        assert calls == ([] if timing == "queued" else ["started"])
