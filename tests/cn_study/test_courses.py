from dataclasses import replace
import sqlite3
from uuid import uuid4
from zipfile import ZipFile

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import practice
from deeptutor.services.cn_study import sources
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict
from deeptutor.services.cn_study.training import DAY, TASKS, plan, run
from deeptutor.services.path_service import PathService


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "0")
    monkeypatch.setattr(practice, "get_path_service", lambda: PathService(tmp_path))
    root = tmp_path / "lecture"
    (root / "raw").mkdir(parents=True)
    with pymupdf.open() as pdf:
        for text in ["Introduction", "Search boundary"]:
            pdf.new_page().insert_text((10, 30), text)
        pdf.save(root / "raw" / "notes.pdf")
    monkeypatch.setattr(sources, "libraries", lambda: {"k": "lecture"})

    def directory(key):
        if key not in sources.libraries():
            raise LookupError
        return root

    monkeypatch.setattr(sources, "_directory", directory)
    app = FastAPI()
    app.include_router(practice.router)
    with TestClient(app, base_url="http://testserver/cn/v1/") as api:
        yield api


def create(client):
    data = {"action": "create", "course": "数据结构", "term": "2026"}
    cid = client.post("courses", json=data).json()["id"]
    assert client.post("courses", json=data).json()["id"] == cid
    return cid


def test_import_only_on_explicit_write_by_owner_and_term(client, tmp_path):
    for term in ("春", "秋", "秋"):
        client.post("doubts", json=dict(course="算法", term=term, question="?",
                                       request_id=str(uuid4()))).raise_for_status()
    path = PathService(tmp_path).get_user_root() / "cn_study.db"
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM courses")
        db.execute("INSERT INTO doubts SELECT 'other',id,'private',term,source,question,"
                   "resolved,revision,created_ms FROM doubts LIMIT 1")
    before = path.read_bytes()
    assert client.get("courses").json()["courses"] == []
    assert path.read_bytes() == before
    cmd = {"action": "import_doubts"}
    course_id = client.post("courses", json=cmd).json()["id"]
    client.post("courses", json=dict(action="archive", id=course_id, base_revision=1)).raise_for_status()
    assert client.post("courses", json=cmd).json()["id"] == ""
    courses = client.get("courses").json()["courses"]
    assert len(courses) == 2 and {c["term"] for c in courses} == {"春", "秋"}
    assert sum(c["archived"] for c in courses) == 1
    assert len(client.get("doubts").json()) == 3
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM courses WHERE owner='other'").fetchone()[0] == 0


def linked_course(client):
    cid = create(client)
    sel = dict(kb="k", filename="notes.pdf", page=2)
    sel["digest"] = client.post("page", json=sel).json()["digest"]
    client.post("courses", json=dict(id=cid, base_revision=1, action="annotate",
                                     question="边界", selection=sel)).raise_for_status()
    link = client.get("courses").json()["courses"][0]["links"][0]
    return cid, link


def test_c1_student_cannot_pick_sealed_or_approve_grade(client):
    url = f"courses/{create(client)}/training"
    start = dict(action="start", condition="pop", request_id=str(uuid4()))
    for injected in (dict(role="sealed"), dict(condition="pop.sealed"), dict(reviewed=True),
                     dict(now=0), dict(eligible=True), dict(grade="correct"), dict(action="approve")):
        assert client.post(url, json=start | injected).status_code == 422
    response = client.post(url, json=start).json()
    active = response["active"]
    assert active["role"] == "lesson" and not active["reviewed"]
    assert response["history"] == [] and not response["explanation"]
    assert not {"key", "steps", "solution", "answer", "submitted"} & active.keys()
    cmd = dict(action="explain", attempt_id=active["id"], request_id=str(uuid4()))
    assert client.post(url, json=cmd).status_code == 409
    other = client.post("courses", json=dict(action="create", course="物理")).json()["id"]
    assert client.post(f"courses/{other}/training", json=cmd).status_code == 404


