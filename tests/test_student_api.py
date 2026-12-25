from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import practice, student
from deeptutor.services.cn_study import student_files as files


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = SimpleNamespace(get_user_root=lambda: tmp_path, workspace_root=tmp_path)
    user = SimpleNamespace(id="learner", generation=1, check_session=lambda: None)
    for mod in (practice, student):
        monkeypatch.setattr(mod, "get_path_service", lambda: root)
        monkeypatch.setattr(mod, "get_current_user", lambda: user)
    monkeypatch.setattr(practice, "campus", lambda: False)
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("CAMPUS_MODEL_STOP", "1")
    app = FastAPI()
    app.include_router(practice.router)
    with TestClient(app, base_url="http://testserver/cn/v1/student/") as session:
        session.headers["X-Student-Identity"] = session.get("desk").json()["identity"]
        yield session


def test_documents_conflict_and_gates(client, monkeypatch):
    assert client.get("desk").json()["sections"] == {}
    payload = dict(area="notes", revision=0, data={"text": "笔记"})
    assert client.post("save", json=payload).json() == {"revision": 1}
    assert client.post("save", json=payload).status_code == 409
    assert client.post("save", json=payload | {"area": "quota"}).status_code == 422
    assert client.get("desk").json()["sections"]["notes"]["data"] == payload["data"]
    monkeypatch.setattr(practice, "campus", lambda: True)
    assert client.get("desk").status_code == 404
    assert client.post("save", json=payload).status_code == 404
    assert client.get("teams").status_code == 404


def test_stale_tab_identity_blocks_reads_writes_and_external_actions(client, monkeypatch):
    old = client.headers["X-Student-Identity"]
    user = student.get_current_user()
    user.generation += 1
    assert client.get("desk").status_code == 412
    assert client.post("save", json={"area":"notes","revision":0,"data":{}}).status_code == 412
    assert client.post("assist", json={"id":str(uuid4()), "text":"mock","task":"growth"}).status_code == 412
    assert client.post("teams", json={}).status_code == 412
    del client.headers["X-Student-Identity"]
    assert client.post("save", json={"area":"notes","revision":0,"data":{}}).status_code == 412
    assert client.get("desk").json()["identity"] != old


def test_linked_deadline_stays_in_its_workspace(client, monkeypatch):
    scope = "workspace-a"
    monkeypatch.setattr(student, "current_workspace_id", lambda: scope)
    del client.headers["X-Student-Identity"]
    first = client.get("desk").json()["identity"]
    client.headers["X-Student-Identity"] = first
    deadline = {
        "id": "contest-deadline:track-a",
        "kind": "报名截止",
        "name": "合成赛道甲",
        "at": "2027-04-18",
        "minutes": 0,
        "weeks": 1,
        "place": "",
        "contest": {"id": "track-a", "deadline": "2027-04-18", "scope": "national"},
    }
    data = {"rows": [deadline], "seen": [], "alerts": False}
    payload = {"area": "schedule", "data": data}
    assert client.post("save", json=payload | {"revision": 0}).json() == {"revision": 1}

    scope = "workspace-b"
    assert client.post("save", json=payload | {"revision": 1}).status_code == 412
    del client.headers["X-Student-Identity"]
    assert client.get("desk").json()["sections"] == {}

    scope = "workspace-a"
    client.headers["X-Student-Identity"] = first
    assert client.get("desk").json()["sections"]["schedule"]["data"] == data


def test_team_consent(client):
    data = {"contest": "mock", "title": "水利建模", "contact": "模拟"}
    assert client.post("teams", json=data).status_code == 422
    rows = client.post("teams", json=data | {"consent": True}).json()
    assert len(rows) == 1 and rows[0]["mine"]
    assert client.post("teams", json={"id": rows[0]["id"]}).json() == []


def test_disabled_and_simulated_ai(client, monkeypatch):
    from deeptutor.services import llm
    calls = []

    async def fake(text, **kwargs):
        calls.append((text, kwargs["model"]))
        if len(calls) == 2:
            raise ValueError
        return "本地模拟输出"

    monkeypatch.setattr(llm, "complete", fake)
    data = dict(task="notes", text="请解释", id=str(uuid4()))
    assert client.post("assist", json=data).status_code == 403
    assert not calls
    monkeypatch.setattr(student, "policy", lambda _: {
        "daily": 2, "enabled": True, "tier": "mock", "models": {"notes": "local-only"}})
    assert client.post("assist", json=data | {"task": "growth"}).status_code == 403
    assert client.post("assist", json=data).json()["answer"] == "本地模拟输出"
    assert client.post("assist", json=data).status_code == 409
    assert client.post("assist", json=data | {"id": str(uuid4())}).status_code == 502
    assert client.post("assist", json=data | {"id": str(uuid4())}).status_code == 429
    assert calls == [("请解释", "local-only")] * 2


