import asyncio
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest

from deeptutor.multi_user import identity, revocation
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.services.parsing.service import ParseService
from scripts.r2_documents import document


@pytest.fixture
def students(mu_isolated_root, monkeypatch):
    revocation.initialize()
    identity.save_user("admin", "fixture")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    return [job_identity(identity.save_user(name, "fixture", preset="learner")["id"])
            for name in ("alice", "bob")]


@pytest.mark.asyncio
async def test_documents(students, monkeypatch):
    from llama_index.core import Settings, VectorStoreIndex
    from llama_index.core.embeddings import MockEmbedding
    from deeptutor.knowledge.add_documents import remove_raw_document
    from deeptutor.multi_user.knowledge_access import current_kb_manager, resolve_kb_document_path
    from deeptutor.services.rag.index_versioning import legacy_storage_dir
    from deeptutor.services.rag.pipelines.llamaindex.document_loader import LlamaIndexDocumentLoader
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
    from deeptutor.tools.rag_tool import rag_search

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda self: None)
    monkeypatch.setattr(ParseService, "active_engine", lambda self: "text_only")
    shared = document("SAME_HASH", "docx")
    roots, markers, cached = {}, {}, {}
    parser = ParseService()
    for user, label in zip(students, "AB"):
        with user_context(user):
            marker = markers[user.id] = "USER_" + label + "_PRIVATE_R2"
            manager = current_kb_manager()
            kb = roots[user.id] = Path(manager.base_dir) / "same"
            raw = kb / "raw"
            raw.mkdir(parents=True)
            manager.register_knowledge_base("same", description="fixture")
            for ext in ("pdf", "docx", "png"):
                (raw / ("same." + ext)).write_bytes(document(marker, ext))
            with Image.open(raw / "same.png") as img:
                img.load()
                assert img.info["marker"] == marker and img.getextrema()[0] == (0, 255)
            duplicate = raw / "duplicate.docx"
            duplicate.write_bytes(shared)
            hit = await asyncio.to_thread(parser.parse, duplicate)
            assert "SAME_HASH" in hit.markdown and hit.workdir.is_relative_to(user.scope.root)
            assert parser.parse(duplicate).workdir == hit.workdir
            cached[user.id] = hit.workdir
            docs = await LlamaIndexDocumentLoader().load(
                [str(raw / "same.pdf"), str(raw / "same.docx")], kb_dir=kb)
            assert len(docs) >= 2 and all(marker in doc.text for doc in docs)
            index = VectorStoreIndex.from_documents(docs)
            index.storage_context.persist(persist_dir=str(legacy_storage_dir(kb)))

    assert len(set(cached.values())) == 2
    for actor, other in (students, students[::-1]):
        with user_context(actor):
            for ext in ("pdf", "docx", "png"):
                name = "same." + ext
                foreign = roots[other.id] / "raw" / name
                assert resolve_kb_document_path("same", str(foreign)) is None
                assert resolve_kb_document_path("same", name) == roots[actor.id] / "raw" / name
                with pytest.raises(ValueError):
                    parser.parse(foreign)
            results = await rag_search("private study", "same", provider="llamaindex", rewrite=False)
            assert markers[actor.id] in results["content"]
            assert markers[other.id] not in str(results)
            for ext in ("pdf", "docx"):
                remove_raw_document(roots[actor.id], roots[actor.id] / ("raw/same." + ext))
            after = await rag_search("private study", "same", provider="llamaindex", rewrite=False)
            assert markers[actor.id] not in str(after)
            remove_raw_document(roots[actor.id], roots[actor.id] / "raw/duplicate.docx")
            assert not cached[actor.id].exists()
            if actor == students[0]:
                assert cached[other.id].exists()


@pytest.mark.parametrize("revoke", [False, True])
def test_incomplete_parse(students, monkeypatch, revoke):
    from deeptutor.services.parsing.engines.text_only.engine import TextOnlyParser

    def interrupt(self, source, workdir, **kwargs):
        (workdir / "partial.md").write_text("private")
        if revoke:
            identity.set_disabled("alice", True)
        else:
            raise RuntimeError("fixture failure")

    monkeypatch.setattr(TextOnlyParser, "parse", interrupt)
    with user_context(students[0]):
        raw = students[0].scope.root / "source.docx"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(document("OWNER", "docx"))
        with pytest.raises(PermissionError if revoke else RuntimeError):
            ParseService().parse(raw, engine="text_only")
        assert not list(raw.parent.rglob("partial.md"))
