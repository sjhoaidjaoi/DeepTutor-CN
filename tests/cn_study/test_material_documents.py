"""Rebuild questions through the same parsed-page pipeline used by real uploads."""
from io import BytesIO
from zipfile import ZipFile

import pytest

from deeptutor.services.cn_study import course_files, material_test, sources
from deeptutor.services.cn_study.store import DoubtStore


def make_book(kind):
    lines = ["Entropy is a measure of uncertainty in a distribution.",
             "Variance is the expected squared deviation from the mean."]
    xml = '<doc xmlns:w="urn:w"><w:p><w:t>{}</w:t></w:p></doc>'
    if kind == "pdf":
        import pymupdf
        with pymupdf.open() as doc:
            for line in lines:
                doc.new_page().insert_text((30, 80), line)
            return doc.tobytes()
    if kind in ("txt", "md"):
        return "\n".join(lines).encode()
    data = BytesIO()
    with ZipFile(data, "w") as z:
        if kind == "docx":
            z.writestr("word/document.xml", xml.format(lines[0]))
        else:
            z.writestr("ppt/presentation.xml",
                       '<p xmlns:r="urn:r"><sldIdLst><sldId r:id="A"/><sldId r:id="B"/></sldIdLst></p>')
            z.writestr("ppt/_rels/presentation.xml.rels",
                       '<rels><r Type="ppt/slide" Id="A" Target="slides/slide1.xml"/>'
                       '<r Type="ppt/slide" Id="B" Target="slides/slide2.xml"/></rels>')
            for i, line in enumerate(lines, 1):
                z.writestr(f"ppt/slides/slide{i}.xml", xml.format(line))
    return data.getvalue()


@pytest.mark.parametrize("kind", ["pdf", "docx", "pptx", "txt", "md"])
def test_formats(flow, kind):
    course_files.upload(flow.store, flow.cid, 1, "lecture." + kind, make_book(kind))
    link = min(flow.store.catalog()[0]["links"], key=lambda row: row["page"])
    quiz = material_test.command(flow.store, flow.cid, "start", link["id"])
    terms = ["Entropy"] if kind == "docx" else ["Entropy", "Variance"]
    if kind in ("pdf", "pptx"):
        assert [q["page"] for q in quiz["questions"]] == [1, 2]
    assert len(quiz["questions"]) == len(terms)
    answer = material_test.command(flow.store, flow.cid, "submit", link["id"], quiz["revision"],
                                   answers=[dict(text=t, confidence=2) for t in terms])
    assert all(x["correct"] for x in answer["feedback"])
    assert answer["feedback"][0]["unit"] == ("页" if kind in ("pdf", "pptx") else "段")


def test_backup_recovery_resumes_questions(tmp_path, monkeypatch):
    from scripts.cn_study_recovery import snapshot, restore
    home = tmp_path/"source"
    kb = home/"data/knowledge_bases/DS"
    (kb/"raw").mkdir(parents=True)
    (kb.parent/"kb_config.json").write_text('{"knowledge_bases":{"DS":{"path":"DS"}}}', encoding="utf8")
    store = DoubtStore(home/"data/user", "local-admin", None, "")
    cid = store.course_change("", 0, "create", dict(course="概率", term="秋"))
    monkeypatch.setattr(course_files, "destination", lambda _: ("DS", kb/"raw"))
    monkeypatch.setattr(sources, "_directory", lambda _: kb)
    course_files.upload(store, cid, 1, "lecture.md", make_book("md"))
    book = store.catalog()[0]["links"][0]["id"]
    exam = material_test.command(store, cid, "start", book)
    grade = material_test.command(store, cid, "submit", book, exam["revision"],
                                  answers=[dict(text="wrong", confidence=2)]*2)
    bundle = tmp_path/"backup"
    digest = snapshot(home, bundle)
    dest = tmp_path/"restored"
    restore(bundle, dest, digest)
    kb = dest/"data/knowledge_bases/DS"
    restored = DoubtStore(dest/"data/user", "local-admin", None, "")
    result = material_test.command(restored, cid, "view", book)
    assert result["feedback"] == grade["feedback"]
    assert result["plan"] == grade["plan"]
    assert result["history"] == grade["history"]
