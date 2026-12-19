from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile

from deeptutor.core.errors import AccessError

from deeptutor.api.routers import knowledge
from deeptutor.knowledge.add_documents import remove_raw_document
from deeptutor.multi_user import identity, grants
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.knowledge_access import current_kb_manager
from deeptutor.multi_user.paths import user_context
from deeptutor.services.rag.index_versioning import legacy_storage_dir
from deeptutor.services.rag.live_document import receipt
from deeptutor.services.rag.pipelines.llamaindex.document_loader import LlamaIndexDocumentLoader
from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
from deeptutor.services.rag.service import RAGService
from deeptutor.services.rag.source_pages import SourceRef, resolve_source, SourcePageError
from scripts.r2_documents import document
from .test_r2_documents import students, ParseService


@pytest.fixture
def local(students, monkeypatch):
    from llama_index.core import Settings
    from llama_index.core.embeddings import MockEmbedding

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda self: None)
    monkeypatch.setattr(ParseService, "active_engine", lambda self: "text_only")
    return students


async def build(kb, source):
    from llama_index.core import VectorStoreIndex

    docs = await LlamaIndexDocumentLoader().load([str(source)], kb_dir=kb)
    assert docs
    index = VectorStoreIndex.from_documents(docs)
    index.storage_context.persist(persist_dir=str(legacy_storage_dir(kb)))


def setup_kb():
    manager = current_kb_manager()
    kb = Path(manager.base_dir) / "course"
    (kb / "raw").mkdir(parents=True)
    manager.register_knowledge_base("course", description="fixture")
    return kb


async def search(kb, preview):
    kwargs = {"retrieval_preview": "keyword"} if preview else {"rewrite": False}
    result = await RAGService(str(kb.parent), provider="llamaindex").search(
        "private study", "course", **kwargs)
    assert not result.get("error_type"), result
    if preview:
        assert result["preview"]["channels"]["keyword"] == "available"
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("ext", ["pdf", "docx"])
async def test_replay(local, ext):
    for actor in local:
        with user_context(actor):
            kb = setup_kb()
            path = kb / "raw" / ("same." + ext)
            original = document("private study FIRST", ext)
            def upload(data):
                names, files = knowledge._save_uploaded_files(
                    [UploadFile(file=BytesIO(data), filename=path.name)], kb / "raw")
                assert names == [path.name] and files == [str(path)]

            upload(original)
            await build(kb, path)
            old = receipt(kb, path)
            version = old["document_version"]
            if ext == "pdf":
                ref = SourceRef(kb_ref="course", document_key=path.name, page_index=0,
                                source_digest=old["source_digest"], document_version=version)
                assert resolve_source(ref) == path
                page = await knowledge.kb_source_page("course", path.name, 1,
                                                       old["source_digest"], "", version)
                assert page.body
                from deeptutor.services.rag.source_visuals import retrieve_visual

                evidence = retrieve_visual(kb, "course", source_path=path.name, page=1,
                                           source_hash=version)
                assert evidence.images and evidence.sources[0]["source_document_id"] == version
            response = await knowledge.serve_kb_raw_file("course", path.name, version)
            assert response.body == original
            for preview in (False, True):
                result = await search(kb, preview)
                assert "FIRST" in result["content"]
                assert result["sources"][0]["document_version"] == version
                from deeptutor.tools.builtin import _rag_sources

                citation = _rag_sources(result, query="private study", kb_name="course")[0]
                assert citation["source_document_id"] == version
                assert "document_version=" + version in citation["url"]
            upload(document("private study SECOND", ext))
            for preview in (False, True):
                assert not (await search(kb, preview))["sources"]
            assert (await knowledge.delete_kb_file("course", path.name))["status"] == "ok"
            for data in (None, original):
                if data:
                    upload(data)
                    assert receipt(kb, path)["document_version"] != version
                for preview in (False, True):
                    assert not (await search(kb, preview))["sources"]
                with pytest.raises(HTTPException):
                    await knowledge.serve_kb_raw_file("course", path.name, version)
                if ext == "pdf":
                    with pytest.raises(SourcePageError):
                        resolve_source(ref)
                    with pytest.raises(HTTPException):
                        await knowledge.kb_source_page("course", path.name, 1,
                                                       old["source_digest"], "", version)
            await build(kb, path)
            fresh = await search(kb, False)
            assert fresh["sources"][0]["document_version"] != version
            with pytest.raises(HTTPException):
                await knowledge.serve_kb_raw_file_text_preview("course", path.name, version)
            with pytest.raises(HTTPException):
                await knowledge.serve_kb_raw_file("course", path.name, version)
            if ext == "pdf":
                for expired in (version, old["source_digest"]):
                    assert not retrieve_visual(kb, "course", source_path=path.name, page=1,
                                               source_hash=expired).images
                with pytest.raises(SourcePageError):
                    resolve_source(ref)


