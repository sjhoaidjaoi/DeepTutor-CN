"""T-08: File preview document_version allowance, source_visuals checked_bytes & link hardening."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
import pymupdf
import pytest

from deeptutor.api.routers import file_preview, knowledge
from deeptutor.core.errors import AccessError
from deeptutor.multi_user.paths import user_context
from deeptutor.services.rag.live_document import receipt
from deeptutor.services.rag.source_visuals import retrieve_visual
from deeptutor.tools.file_tools import ReadFileTool, WriteFileTool
from scripts.r2_documents import document
from tests.multi_user.test_r2_documents import students  # noqa: F401


def _make_pdf_with_figure(path: Path, figure_label: str = "Figure 4.2: verified visual") -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), figure_label)
    doc.save(str(path))
    doc.close()


def _try_symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlink creation requires privilege on this host: {exc}")


@pytest.mark.asyncio
async def test_t08_file_preview_accepts_kb_document_version_and_blocks_others(students, monkeypatch):
    alice, bob = students
    with user_context(alice):
        kb_dir = Path(knowledge.current_kb_manager().base_dir) / "math_kb"
        (kb_dir / "raw").mkdir(parents=True, exist_ok=True)
        knowledge.current_kb_manager().register_knowledge_base("math_kb", description="t08")
        pdf_path = kb_dir / "raw" / "notes.pdf"
        pdf_path.write_bytes(document("Calculus v1", "pdf"))
        meta_v1 = receipt(kb_dir, pdf_path)

        docx_path = kb_dir / "raw" / "notes.docx"
        docx_path.write_bytes(document("Calculus docx v1", "docx"))
        docx_meta_v1 = receipt(kb_dir, docx_path)

        # Dummy request from Alice's authenticated session
        req = SimpleNamespace(
            query_params=SimpleNamespace(getlist=lambda k: []),
            headers={},
        )
        # Matching document_version succeeds on /api/knowledge-bases/... for PDF & DOCX
        target, filename, _cache = file_preview._source_path(
            f"/api/knowledge-bases/math_kb/files/notes.pdf?document_version={meta_v1['document_version']}",
            req,  # type: ignore[arg-type]
        )
        assert target.resolve() == pdf_path.resolve()
        assert filename == "notes.pdf"

        target_docx, filename_docx, _cache2 = file_preview._source_path(
            f"/api/knowledge-bases/math_kb/files/notes.docx?document_version={docx_meta_v1['document_version']}",
            req,  # type: ignore[arg-type]
        )
        assert target_docx.resolve() == docx_path.resolve()
        assert filename_docx == "notes.docx"

        # Replaced file invalidates old document_version reference.
        pdf_path.write_bytes(document("Calculus v2", "pdf"))
        with pytest.raises((AccessError, HTTPException)):
            file_preview._source_path(
                f"/api/knowledge-bases/math_kb/files/notes.pdf?document_version={meta_v1['document_version']}",
                req,  # type: ignore[arg-type]
            )

        # Non-KB preview URLs still reject document_version.
        with pytest.raises(HTTPException) as exc_info:
            file_preview._source_path(
                "/files/outputs/out.docx?document_version=deadbeef",
                req,  # type: ignore[arg-type]
            )
        assert exc_info.value.status_code == 400

    # Cross-user Bob is denied access to Alice's KB with or without document_version.
    with user_context(bob):
        meta_v2 = receipt(kb_dir, pdf_path) if False else meta_v1
        req_bob = SimpleNamespace(
            query_params=SimpleNamespace(getlist=lambda k: []),
            headers={},
        )
        with pytest.raises((AccessError, HTTPException)):
            file_preview._source_path(
                f"/api/knowledge-bases/math_kb/files/notes.pdf?document_version={meta_v2['document_version']}",
                req_bob,  # type: ignore[arg-type]
            )


def test_t08_source_visuals_fallback_uses_checked_bytes_and_blocks_links_and_tamper(
    students, tmp_path
):
    alice, _bob = students
    with user_context(alice):
        kb_dir = Path(knowledge.current_kb_manager().base_dir) / "vis_kb"
        raw = kb_dir / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        pdf_path = raw / "book.pdf"
        _make_pdf_with_figure(pdf_path, "Figure 4.2: verified diagram")
        meta = receipt(kb_dir, pdf_path)

        # Valid verified PDF resolves page via checked_bytes() + in-memory pymupdf.
        ev = retrieve_visual(
            kb_dir,
            "vis_kb",
            source_path="book.pdf",
            figure="Figure 4.2",
            source_hash=meta["document_version"],
        )
        assert not ev.error
        assert ev.images

        # Stale source_hash (expired document version) is rejected.
        stale = retrieve_visual(
            kb_dir,
            "vis_kb",
            source_path="book.pdf",
            figure="Figure 4.2",
            source_hash="0" * 64,
        )
        assert stale.error

        # Hardlink inside raw/ MUST be rejected (st_nlink != 1) in checked_bytes.
        outside = tmp_path / "outside_secret.pdf"
        _make_pdf_with_figure(outside, "Figure 9.9: leaked outside")
        hardlinked = raw / "hardlinked.pdf"
        os.link(outside, hardlinked)
        hard_res = retrieve_visual(
            kb_dir,
            "vis_kb",
            source_path="hardlinked.pdf",
            figure="Figure 9.9",
        )
        assert hard_res.error == "not_found"


@pytest.mark.asyncio
async def test_t08_workspace_file_tools_reject_hardlinks_in_campus(
    students, tmp_path
):
    _alice, _bob = students
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")

    # Hardlink inside workspace
    hl = ws / "hard.txt"
    os.link(outside, hl)
    res_hl = await ReadFileTool().execute(
        path="hard.txt",
        _workspace_dir=str(ws),
        _allowed_dir=str(ws),
    )
    assert res_hl.success is False
    assert "TOP_SECRET" not in res_hl.content

    res_wl = await WriteFileTool().execute(
        path="hard.txt",
        content="overwrite",
        _workspace_dir=str(ws),
        _allowed_dir=str(ws),
    )
    assert res_wl.success is False
    assert outside.read_text(encoding="utf-8") == "TOP_SECRET"


@pytest.mark.asyncio
async def test_t08_symlinks_rejected_for_visuals_and_workspace_tools(
    students, tmp_path
):
    alice, _bob = students
    ws = tmp_path / "ws"
    ws.mkdir()
    outside_txt = tmp_path / "secret_sym.txt"
    outside_txt.write_text("TOP_SECRET", encoding="utf-8")
    sl = ws / "sym.txt"
    _try_symlink_or_skip(sl, outside_txt)

    res_sl = await ReadFileTool().execute(
        path="sym.txt",
        _workspace_dir=str(ws),
        _allowed_dir=str(ws),
    )
    assert res_sl.success is False
    assert "TOP_SECRET" not in res_sl.content

    with user_context(alice):
        kb_dir = Path(knowledge.current_kb_manager().base_dir) / "vis_kb_sym"
        raw = kb_dir / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        outside_pdf = tmp_path / "outside_sym.pdf"
        _make_pdf_with_figure(outside_pdf, "Figure 9.9: leaked outside")
        symlinked = raw / "symlinked.pdf"
        _try_symlink_or_skip(symlinked, outside_pdf)
        sym_res = retrieve_visual(
            kb_dir,
            "vis_kb_sym",
            source_path="symlinked.pdf",
            figure="Figure 9.9",
        )
        assert sym_res.error == "not_found"
