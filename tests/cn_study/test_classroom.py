from uuid import uuid4

import pytest

from deeptutor.services.cn_study import classroom as c
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict


@pytest.fixture
def bridge(flow, monkeypatch):
    replies = []
    calls = []

    def call(path, payload=None):
        calls.append((path, payload))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(c, "call", call)
    return (flow.store, flow.cid, uuid4().hex), replies, calls


def test_duplicate_and_scope(bridge):
    key, replies, calls = bridge
    store, cid, rid = key
    replies.append({"jobId": "job-1"})
    c.start(*key, "极限")
    c.start(*key, "极限")
    assert len(calls) == 1
    with pytest.raises(RevisionConflict):
        c.start(*key, "积分")
    with pytest.raises(RevisionConflict):
        c.start(store, cid, uuid4().hex, "积分")
    other = store.course_change("", 0, "create", dict(course="力学", term=""))
    assert c.history(store, other) == []
    with pytest.raises(LookupError):
        c.refresh(store, other, rid)
    with pytest.raises(LookupError):
        c.history(DoubtStore(store.path.parent, "other", None, ""), cid)


def test_timeout_cannot_replay(bridge):
    key, replies, calls = bridge
    replies.append(c.Unavailable())
    with pytest.raises(c.Unavailable):
        c.start(*key, "力")
    c.start(*key, "力")
    assert len(calls) == 1 and c.history(*key[:2])[0]["status"] == "unknown"


def test_page_and_active_guard(flow, bridge):
    key, replies, calls = bridge
    flow.upload("机会成本是放弃的最优选择的价值。")
    book = flow.store.catalog()[0]["links"][0]["id"]
    replies.append({"jobId": "j"})
    c.start(*key, "成本", book, 1)
    assert "最优选择" in calls[0][1]["requirement"]
    flow("ask", question="如何理解成本？")
    with pytest.raises(RevisionConflict):
        c.history(*key[:2])


@pytest.mark.parametrize("bad", ["../oops", "http://other", "", None])
def test_never_load_arbitrary_frame(bridge, bad):
    key, replies, _ = bridge
    replies.extend([{"jobId": "j"}, dict(jobId="j", status="succeeded", progress=100,
                                         result=dict(classroomId=bad))])
    c.start(*key, "力")
    with pytest.raises(c.Unavailable):
        c.refresh(*key)
    assert c.history(*key[:2])[0]["stage"] is None


def test_quiz_import_is_idempotent_and_not_evidence(bridge):
    key, replies, calls = bridge
    store, cid, rid = key
    quiz = dict(attempts=[dict(phase="grading"), dict(phase="graded", sceneId="s", attemptId="a",
        questions=[dict(id=k, question=k) for k in ("q1","q2","q3")],
        results=[dict(questionId="q1", status="incorrect"),dict(questionId="q2",status="correct"),
                 dict(questionId="q3",status="ungraded")])])
    replies.extend([{"jobId":"j"}, dict(jobId="j", status="succeeded", progress=100,
                                       result=dict(classroomId="lesson")), quiz, quiz])
    c.start(*key, "力")
    c.refresh(*key)
    assert c.mistakes(*key) == 1
    assert c.mistakes(*key) == 0
    assert calls[-1][0] == "/api/v1/courses/lesson/quizzes"
    assert [d["question"] for d in store.list_all()] == ["q1"]
    with store.read() as db:
        for table in ("drills","c1_events","review_plans"):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0

def test_material_practice(flow, monkeypatch):
    flow.upload("机会成本是指选择一个方案时放弃的其他方案中的最高收益。\n边际成本是增加一个单位产量带来的额外成本。")
    book = flow.store.catalog()[0]["links"][0]["id"]
    key = flow.store, flow.cid, uuid4().hex
    calls = []

    def create(path, body):
        stage = body["stage"]["id"]
        assert path == f"/api/v1/courses/{stage}/create"
        questions = body["scenes"][0]["content"]["questions"]
        assert questions and len(questions) <= 5
        for q in questions:
            correct = next(o["label"] for o in q["options"] if o["value"] == q["answer"][0])
            assert correct in q["analysis"]
        calls.append(path)
        return {"resource": {"type":"course","id":stage}}

    monkeypatch.setattr(c, "call", create)
    c.practice(*key, book, 1)
    c.practice(*key, book, 1)
    assert len(calls) == 1 and c.history(*key[:2])[0]["status"] == "succeeded"


