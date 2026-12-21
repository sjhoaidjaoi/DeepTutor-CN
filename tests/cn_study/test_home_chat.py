import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import practice
from deeptutor.services.cn_study import home_chat, lesson_agents, student_guide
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


def run(store, provider, question="你好", revision=0, materials=False, strategy="qwen", explain=False):
    frames = []
    asyncio.run(home_chat.converse(store, "first", provider, ident="a", revision=revision,
                                   question=question, materials=materials, strategy=strategy, explain=explain, publish=frames.append))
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
        assert client.post("stream",json={**body,"strategy":"custom"}).status_code == 422
        assert client.post("stream",json={**body,"explain":"true"}).status_code == 422
        response = client.post("stream",json=body)
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line]
        assert [f["type"] for f in frames] == ["progress","delta","delta","final"]
        assert client.post("history",json={}).json()["items"][0]["title"] == "你好"
        user.id = "learner"
        assert client.post("history",json={}).status_code == 403
        assert len(provider.calls) == 1


class Multiple(Provider):
    dialog_models = {"conversation": "talk", "reasoning": "logic"}

    async def specialist(self, model, messages, publish):
        self.calls.append(messages)
        publish(model)
        return model


@pytest.mark.parametrize("question,expected", [
    ("你好", ["talk"]),
    ("翻译一篇短文", ["talk"]),
    ("讲解向量", ["fake"]),
    ("请讲解并出一道练习题", ["fake", "talk"]),
    ("解方程 3x+6=12", ["logic", "fake"]),
    ("写 Python 代码", ["logic", "fake"]),
    ("给我复习计划", ["fake", "logic"]),
])
def test_models_by_role(store, question, expected):
    provider = Multiple()
    frames = run(store, provider, question, strategy="auto")
    result = frames[-1]["task"]
    assert [f["task"]["model"] for f in frames if f["type"]=="progress"] == expected
    assert [s["model"] for s in result["trace"]] == expected
    assert result["model"] == expected[-1]
    assert all(not s["fallback_from"] for s in result["trace"])
    assert "".join(f["text"] for f in frames if f["type"]=="delta") == result["answer"]
    assert result == home_chat.history(store, "first", "a")["turns"][0]
    if len(expected) > 1:
        assert "候选草稿" in provider.calls[-1][0]["content"]


def test_adaptive_followup_and_legacy_privacy(store):
    provider = Multiple()
    run(store, provider, "解方程 3x+6=12", strategy="auto")
    result = run(store, provider, "那换成15呢", 1, strategy="auto")[-1]["task"]
    assert result["trace"][0]["model"] == "logic"
    assert provider.calls[-1][1]["content"] == "解方程 3x+6=12"
    assert not run(store, provider, "保留在原服务", 2)[-1]["task"]["shared"]
    assert run(store, provider, "你好", 3, strategy="auto")[-1]["task"]["model"] == "fake"


def test_private_turn_isolated_from_ark(store, monkeypatch):
    provider = Multiple()
    row = dict(ref="ref", digest="d", filename="test.md", page=2, quote="飞船的临时暗号是紫藤")
    monkeypatch.setattr(home_chat.course_files, "passages", lambda *_: [row])
    monkeypatch.setattr(home_chat.live_study, "_valid_ref", lambda *_: True)
    result = run(store, provider, "飞船的临时暗号", materials=True, strategy="auto")[-1]["task"]
    assert result["model"] == "fake" and result["private"] and not result["shared"]
    assert run(store, provider, "你好", 1, strategy="auto")[-1]["task"]["model"] == "talk"
    assert len(provider.calls[-1]) == 2 and "飞船" not in str(provider.calls[-1])


@pytest.mark.parametrize("partial", [False, True])
def test_only_failover_before_output(store, partial):
    provider = Multiple()

    async def failure(model, messages, publish):
        if partial:
            publish("半句")
        raise home_chat.TemporaryFailure

    provider.specialist = failure
    if partial:
        with pytest.raises(home_chat.TemporaryFailure):
            run(store, provider, strategy="auto")
        assert not provider.calls
        assert not home_chat.history(store, "first")["items"]
    else:
        result = run(store, provider, strategy="auto")[-1]["task"]
        assert len(provider.calls) == 1
        assert result["model"] == "fake" and result["trace"][0]["fallback_from"] == "talk"


@pytest.mark.parametrize("error", [OverflowError, ValueError, asyncio.CancelledError])
def test_never_retry_unapproved_failures(store, error):
    provider = Multiple()

    async def failure(*args):
        raise error

    provider.specialist = failure
    with pytest.raises(error):
        run(store, provider, strategy="auto")
    assert not provider.calls and not home_chat.history(store, "first")["items"]