def test_unrelated_plan_rechecks_prior_cited_support(client, monkeypatch):
    from deeptutor.services.cn_study import training
    monkeypatch.setattr(training, "REVIEWED_ITEMS", {("duplicates", 1)})
    cid, ref = linked_course(client)
    url = f"courses/{cid}/training"
    def send(action, **params):
        return client.post(url, json=dict(action=action, request_id=str(uuid4()), **params)).json()
    monkeypatch.setattr(training, "time_ns", lambda: 0)
    intro = send("start", condition="empty")["active"]
    send("submit", attempt_id=intro["id"], answer="0,hi=mid")
    monkeypatch.setattr(training, "time_ns", lambda: DAY * 1_000_000)
    delayed = send("start", condition="duplicates", goal="binary", citation_id=ref["id"])["active"]
    original = send("submit", attempt_id=delayed["id"], answer="3,hi=mid")
    assert original["status"]["duplicates"] == "verified_once"
    monkeypatch.setattr(sources, "libraries", lambda: {})
    plan = send("plan")
    assert plan["objectives"]["binary"]["support_ids"] == []
    assert plan["last"]["reason"] == "source_invalid" and not plan["last"]["citation_id"]
    assert plan["preview_id"] != original["preview_id"]


def test_training_scope_owner_and_course(client, monkeypatch):
    cid, ref = linked_course(client)
    url = f"courses/{cid}/training"
    cmd = dict(action="plan", goal="binary", citation_id=ref["id"], request_id=str(uuid4()))
    assert client.post(url, json=cmd | dict(goal="")).status_code == 422
    other = client.post("courses", json=dict(action="create", course="算法")).json()["id"]
    assert client.post(f"courses/{other}/training", json=cmd).status_code == 410
    preview = client.post(url, json=cmd).json()
    assert preview["plan"] == ["duplicates", "beyond", "empty"]
    assert preview["omissions"] == dict(pop="outside", mixed="outside", full="outside")
    assert client.post(url, json=cmd | dict(action="start", condition="pop")).status_code == 409
    assert client.post(url, json=cmd | dict(action="save", goal="stack",
                                            preview_id=preview["preview_id"])).status_code == 409
    user = replace(practice.get_current_user(), id="second")
    monkeypatch.setattr(practice, "get_current_user", lambda: user)
    assert client.get("courses").json()["courses"] == []
    assert client.get("doubts").json() == []
    assert client.post(url, json=cmd).status_code == 404
    assert client.post(f"courses/{create(client)}/training", json=cmd).status_code == 410


@pytest.mark.parametrize("event", ["changed", "revoked", "unlinked", "deleted"])
def test_source_loss_preserves_attempt_and_blocks_reuse(client, tmp_path, monkeypatch, event):
    cid, ref = linked_course(client)
    url = f"courses/{cid}/training"
    def post(action, **options):
        return client.post(url, json=dict(action=action, goal="binary", citation_id=ref["id"],
                                          request_id=str(uuid4())) | options)
    preview = post("plan").json()
    post("save", preview_id=preview["preview_id"]).raise_for_status()
    restored = post("resume", goal="", citation_id="").json()
    assert restored["prefs"]["citation_id"] == ref["id"] and restored["prefs"]["goal"] == "binary"
    active = post("start", condition="empty").json()["active"]
    assert active["citation_id"] == ref["id"] and active["goal"] == "binary"
    if event == "changed":
        (tmp_path / "lecture/raw/notes.pdf").write_bytes(b"changed")
    elif event == "revoked":
        monkeypatch.setattr(sources, "libraries", lambda: {})
    elif event == "unlinked":
        client.post("courses", json=dict(id=cid, action="unlink", base_revision=2,
                                         link_id=ref["id"])).raise_for_status()
    else:
        client.post("doubts/" + ref["doubt_id"], json=dict(action="delete", base_revision=1,
                                                           request_id=str(uuid4()))).raise_for_status()
    result = post("submit", attempt_id=active["id"], answer="0,hi=mid").json()
    assert result["last"]["correct"] and result["last"]["source_invalid"]
    assert result["last"]["reason"] == "source_invalid"
    assert result["evidence_counts"] == dict(passed=0, pending=0, practice=0, unavailable=1)
    assert not result["last"]["citation_id"] and result["plan"] == []
    resumed = post("resume", goal="", citation_id="").json()
    assert resumed["source_invalid"] and not resumed["plan"]
    for action in ("plan", "save", "start"):
        denied = post(action, condition="empty")
        assert denied.status_code == 410 and "notes.pdf" not in denied.text
    assert post("plan", citation_id="").json()["plan"]