def test_material_practice_no_invented_terms():
    with pytest.raises(ValueError):
        c.classroom_quiz.build("s", "t", {"points":[]}, 0)


def test_aged_submission_does_not_block_forever(bridge):
    key, replies, _ = bridge
    replies.append({"jobId":"j"})
    c.start(*key, "图")
    with key[0].write() as db:
        db.execute("UPDATE classroom_jobs SET status='starting',created=1")
    assert c.history(*key[:2])[0]["status"] == "unknown"


def test_preview_only_from_matching_snapshot(bridge):
    key, replies, calls = bridge
    progress = dict(jobId="j", status="running", progress=54, scenesGenerated=2)
    replies.extend([{"jobId":"j"}, progress, dict(id="other", stageId="wrong"),
                    progress, dict(id="j", stageId="part-1"),
                    dict(jobId="j", status="failed", progress=54)])
    c.start(*key, "成本")
    c.refresh(*key)
    assert c.history(*key[:2])[0]["stage"] is None
    c.refresh(*key)
    assert calls[-1][0] == "/api/v1/generations/j/snapshot"
    c.refresh(*key)
    row = c.history(*key[:2])[0]
    assert row["stage"] == "part-1" and row["status"] == "failed"

def test_personal_api_guard(flow, monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from deeptutor.api.routers import classroom as routes

    app = FastAPI()
    app.include_router(routes.create_router(lambda _: flow.store))
    client = TestClient(app)
    path = f"/cn/v1/courses/{flow.cid}/classroom"
    body = {"action": "list"}
    headers = {"Origin": routes.LOCAL}
    monkeypatch.setenv("DEEPTUTOR_CN_CLASSROOM", "1")
    monkeypatch.setattr(routes, "current_workspace_id", lambda: "")
    monkeypatch.setattr(routes, "get_current_user", lambda: SimpleNamespace(id="local-admin"))
    monkeypatch.setattr(c, "availability", lambda: "offline")
    assert client.post(path, json=body).status_code == 403
    assert client.post(path, json=body, headers=headers).json()["engine"] == "offline"
    monkeypatch.setenv("CAMPUS_MODEL_STOP","1")
    assert client.post(path, headers=headers, json=dict(action="start", topic="x",
                                                       request=uuid4().hex)).status_code == 503
    monkeypatch.setattr(routes, "current_workspace_id", lambda: "another")
    assert client.post(path, json=body, headers=headers).status_code == 403
    monkeypatch.setattr(routes, "current_workspace_id", lambda: "")
    monkeypatch.setattr(routes, "get_current_user", lambda: SimpleNamespace(id="student"))
    assert client.post(path, json=body, headers=headers).status_code == 403

def _complete(key, replies, stage):
    replies.extend([{"jobId": "j"}, dict(jobId="j", status="succeeded", progress=100,
                                         result=dict(classroomId=stage))])
    c.start(*key, "测试主题")
    c.refresh(*key)


def test_last_opened_is_a_course_scoped_pointer(bridge, monkeypatch):
    key, replies, calls = bridge
    store, cid, request = key
    _complete(key, replies, "first")
    new = store, cid, uuid4().hex
    _complete(new, replies, "second")
    assert all(row["opened_ms"] is None for row in c.history(store, cid))
    with pytest.raises(LookupError):
        c.opened(*new, "first")
    with pytest.raises(ValueError):
        c.opened(*new, "../not-valid")
    assert len(calls) == 4
    replies.extend([{"isOwner": True}, {"isOwner": True}])
    stamp = c.opened(*key, "first")
    assert calls[-1] == ("/api/stage-meta/first", None)
    recent, older = c.history(store, cid)
    assert older["request"] == request and older["opened_ms"] == stamp
    assert recent["opened_ms"] is None
    assert c.resume(store, cid)["request"] == request
    other = store.course_change("", 0, "create", dict(course="对照", term=""))
    with pytest.raises(LookupError):
        c.opened(store, other, request, "first")
    for who, scope in [("other", ""), ("local-admin", "different")]:
        with pytest.raises(LookupError):
            c.opened(DoubtStore(store.path.parent, who, None, scope), cid, request, "first")
    # The response from an earlier visit can arrive late.
    monkeypatch.setattr(c.time, "time_ns", lambda: (stamp - 1) * 1_000_000)
    c.opened(*new, "second")
    assert [r["opened_ms"] for r in c.history(store, cid)] == [None, stamp]
    with store.read() as db:
        rows = db.execute("SELECT * FROM classroom_visits").fetchall()
        assert len(rows) == 1
        assert set(rows[0].keys()) == {"owner", "course_id", "request", "stage", "opened_ms"}


def test_no_bookmark_for_previews_or_missing_stages(bridge):
    key, replies, calls = bridge
    replies.append({"jobId": "j"})
    c.start(*key, "课程")
    with pytest.raises(LookupError):
        c.opened(*key, "preview")
    assert len(calls) == 1
    replies.extend([dict(jobId="j", status="succeeded", progress=100,
                         result=dict(classroomId="one")), {"isOwner": True},
                    c.Unavailable(), LookupError()])
    c.refresh(*key)
    stamp = c.opened(*key, "one")
    with pytest.raises(c.Unavailable):
        c.opened(*key, "one")
    assert c.history(*key[:2])[0]["opened_ms"] == stamp
    with pytest.raises(LookupError):
        c.opened(*key, "one")
    assert c.history(*key[:2])[0]["opened_ms"] is None
    assert c.resume(*key[:2]) is None


def test_opened_route_checks_origin_scope_and_job(flow, bridge, monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from deeptutor.api.routers import classroom as routes

    key, replies, _ = bridge
    key = flow.store, flow.cid, str(uuid4())
    _complete(key, replies, "stage")
    app = FastAPI()
    app.include_router(routes.create_router(lambda _: flow.store))
    client = TestClient(app)
    path = f"/cn/v1/courses/{flow.cid}/classroom"
    command = dict(action="opened", request=key[2], stage="stage")
    headers = {"Origin": routes.LOCAL}
    monkeypatch.setenv("DEEPTUTOR_CN_CLASSROOM", "1")
    monkeypatch.setattr(routes, "current_workspace_id", lambda: "")
    monkeypatch.setattr(routes, "get_current_user", lambda: SimpleNamespace(id="local-admin"))
    assert client.post(path, json={"action": "resume"}).status_code == 403
    assert client.post(path, json={"action": "resume"}, headers=headers).json() == {"last": None}
    assert client.post(path, json=command).status_code == 403
    assert client.post(path, json=dict(command, stage="wrong"), headers=headers).status_code == 404
    assert client.post(path, json=dict(command, stage="../bad"), headers=headers).status_code == 422
    replies.append({"isOwner": True})
    result = client.post(path, json=command, headers=headers)
    assert result.json() == {"opened_ms": c.history(*key[:2])[0]["opened_ms"]}
    assert result.json()["opened_ms"] > 0
    last = client.post(path, json={"action": "resume"}, headers=headers).json()["last"]
    assert set(last) == {"request", "stage", "topic", "opened_ms"}
    assert last["request"] == key[2] and last["opened_ms"] == result.json()["opened_ms"]
    monkeypatch.setattr(routes, "current_workspace_id", lambda: "shared")
    assert client.post(path, json={"action": "resume"}, headers=headers).status_code == 403