GUIDE = dict(intuition="可以把方程想成保持平衡的天平。",
             why="两边同时减去相同的量，天平仍然平衡，所以能把未知数单独留下。",
             check="如果只改变天平的一边，它还会保持平衡吗？")


class GuideProvider(Multiple):
    failure = None
    raw = json.dumps(GUIDE, ensure_ascii=False)
    solution = "结论 $x=2$。\n\n```python\nprint(2)\n```"

    async def specialist(self, model, messages, publish):
        if model != "talk":
            return await super().specialist(model, messages, publish)
        self.calls.append(messages)
        publish("禁止将未验证的辅助内容直接展示")
        if self.failure:
            raise self.failure
        return self.raw

    async def chat_reply(self, messages, publish):
        self.calls.append(messages)
        publish(self.solution)
        return self.solution


def test_explanation_keeps_entire_verified_solution_and_followup(store):
    p = GuideProvider()
    frames = run(store, p, "解方程 3x+6=12", strategy="auto", explain=True)
    t = frames[-1]["task"]
    assert [s["model"] for s in t["trace"]] == ["logic", "fake", "talk"]
    assert t["roles"] == ["数学", "核验", "通俗讲解"]
    assert json.loads(p.calls[-1][1]["content"]) == {"题目":t["question"],"解答":p.solution}
    assert len(p.calls[-1]) == 2 and t["guide"] == GUIDE
    assert "".join(f["text"] for f in frames if f["type"]=="delta") == t["answer"] == p.solution
    assert t == home_chat.history(store,"first","a")["turns"][0]
    assert home_chat._intent("那换成15呢", [t]) == ["数学","核验"]
    run(store, p, "想一想怎么答", 1, strategy="qwen")
    assert GUIDE["check"] in p.calls[-1][2]["content"]


@pytest.mark.parametrize("question,roles,want", [
    ("计算1+1", ["数学","核验"],False), ("请解方程只要答案",["数学","核验"],False),
    ("请用 Python 编程", ["编程","核验"], True), ("积分怎么求",["数学","核验"],True),
    ("请讲解牛顿定律",["教学"],True), ("一句话解释惯性", ["教学"], False),
    ("讲解并出一道练习题",["教学","练习"],False), ("多聊天",["对话"],False),
    ("复习计划",["规划","核验"],False), ("用英语讲解",["教学"],False),
])
def test_explanation_policy(question, roles, want):
    assert student_guide.wanted(question,roles) == want


@pytest.mark.parametrize("failure,status", [(TimeoutError,"unavailable"), (OverflowError,"limited"),
                                            (home_chat.TemporaryFailure,"unavailable"),(None,"invalid")])
def test_guide_failure_keeps_original(store, failure, status):
    p = GuideProvider()
    p.failure = failure
    p.raw = "unparsed text"
    t = run(store,p,"请解释惯性",strategy="auto",explain=True)[-1]["task"]
    assert t["guide_status"] == status and "guide" not in t
    assert t["answer"] == p.solution and len(p.calls)==2


def test_optional_pass_is_cancellable(store):
    p = GuideProvider()
    p.failure = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        run(store,p,"解方程",strategy="auto",explain=True)
    assert not home_chat.history(store,"first")["items"]


@pytest.mark.parametrize("text",["$x=4$", "错误答案为十四，14", "https://test.invalid", "<b>测试</b>",
                                "`print(8)`","重复"*90, ""])
def test_student_guide_refuses_new_literals_and_code(text):
    with pytest.raises(ValueError):
        student_guide.parse(json.dumps(dict(GUIDE,why=text)))


@pytest.mark.parametrize("materials,strategy,explain",[(True,"auto",True),(False,"qwen",True),
                                                         (False,"auto",False)])
def test_explanation_privacy_and_off_switch(store,materials,strategy,explain):
    p = GuideProvider()
    result = run(store,p,"解释惯性",materials=materials,strategy=strategy,explain=explain)[-1]["task"]
    assert len(p.calls) == 1 and "guide" not in result


def test_combined_budget_and_oversized_solution(store):
    p = GuideProvider()
    p.solution = "重要假设不可截断"*160
    t = run(store,p,"解释惯性",strategy="auto",explain=True)[-1]["task"]
    assert t["guide_status"]=="long" and len(p.calls)==1 and t["answer"]==p.solution