@pytest.mark.asyncio
async def test_assigned(local):
    admin = job_identity(identity.load_users()["admin"]["id"])
    with user_context(admin):
        kb = setup_kb()
        path = kb / "raw" / "shared.docx"
        path.write_bytes(document("private study SHARED", "docx"))
        await build(kb, path)
        for actor in local:
            grant = grants.load_grant(actor.id)
            grant["knowledge_bases"] = [{"name": "course"}]
            grants.save_grant(actor.id, grant)
    for actor in local:
        with user_context(actor):
            assert "SHARED" in (await search(kb, False))["content"]
            with pytest.raises(AccessError):
                await knowledge.delete_kb_file("admin:kb:course", path.name)
            assert path.exists()
    with user_context(admin):
        remove_raw_document(kb, path)
    for actor in local:
        with user_context(actor):
            for preview in (False, True):
                assert not (await search(kb, preview))["sources"]


@pytest.mark.asyncio
async def test_revoked(local):
    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "revoked.docx"
        path.write_bytes(document("private study OWNER", "docx"))
        identity.set_disabled("alice", True)
        with pytest.raises(PermissionError):
            remove_raw_document(kb, path)
        assert path.exists()
        with pytest.raises(PermissionError):
            await build(kb, path)


@pytest.mark.asyncio
async def test_cold_restart(local, mu_isolated_root):
    import os
    import subprocess
    import sys

    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "restart.pdf"
        data = document("private study BEFORE", "pdf")
        path.write_bytes(data)
        await build(kb, path)
        assert "BEFORE" in (await search(kb, False))["content"]
        old = receipt(kb, path)
        remove_raw_document(kb, path)
        path.write_bytes(data)
        assert (kb / ".document-epochs" / old["document_id"]).exists()
    code = """
import asyncio, sys
from llama_index.core import Settings
from llama_index.core.embeddings import MockEmbedding
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
from deeptutor.services.rag.service import RAGService
from deeptutor.services.rag.live_document import receipt
from pathlib import Path
Settings.embed_model = MockEmbedding(embed_dim=4)
LlamaIndexPipeline._configure_settings = lambda self: None
async def run():
    with user_context(job_identity(sys.argv[1])):
        kb = Path(sys.argv[2])
        assert receipt(kb, kb / "raw/restart.pdf")["document_version"] != sys.argv[3]
        service = RAGService(str(kb.parent), provider="llamaindex")
        for options in ({"rewrite": False}, {"retrieval_preview": "keyword"}):
            result = await service.search("private study", "course", **options)
            assert not result.get("error_type") and not result.get("needs_reindex"), result
            assert not result["sources"] and "BEFORE" not in str(result)
asyncio.run(run())
"""
    subprocess.run([sys.executable, "-c", code, local[0].id, str(kb), old["document_version"]],
                   env=dict(os.environ, DEEPTUTOR_HOME=str(mu_isolated_root)), check=True, timeout=120)


@pytest.mark.asyncio
async def test_failed_unlink(local, monkeypatch):
    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "retry.docx"
        path.write_bytes(document("private study RETIRED", "docx"))
        await build(kb, path)
        unlink = Path.unlink

        def fail(target, *args, **kwargs):
            if target == path:
                raise PermissionError("locked")
            return unlink(target, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "unlink", fail)
            with pytest.raises(PermissionError, match="locked"):
                remove_raw_document(kb, path)
        assert path.exists()
        for preview in (False, True):
            assert not (await search(kb, preview))["sources"]
        with pytest.raises(HTTPException):
            await knowledge.serve_kb_raw_file("course", path.name)
        remove_raw_document(kb, path)
        assert not path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", [
    "graphrag", "lightrag", "lightrag-server", "pageindex", "pageindex-oss", "ima", "weknora", "kiwix",
])
async def test_no_unverified_search(local, provider):
    with user_context(local[0]):
        kb = setup_kb()
        service = RAGService(str(kb.parent), provider=provider)
        with pytest.raises(PermissionError, match="versioned"):
            await service.search("private study", "course")
        from importlib import import_module

        key = "pageindex" if provider == "pageindex-oss" else provider.replace("-", "_")
        module = import_module(f"deeptutor.services.rag.pipelines.{key}.pipeline")
        pipeline = next(cls for cls in vars(module).values()
                        if isinstance(cls, type) and cls.__module__ == module.__name__
                        and cls.__name__.endswith("Pipeline"))
        # No provider configuration or real client may be reached, even via direct dispatch.
        with pytest.raises(PermissionError, match="versioned"):
            if key == "pageindex":
                from types import SimpleNamespace
                pipeline.document_map(SimpleNamespace(kb_base_dir=str(kb.parent)), kb.name)
            else:
                await pipeline.search(None, "private study", kb.name)