def test_printable_and_extraction(client):
    import pymupdf
    from docx import Document
    from pptx import Presentation
    source = "# 例题\n\n|A|B|\n|---|---|\n|1|2|"
    doc = Document(BytesIO(files.document(source, "A3")))
    assert doc.tables[0].cell(1, 1).text == "2"
    assert round(doc.sections[0].page_width.mm) == 297
    assert len(Presentation(BytesIO(files.slides())).slides) == 5
    with pymupdf.open() as pdf:
        for text in ("One", "Two"):
            page = pdf.new_page()
            page.insert_text((50, 50), text)
        raw = pdf.tobytes()
    assert files.extract(files.pdf_bundle([raw, raw], "2")) == "Two\n\nTwo"
    with pytest.raises(ValueError):
        files.pdf_bundle([raw], "3")
    response = client.post("convert", data={"mode": "extract"}, files={"files": ("a.pdf", raw)})
    assert response.json()["text"] == "One\n\nTwo"


def test_public_practice_gate(client, monkeypatch):
    from deeptutor.services.cn_study import cet_live
    path = "cet/4-2026-6-1"
    monkeypatch.delenv("DEEPTUTOR_CN_EXTRACT", raising=False)
    assert client.get(path).status_code == 404
    monkeypatch.setenv("DEEPTUTOR_CN_EXTRACT", "1")
    assert client.get("cet/invented").status_code == 404
    monkeypatch.setattr(cet_live, "practice", lambda root, key: {"edition": key})
    assert client.get(path).json() == {"edition": "4-2026-6-1"}
    client.headers["X-Student-Identity"] = "stale"
    assert client.get(path).status_code == 412


def test_next_steps_are_small_private_and_read_only(client, monkeypatch):
    from datetime import datetime, timedelta, timezone
    future = (datetime.now(timezone(timedelta(hours=8))) + timedelta(days=2)).date().isoformat()
    def put(area, data):
        assert client.post("save", json=dict(area=area, revision=0, data=data)).status_code == 200

    put("exams", {"run": None, "drafts": [{"title": "期末卷", "answers": ["私密答卷"]}],
                  "revisions": [{"done": False, "draft": "私密作文"}, {"done": True}]})
    item = dict(name="大赛", at=future, kind="报名截止", contest={"id": "bar"})
    put("schedule", {"rows": [item, dict(item, name="已结束", done=True), dict(item, at="无效")]})
    before = client.get("desk").json()
    res = client.get("next")
    assert res.status_code == 200
    assert res.json() == {"drafts": 1, "revisions": 1, "deadline": {"name": "大赛", "at": future}}
    assert client.get("desk").json() == before
    monkeypatch.setattr(student, "current_workspace_id", lambda: "other-space")
    assert client.get("next").status_code == 412
    del client.headers["X-Student-Identity"]
    assert client.get("next").json() == {"drafts": 0, "revisions": 0, "deadline": None}


def test_next_steps_handles_legacy_work_and_calendar_endpoints(client, monkeypatch):
    from datetime import datetime
    from deeptutor.services.cn_study import student as store

    monkeypatch.setattr(store, "now", lambda: datetime(2026, 6, 3, 11, tzinfo=store.CN))
    run = {"folio": "cet-4", "answers": ["A"]}
    data = {"run": run, "revisions": [None, "old", {}, {"done": False}]}
    assert client.post("save", json=dict(area="exams", revision=0, data=data)).status_code == 200
    rows = [dict(kind="报名截止", at=day, name=day) for day in [
        "2026-06-11", "2026-06-03T10:59", "2026-06-03", "2026-06-10T11:00", "2026-06-02",
    ]]
    assert client.post("save", json=dict(area="schedule", revision=0, data={"rows": rows})).status_code == 200
    assert client.get("next").json() == {
        "drafts": 1, "revisions": 1, "deadline": {"at": "2026-06-03", "name": "2026-06-03"}
    }
    run["finished"] = 123
    assert client.post("save", json=dict(area="exams", revision=1, data=data)).status_code == 200
    assert client.get("next").json()["drafts"] == 0


def test_defense_assistant_enforces_origin_size_and_single_charge(client, monkeypatch):
    from deeptutor.services.cn_study import lesson_agents
    user = SimpleNamespace(id="local-admin",generation=1,check_session=lambda:None)
    monkeypatch.setattr(student,"get_current_user",lambda:user)
    client.headers.pop("X-Student-Identity")
    client.headers["X-Student-Identity"] = client.get("desk").json()["identity"]
    calls = []
    async def send(task, text):
        calls.append((task,text))
        return "模拟建议"

    origin = "http://127.0.0.1:19048"
    monkeypatch.setattr(lesson_agents, "provider", SimpleNamespace(browser_origin=origin,assist=send))
    monkeypatch.setattr(student,"policy",lambda _:dict(enabled=True,tier="local",daily=2,models={"exams":"test"}))
    data = dict(id=str(uuid4()),task="exams",text="校对模拟翻译")
    assert client.post("assist",json=data).status_code == 403
    assert client.post("assist",json=data,headers={"Origin":"http://localhost:9999"}).status_code == 403
    client.headers["Origin"] = origin
    assert client.post("assist",json=data | {"text":"课"*1067}).status_code == 422
    assert not calls and not client.get("desk").json()["quota"]["used"]
    assert client.post("assist",json=data).json()=={"answer":"模拟建议"}
    assert client.post("assist",json=data).status_code == 409
    assert calls==[("exams","校对模拟翻译")]