def test_numbers_only_from_completed_body():
    raw = json.dumps(dict(GUIDE, why="判断能否被2整除，只需看余数是否为0。"))
    assert student_guide.parse(raw, "return n % 2 == 0")["why"].endswith("0。")
    with pytest.raises(ValueError):
        student_guide.parse(raw, "return n % 12 == 0")
    with pytest.raises(ValueError):
        student_guide.parse(raw, "return n % 2 == 10")
    with pytest.raises(ValueError):
        student_guide.parse(json.dumps(dict(GUIDE, why="要判断 n % 2 == 0。")), "return n % 2 == 0")


def test_guide_programming_instruction_and_privacy(store):
    p = GuideProvider()
    p.raw = json.dumps(dict(GUIDE, why="判断能否被2整除，只需看余数是否为0。"))
    p.solution = "判断是否整除。\\nreturn n % 2 == 0"
    t = run(store, p, "Python 判断奇偶", strategy="auto",explain=True)[-1]["task"]
    assert len(p.calls) == 3 and "边界情况" in p.calls[-1][0]["content"]
    assert t["answer"] == p.solution and "guide" in t


@pytest.fixture
def linked_books(store,monkeypatch):
    opened = []
    records = [
        ("a1", "first", "bookA.md", 1, "矩阵乘法满足结合律。"),
        ("a2", "first", "bookA.md", 2, "链式法则即外层导数乘以内层导数。"),
        ("b", "first", "bookB.md", 1, "链式法则在蓝色例子中的应用。"),
        ("foreign", "second", "bookC.md", 1, "第二门课的隐藏讲义。"),
    ]
    with store.write() as db:
        for ident, course, doc, page, body in records:
            db.execute("INSERT INTO citations VALUES(?,?,?,?,?,?,?,?)",
                       (store.owner,ident,course,"kb",doc,page,doc,""))
            db.execute("INSERT INTO lesson_pages VALUES(?,?,?,?)",(store.owner,ident,doc,body))

    def read(kb,doc,*args):
        opened.append(doc)
        return None,".md",b"fixture",doc

    monkeypatch.setattr(home_chat.course_files.sources,"_read",read)
    monkeypatch.setattr(home_chat.course_files.sources,"validate_citation",lambda *_: None)
    return opened


def smart(store, provider, ids, question, revision=0):
    frames = []
    asyncio.run(home_chat.converse(store,"first",provider,ident="session",revision=revision,
                                  question=question,materials=False,textbook_ids=ids,publish=frames.append))
    return frames[-1]["task"]


def test_bound_document_includes_other_pages_only_and_falls_back(store,linked_books):
    p = Multiple()
    t = smart(store, p, ["a1"], "请解释链式法则")
    assert t["model"]=="fake" and t["private"] and t["searched"]
    assert [r["ref"] for r in t["refs"]] == ["a2"]
    assert "优先依据下列教材" in p.calls[0][0]["content"]
    assert set(linked_books)=={"bookA.md"}
    miss = smart(store,p,["a1"],"熊猫最常吃什么食物",1)
    assert miss["searched"] and not miss["refs"] and "通用知识" in p.calls[-1][0]["content"]
    assert "外层导数" not in str(p.calls[-1]) and len(p.calls[-1])==2
    other = smart(store,p,["b"],"请解释链式法则",2)
    assert {r["ref"] for r in other["refs"]}=={"b"}
    assert "外层导数" not in str(p.calls[-1]) and "蓝色" in str(p.calls[-1])
    unbound = smart(store,p,[],"你好",3)
    assert unbound["model"]=="talk" and not unbound["searched"]
    assert "链式法则" not in str(p.calls[-1]) and len(p.calls[-1])==2


def test_selected_books_combined_without_off_course_material(store,linked_books):
    p = Multiple()
    t = smart(store,p,["a1","b"],"请解释链式法则")
    assert {r["ref"] for r in t["refs"]} == {"a2","b"}
    assert set(linked_books)=={"bookA.md","bookB.md"}


@pytest.mark.parametrize("selection", [["foreign"],["unknown"],["a1","foreign"]])
def test_rejects_bad_scope_before_access(store,linked_books,selection):
    p = Multiple()
    with pytest.raises(RevisionConflict):
        smart(store,p,selection,"你好")
    assert not linked_books and not p.calls


def test_no_binding_uses_server_routing_and_guide(store,linked_books):
    t = smart(store,GuideProvider(),[],"请解方程 3x+6=12")
    assert [r["model"] for r in t["trace"]] == ["logic","fake","talk"]
    assert t["guide"] == GUIDE and not linked_books and not t["refs"]