def test_same_filename_second_library_cannot_replace_source(client, tmp_path, monkeypatch):
    (tmp_path / "other/raw").mkdir(parents=True)
    for folder in ("other", "lecture"):
        (tmp_path / folder / "raw/same.txt").write_text(folder, encoding="utf8")
    roots = {"k": "lecture", "other": "other"}
    monkeypatch.setattr(sources, "libraries", lambda: roots)
    monkeypatch.setattr(sources, "_directory", lambda key: tmp_path / roots[key])
    sel = dict(kb="k", filename="same.txt", page=1)
    source = client.post("page", json=sel).json()
    assert source["text"] == "lecture"
    assert client.post("page", json=sel | dict(kb="other")).json()["text"] == "other"
    assert client.post("page", json=sel | dict(kb="other", digest=source["digest"])).status_code == 422


def test_rename_archive_and_stale_write(client):
    cid = create(client)
    client.post("doubts", json={"course": "数据结构", "term": "2026", "question": "如何查找",
                                "request_id": str(uuid4())}).raise_for_status()
    edit = dict(id=cid, action="rename", base_revision=1, course="算法", term="秋")
    assert client.post("courses", json=edit).is_success
    assert client.post("courses", json=edit).status_code == 409
    assert client.get("doubts").json()[0]["course"] == "算法"
    for i, action in enumerate(("archive", "restore"), 2):
        assert client.post("courses", json=dict(id=cid, action=action, base_revision=i)).is_success
        row, = client.get("courses").json()["courses"]
        assert row["archived"] == (action == "archive")


def test_page_integrity_permission_and_link(client, tmp_path, monkeypatch):
    cid = create(client)
    sel = dict(kb="k", filename="notes.pdf", page=2)
    assert client.get("documents?kb=k").json() == ["notes.pdf"]
    page = client.post("page", json=sel).json()
    assert "Search boundary" in page["text"] and page["image"].startswith("data:image/")
    link = dict(id=cid, action="link", base_revision=1, selection=sel)
    assert client.post("courses", json=link).status_code == 422
    sel["digest"] = page["digest"]
    other = client.post("doubts", json={"course": "其他课", "question": "x",
                                        "request_id": str(uuid4())}).json()["id"]
    assert client.post("courses", json=link | {"doubt_id": other}).status_code == 404
    assert client.post("courses", json=link).is_success
    ref = client.get("courses").json()["courses"][0]["links"][0]
    assert ref["digest"] == page["digest"]
    (tmp_path / "lecture/raw/notes.pdf").write_bytes(b"changed")
    assert client.post("page", json=sel).status_code == 422
    monkeypatch.setattr(sources, "libraries", lambda: {})
    assert client.post("page", json=sel).status_code == 422
    hidden = client.get("courses").json()["courses"][0]["links"][0]
    assert hidden == {"id": ref["id"], "unavailable": True}
    client.post("courses", json=dict(id=cid, action="unlink", base_revision=2,
                                     link_id=ref["id"])).raise_for_status()


