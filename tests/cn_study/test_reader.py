import pytest
from deeptutor.services.cn_study import reader, material_test as mt
from deeptutor.services.cn_study.store import RevisionConflict
from tests.cn_study.test_material_selftest import setup_book, NOW, fill, BOOK


def test_reader_guards_and_mistakes(flow):
    call, book = setup_book(flow)
    def view(now=NOW):
        return reader.read(flow.store, flow.cid, book, clock=now)
    assert len(view()["points"]) == 3
    with pytest.raises(LookupError):
        reader.read(flow.store, flow.cid, book, 99)
    with pytest.raises(LookupError):
        reader.read(flow.store, flow.cid, "0"*32)
    attempt = call("start")
    with pytest.raises(RevisionConflict):
        view()
    call("submit", attempt, answers=[fill("边际成本"), fill("边际成本"), fill("固定成本")])
    assert view()["wrong"][0]["answer"] == "机会成本"
    with pytest.raises(RevisionConflict):
        view(NOW + mt.DAY)


def test_reader_questions(flow):
    _, book = setup_book(flow, BOOK + "\n1. 如何区分固定成本和边际成本？\n2. 如何区分固定成本和边际成本？")
    data = reader.read(flow.store, flow.cid, book)
    assert len(data["exercises"]) == 1 and data["unit"] == "段"
    assert data["image"] is None


def test_lecture_transfer_only_selected_course_upload(flow, monkeypatch):
    from base64 import b64decode
    call, book = setup_book(flow)
    monkeypatch.setattr(reader.sources, "libraries", lambda: {"kb": "other"})
    with pytest.raises(LookupError):
        reader.lecture_file(flow.store, flow.cid, book)
    monkeypatch.setattr(reader.sources, "libraries", lambda: {"kb": "CN-Study-" + flow.cid})
    copied = reader.lecture_file(flow.store, flow.cid, book)
    assert copied["name"] == "讲义.md"
    assert b64decode(copied["content"]).decode() == BOOK
    with pytest.raises(LookupError):
        reader.lecture_file(flow.store, "0" * 32, book)
    with pytest.raises(LookupError):
        reader.lecture_file(flow.store, flow.cid, "0" * 32)
    call("start")
    with pytest.raises(RevisionConflict):
        reader.lecture_file(flow.store, flow.cid, book)


def test_render():
    import pymupdf
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((20, 40), "Example")
        page.set_rotation(90)
        img, words = reader._pdf(pdf.tobytes(), 1)
        assert img.startswith("data:image/png;base64,")
        assert words[0][-1] == "Example"
        assert 0 < words[0][0] < words[0][2] <= 1