def test_export_replay(local):
    from zipfile import ZipFile
    from deeptutor.services.workspace.data_migration import export_data, export_path, WorkspaceError

    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "export.docx"
        data = document("CURRENT", "docx")
        path.write_bytes(data)
        (kb / "docstore.json").write_text("retired vectors")
        operation = export_data("", ["knowledge_bases"])["id"]
        with ZipFile(export_path(operation)) as archive:
            assert archive.read("knowledge_bases/course/raw/export.docx") == data
            assert all("docstore" not in name for name in archive.namelist())
        with pytest.raises(WorkspaceError):
            export_data("", ["parse_cache"])
        remove_raw_document(kb, path)
        with pytest.raises(WorkspaceError):
            export_path(operation)
        path.write_bytes(data)
        with pytest.raises(WorkspaceError):
            export_path(operation)
    with user_context(local[1]), pytest.raises(WorkspaceError):
        export_path(operation)


def test_visual_replay(local):
    from types import SimpleNamespace
    from deeptutor.services.rag.visual_assets import collect_visual_assets, VisualAssetStore

    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "book.pdf"
        data = document("SOURCE", "pdf")
        path.write_bytes(data)
        assets = kb / "figures"
        assets.mkdir()
        (assets / "p.png").write_bytes(document("figure", "png"))
        parsed = SimpleNamespace(asset_dir=assets, blocks=[], markdown="", parser_signature="fixture",
                                 source_hash=receipt(kb, path)["source_digest"], engine="local")
        store = VisualAssetStore(kb)
        figures = collect_visual_assets(parsed, path, kb)
        store.publish(figures)
        old = figures[0].record["asset_id"]
        assert store.read(old)
        remove_raw_document(kb, path)
        path.write_bytes(data)
        fresh = collect_visual_assets(parsed, path, kb)
        store.publish(fresh)
        assert store.read(old) is None
        assert store.read(fresh[0].record["asset_id"])


@pytest.mark.asyncio
async def test_revoked_during_reindex(local, monkeypatch):
    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "interrupted.docx"
        path.write_bytes(document("private study START", "docx"))
        await build(kb, path)
        original = LlamaIndexDocumentLoader._parse_document

        def revoke_after_parse(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            identity.set_password("alice", "replacement")
            return result

        monkeypatch.setattr(LlamaIndexDocumentLoader, "_parse_document", revoke_after_parse)
        path.write_bytes(document("private study REPLACED", "docx"))
        with pytest.raises(PermissionError):
            await build(kb, path)
    with user_context(job_identity(local[0].id)):
        for preview in (False, True):
            assert not (await search(kb, preview))["sources"]


@pytest.mark.asyncio
async def test_preview_channels(local):
    import asyncio
    from deeptutor.services.rag.pipelines.llamaindex.storage import preview_retrieval

    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "channels.pdf"
        payload = document("private study EVIDENCE", "pdf")
        path.write_bytes(payload)
        await build(kb, path)
        store = legacy_storage_dir(kb)
        for replaced in (False, True):
            if replaced:
                remove_raw_document(kb, path)
                path.write_bytes(payload)
            for mode in ("keyword", "semantic", "hybrid"):
                hits, info = await asyncio.to_thread(
                    preview_retrieval, "private study", mode,
                    raw_root=kb / "raw", keyword_storage=store, vector_storage=store, top_k=5)
                for channel in ("keyword", "semantic"):
                    if mode in (channel, "hybrid"):
                        assert info["channels"][channel] == "available"
                if replaced:
                    assert not hits and not info["paths"]
                else:
                    assert hits and "EVIDENCE" in hits[0].node.text


def test_revoke_during_delete(local, monkeypatch):
    from deeptutor.services.rag import live_document

    with user_context(local[0]):
        kb = setup_kb()
        path = kb / "raw" / "delete.docx"
        path.write_bytes(document("REVOKE", "docx"))
        original = live_document.receipt

        def revoke_before_commit(*args, **kwargs):
            result = original(*args, **kwargs)
            identity.set_disabled("alice", True)
            return result

        monkeypatch.setattr(live_document, "receipt", revoke_before_commit)
        with pytest.raises(PermissionError):
            remove_raw_document(kb, path)
        assert path.exists() and not (kb / ".document-epochs").exists()
