import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import practice
from deeptutor.services.cn_study import home_chat, lesson_agents
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict


class Provider:
    personal = True
    browser_origin = "http://testserver"
    chat_model = "fake"

    def __init__(self):
        self.calls = []

    async def chat_reply(self, messages, publish):
        self.calls.append(messages)
        publish("模拟")
        publish("回答")
        return "模拟回答"


@pytest.fixture
def store(tmp_path):
    store = DoubtStore(tmp_path, "local-admin", 1, "workspace")
    with store.write() as db:
        for course in ("first", "second"):
            db.execute("INSERT INTO courses(owner,id,course,term) VALUES(?,?,?,?)",
                       (store.owner, course, course, "term"))
    return store


@pytest.mark.parametrize("question,role", [
    ("你好", ["对话"]), ("讲解光合作用，再出一道练习题", ["教学","练习"]),
    ("解方程 3x+6=12", ["数学","核验"]), ("检查 Python 代码", ["编程","核验"]),
    ("给我一个复习计划", ["规划","核验"]), ("为什么天是蓝色的", ["教学"]),
])
def test_route(question, role):
    assert home_chat.route(question) == role


def run(store, provider, question="你好", revision=0, materials=False):
    frames = []
    asyncio.run(home_chat.converse(store, "first", provider, ident="a", revision=revision,
                                   question=question, materials=materials, publish=frames.append))
    return frames


def test_continuation_and_fresh_thread(store, monkeypatch):
    provider = Provider()
    def blocked(*args):
        pytest.fail("reading a file without opt-in")
    monkeypatch.setattr(home_chat.course_files, "passages", blocked)
    run(store, provider, "记住海风")
    frames = run(store, provider, "刚才说什么", 1)
    assert frames[-1]["type"] == "final"
    assert provider.calls[-1][1]["content"] == "记住海风"
    assert len(home_chat.history(store, "first", "a")["turns"]) == 2
    with pytest.raises(RevisionConflict):
        run(store, provider)
    assert not home_chat.history(store, "second")["items"]
    with pytest.raises(LookupError):
        home_chat.history(store, "second", "a")
    assert not home_chat.history(store, "first", "a", True)["items"]


def test_no_result_still_answers_and_crosschecks(store):
    provider = Provider()
    frames = run(store, provider, "求导 x²", materials=True)
    assert len(provider.calls) == 2
    assert "模拟回答" in provider.calls[1][0]["content"]
    assert frames[-1]["task"]["refs"] == []
    assert sum(f["type"] == "delta" for f in frames) == 2


def test_opted_in_material_removed_or_disabled(store, monkeypatch):
    provider = Provider()
    row = dict(ref="ref", digest="d", filename="test.md", page=2, quote="飞船的临时暗号是紫藤")
    monkeypatch.setattr(home_chat.course_files, "passages", lambda *_: [row])
    monkeypatch.setattr(home_chat.live_study, "_valid_ref", lambda *_: True)
    run(store, provider, "飞船的临时暗号是什么", materials=True)
    assert "紫藤" in provider.calls[0][0]["content"]
    run(store, provider, "继续", 1)
    assert len(provider.calls[-1]) == 2
    monkeypatch.setattr(home_chat.live_study, "_valid_ref", lambda *_: False)
    with pytest.raises(RevisionConflict):
        home_chat.history(store, "first", "a")


def test_gate_and_error_without_partial_history(store, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(home_chat.live_study, "_active", lambda *_: True)
        with pytest.raises(RevisionConflict):
            run(store, Provider())
    provider = Provider()
    async def failed(*args):
        raise TimeoutError
    provider.chat_reply = failed
    with pytest.raises(TimeoutError):
        run(store, provider)
    assert not home_chat.history(store, "first")["items"]


def test_endpoint_guards_and_stream(store, monkeypatch):
    user = SimpleNamespace(id="local-admin")
    monkeypatch.setattr(practice,"_doubts",lambda response:store)
    monkeypatch.setattr(practice,"get_current_user",lambda:user)
    provider = Provider()
    monkeypatch.setattr(lesson_agents,"provider",provider)
    app = FastAPI()
    app.include_router(practice.router)
    with TestClient(app,base_url="http://testserver/cn/v1/courses/first/dialog/") as client:
        body = dict(ident=str(uuid4()),question="你好",revision=0)
        assert client.post("stream",json=body).status_code == 403
        client.headers["origin"] = provider.browser_origin
        assert client.post("stream",json={**body,"question":"字"*800}).status_code == 413
        assert client.post("stream",json={**body,"question":" "}).status_code == 422
        assert client.post("stream",json={**body,"model":"attacker"}).status_code == 422
        response = client.post("stream",json=body)
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line]
        assert [f["type"] for f in frames] == ["progress","delta","delta","final"]
        assert client.post("history",json={}).json()["items"][0]["title"] == "你好"
        user.id = "learner"
        assert client.post("history",json={}).status_code == 403
        assert len(provider.calls) == 1