@pytest.mark.parametrize("filename,page", [("../notes.pdf", 1), ("notes.pdf", 3),
                                           ("notes.pdf", 0), ("C:/notes.pdf", 1)])
def test_invalid_selection(client, filename, page):
    assert client.post("page", json=dict(kb="k", filename=filename, page=page)).status_code == 422


def test_annotate_from_page_atomic_and_reverse_links(client, monkeypatch, tmp_path):
    cid = create(client)
    sel = dict(kb="k", filename="notes.pdf", page=2)
    digest = client.post("page", json=sel).json()["digest"]
    selection = sel | {"digest": digest}
    cmd = dict(id=cid, action="annotate", base_revision=1, selection=selection, question="为什么？")
    assert client.post("courses", json=cmd | {"question": " "}).status_code == 422
    assert client.post("courses", json=cmd).is_success
    assert client.post("courses", json=cmd).status_code == 409
    row, = client.get("doubts").json()
    link, = row["links"]
    assert link["doubt_id"] == row["id"] and link["digest"] == digest and row["source"] == ""
    (tmp_path / "lecture/raw/notes.pdf").write_bytes(b"new")
    assert client.post("courses", json=cmd | {"base_revision": 2}).status_code == 422
    monkeypatch.setattr(sources, "libraries", lambda: {})
    row, = client.get("doubts").json()
    assert row["links"] == [{"id": link["id"], "unavailable": True}]
    client.post("doubts/" + row["id"], json=dict(action="delete", base_revision=1,
                                                 request_id=str(uuid4()))).raise_for_status()
    course, = client.get("courses").json()["courses"]
    assert course["revision"] == 3 and course["links"] == []


def test_text_sections(client, tmp_path):
    (tmp_path / "lecture/raw/long.txt").write_text("a" * 3000 + "目标", encoding="utf8")
    row = client.post("page", json=dict(kb="k", filename="long.txt", page=2)).json()
    assert row["text"] == "目标" and row["count"] == 2


def test_training_hints_retry_and_answers(client):
    url = "courses/" + create(client) + "/training"
    start = dict(action="start", condition="pop", request_id=str(uuid4()))
    active = client.post(url, json=start).json()["active"]
    assert "key" not in active and not active["eligible"]
    aid = active["id"]
    client.post(url, json=dict(action="hint", attempt_id=aid, request_id=str(uuid4()))).raise_for_status()
    submit = dict(action="submit", answer="8,EMPTY", attempt_id=aid, request_id=str(uuid4()))
    for _ in range(2):
        out = client.post(url, json=submit).json()
        assert out["last"]["correct"] and out["last"]["helped"]
        assert out["status"]["pop"] == "needs_retest"
    assert client.post(url, json=submit | {"answer": "other"}).status_code == 409


@pytest.mark.parametrize("delay,eligible", [(DAY-1, False), (DAY, True), (DAY+1, True)])
def test_transfer_boundary_and_retraction(tmp_path, delay, eligible, monkeypatch):
    monkeypatch.setattr("deeptutor.services.cn_study.training.REVIEWED_ITEMS", {("full", 1)})
    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})
    payload = dict(action="start", condition="pop", minutes=15, focus=[], exclude=[],
                   request_id=str(uuid4()))
    active = run(store, cid, payload, now=0)["active"]
    run(store, cid, payload | dict(action="submit", attempt_id=active["id"], answer="8,EMPTY"), now=10)
    next_item = run(store, cid, payload | dict(condition="full", request_id=str(uuid4())), now=10+delay)["active"]
    assert next_item["eligible"] is eligible
    correct = next_item["item"]["ops"].split(", ")[1][5:-1]
    outcome = run(store, cid, payload | dict(action="submit", attempt_id=next_item["id"],
                                             answer=correct), now=11+delay)
    assert outcome["status"]["full"] == ("verified_once" if eligible else "needs_retest")
    assert outcome["evidence_counts"]["passed"] == int(eligible)
    assert outcome["last"]["reason"] == ("independent" if eligible else "too_soon")
    revised = run(store, cid, payload | dict(action="report", attempt_id=next_item["id"]), now=12+delay)
    assert revised["status"]["full"] == "needs_retest"
    assert revised["last"]["reason"] == "assisted"
    assert revised["evidence_counts"] == dict(passed=0, pending=0, practice=2, unavailable=0)
    with pytest.raises(LookupError):
        run(DoubtStore(tmp_path, "u", "new", ""), cid, payload)


def test_unreviewed_drill_never_certifies_and_expired_attempt_recovers(tmp_path):
    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})
    base = dict(minutes=15, focus=[], exclude=[], action="start", condition="pop", request_id="a")
    with pytest.raises(RevisionConflict):
        run(store, cid, base | dict(deadline_ms=1), now=0)
    active = run(store, cid, base, now=0)["active"]
    run(store, cid, base | dict(action="submit", answer="8,EMPTY", attempt_id=active["id"]), now=1)
    item = run(store, cid, base | dict(condition="full", request_id="b"), now=DAY+1)["active"]
    assert item["pending_review"] and not item["eligible"]
    answer = item["item"]["ops"].split(", ")[1][5:-1]
    done = run(store, cid, base | dict(action="submit", answer=answer, attempt_id=item["id"]), now=DAY+2)
    assert done["last"]["correct"] and done["status"]["full"] == "pending_review"
    run(store, cid, base | dict(request_id="c"), now=DAY+3)
    assert not run(store, cid, base | dict(action="resume"), now=DAY+3+1800000)["active"]


@pytest.mark.parametrize("review_at_open, change, reason", [
    (True, "hint", "assisted"),
    (True, "version", "version"),
    (False, "version", "version"),
    (True, "revoke", "review_revoked"),
    (False, "approve", "reviewed_later"),
])
def test_c1_review_changes_explain_loss_of_credit(tmp_path, monkeypatch, review_at_open, change, reason):
    from deeptutor.services.cn_study import bank, training

    monkeypatch.setattr(training, "REVIEWED_ITEMS", {("full", 1)} if review_at_open else set())
    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})
    base = dict(minutes=15, focus=[], exclude=[])

    def call(action, now, **options):
        return run(store, cid, dict(base, action=action, request_id=uuid4().hex, **options), now=now)

    first = call("start", 0, condition="pop")["active"]
    call("submit", 1, attempt_id=first["id"], answer="8,EMPTY")
    second = call("start", 1+DAY, condition="full")["active"]
    if change == "hint":
        call("hint", 2+DAY, attempt_id=second["id"])
    answer = bank.solve(second["item"])[0]
    submitted = call("submit", 3+DAY, attempt_id=second["id"], answer=answer)
    if change == "version":
        original = bank.version
        monkeypatch.setattr(bank, "version", lambda key: 2 if key == "full" else original(key))
    if change in {"revoke", "approve"}:
        monkeypatch.setattr(training, "REVIEWED_ITEMS", {("full", 1)} if change == "approve" else set())
    recovered = call("resume", 4+DAY)
    assert recovered["last"]["reason"] == reason
    assert recovered["last"]["timeline"] == submitted["last"]["timeline"]
    assert recovered["last"]["eligible"] is False
    assert recovered["evidence_counts"]["passed"] == 0
    assert recovered["evidence_counts"]["pending"] == (change not in {"hint", "approve"})


def test_late_approval_resolves_pending_without_granting_credit_or_prerequisites(tmp_path, monkeypatch):
    from deeptutor.services.cn_study import bank, training

    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})
    monkeypatch.setattr(training, "REVIEWED_ITEMS", set())

    def call(action, now, **options):
        cmd = dict(action=action, request_id=uuid4().hex, goal="stack", minutes=15, focus=[], exclude=[])
        return run(store, cid, cmd | options, now=now)

    first = call("start", 0, condition="full")["active"]
    call("submit", 1, attempt_id=first["id"], answer=bank.solve(first["item"])[0])
    transfer = call("start", DAY+1, condition="pop")["active"]
    answer = bank.solve(transfer["item"])[0]
    submitted = call("submit", DAY+2, attempt_id=transfer["id"], answer=answer)
    assert submitted["evidence_counts"]["pending"] == 1
    monkeypatch.setattr(training, "REVIEWED_ITEMS", {("pop", bank.version("pop"))})
    preview = call("plan", DAY+3, locked=["mixed"])
    assert preview["last"]["reason"] == "reviewed_later"
    assert not preview["last"]["pending_review"] and not preview["last"]["eligible"]
    assert preview["last"]["timeline"] == submitted["last"]["timeline"]
    assert preview["evidence_counts"] == dict(passed=0, pending=0, practice=2, unavailable=0)
    assert preview["status"]["pop"] == "needs_retest"
    assert training.progress(store, cid)["pending"] == 0
    assert preview["plan"].index("pop") < preview["plan"].index("mixed")
    assert "mixed" in preview["blocked"]


def test_plans_enforce_budget_dependencies_and_focus():
    status = dict.fromkeys(TASKS, "unseen")
    assert plan(status, 3, {"pop"}, set()) == ["pop"]
    for budget in range(1, 35):
        ids = plan(status, budget, {"mixed"}, {"empty"})
        assert "empty" not in ids
        assert sum(TASKS[k][1] for k in ids) <= budget
        if "mixed" in ids:
            assert ids.index("pop") < ids.index("mixed")
    assert "mixed" not in plan(status, 30, {"mixed"}, {"pop"})


def test_office_document_order(client, tmp_path):
    folder = tmp_path / "lecture/raw"
    content = '<p xmlns="urn:example"><t>目标</t></p>'
    with ZipFile(folder / "doc.docx", "w") as z:
        z.writestr("word/document.xml", content)
    with ZipFile(folder / "demo.pptx", "w") as z:
        z.writestr("ppt/presentation.xml", '<p xmlns="urn:p" xmlns:r="urn:r"><sldIdLst>'
                   '<sldId r:id="two"/><sldId r:id="one"/></sldIdLst></p>')
        z.writestr("ppt/_rels/presentation.xml.rels", '<rels>'
                   '<r Id="one" Type="t/slide" Target="slides/slide1.xml"/>'
                   '<r Id="two" Type="t/slide" Target="slides/slide2.xml"/></rels>')
        z.writestr("ppt/slides/slide1.xml", content.replace("目标", "最后"))
        z.writestr("ppt/slides/slide2.xml", content)
    for name in ("doc.docx", "demo.pptx"):
        result = client.post("page", json=dict(kb="k", filename=name, page=1)).json()
        assert result["text"] == "目标"


def test_preview_resume_and_prerequisite(tmp_path):
    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})
    cmd = dict(action="plan", minutes=15, locked=["mixed"], deadline_ms=540000, focus=[], exclude=[])
    def call(now=0, **options):
        return run(store, cid, cmd | options, now=now)

    preview = call()
    assert preview["plan"] == ["pop", "mixed"] and preview["budget"] == 9
    assert preview["blocked"] == ["mixed"]
    assert not call(1)["feasible"] and not call(exclude=["pop"])["feasible"]
    with pytest.raises(RevisionConflict):
        call(1, action="save", preview_id=preview["preview_id"])
    for _ in range(2):
        assert call(action="save", preview_id=preview["preview_id"])["saved"] == preview["plan"]
    resumed = call(action="resume", minutes=1, locked=[])
    assert resumed["prefs"] == preview["prefs"]
    with pytest.raises(RevisionConflict):
        call(action="start", condition="mixed", request_id="1")
    active = call(action="start", condition="pop", request_id="2")["active"]
    result = call(action="submit", attempt_id=active["id"], request_id="3", answer="8,EMPTY")
    assert not result["blocked"]
    with pytest.raises(RevisionConflict):
        call(action="start", condition="pop", request_id="2")
    with pytest.raises(RevisionConflict):
        call(action="save", preview_id=resumed["preview_id"])
    assert call(action="save", preview_id=preview["preview_id"])["status"]["pop"] == "needs_retest"
    call(action="report", attempt_id=active["id"])
    with pytest.raises(RevisionConflict):
        call(action="start", condition="mixed", request_id="4")


def test_read_only_course_progress_follows_corrections_and_revocation(client, tmp_path, monkeypatch):
    cid, ref = linked_course(client)
    base = "courses/" + cid
    path = PathService(tmp_path).get_user_root() / "cn_study.db"

    def send(action, **params):
        response = client.post(base + "/training", json=dict(action=action, goal="binary",
                               citation_id=ref["id"], minutes=3, request_id=str(uuid4())) | params)
        response.raise_for_status()
        return response.json()

    def read():
        before = path.read_bytes()
        result = client.get(base + "/progress")
        assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
        assert path.read_bytes() == before
        assert not any(k in result.text for k in ("notes.pdf", "hi=mid", ref["id"], "lecture"))
        return result.json()

    first = read()
    assert first["open_questions"] == first["references"] == 1
    assert first["answered"] == first["verified"] == 0 and not first["queue"]
    p = send("plan")
    rev = send("save", preview_id=p["preview_id"])["execution"]["revision"]
    active = send("begin", plan_revision=rev, condition="empty")
    assert read()["queue"] == {"state": "running", "remaining": 1, "completed": 0, "skipped": 0}
    assert client.post("courses", json=dict(id=cid, base_revision=2, action="archive")).status_code == 409
    paused = send("pause", plan_revision=active["execution"]["revision"])
    assert read()["queue"]["state"] == "paused"
    live = send("continue", plan_revision=paused["execution"]["revision"])
    graded = send("submit", attempt_id=active["active"]["id"], answer="0,hi=mid",
                  plan_revision=live["execution"]["revision"])
    after = read()
    assert after["answered"] == after["needs_retest"] == after["queue"]["completed"] == 1
    assert after["verified"] == 0 and after["queue"]["state"] == "finished"
    send("appeal", attempt_id=graded["last"]["id"], base_revision=graded["last"]["revision"],
         reason="grading")
    assert read()["pending"] == 1
    monkeypatch.setattr(sources, "libraries", lambda: {})
    revoked = read()
    assert revoked["references"] == revoked["answered"] == revoked["pending"] == 0
    assert revoked["invalid"] == revoked["queue"]["completed"] == 1
    assert client.get("courses/other/progress").status_code == 404
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    assert client.get(base + "/progress").status_code == 404
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "0")
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "0")
    assert client.get(base + "/progress").status_code == 404


def test_expired_snapshot_never_mutates_legacy_tables(client, tmp_path, monkeypatch):
    from deeptutor.services.cn_study import training

    monkeypatch.setattr(training, "time_ns", lambda: 0)
    cid = create(client)
    url = "courses/" + cid
    def post(action, **opts):
        return client.post(url + "/training", json=dict(action=action, minutes=3,
                           request_id=str(uuid4())) | opts).json()

    p = post("plan")
    rev = post("save", preview_id=p["preview_id"])["execution"]["revision"]
    post("begin", condition=p["plan"][0], plan_revision=rev)
    monkeypatch.setattr(training, "time_ns", lambda: 180000 * 1000000)
    path = PathService(tmp_path).get_user_root() / "cn_study.db"
    before = path.read_bytes()
    assert client.get(url + "/progress").json()["queue"]["state"] == "ended"
    assert path.read_bytes() == before
    assert post("resume")["history"][0]["status"] == "expired"
