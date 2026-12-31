import asyncio
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from scripts import joint_model as joint
from tests.cn_study.test_photo_qa import qa, store, linked_books  # noqa: F401


@pytest.mark.parametrize("photo", [True, False])
@pytest.mark.parametrize("book", ["", "a1"])
def test_question_stream_and_retrieval(qa, linked_books, book, photo):
    c, model, data = qa
    logs = []

    @contextmanager
    def team(progress):
        def exchange(**packet):
            logs.append(packet)
            if packet["kind"] == "read":
                return {"answer":"链式法则"}
            progress("正在核验")
            return {"answer":"外层导数 [1]" if book else "通用解答", "roles":["核验"]}
        yield exchange

    model.team = team
    data.update(book=book)
    if not photo:
        data.update(image="", question="链式法则是什么？")
    response = c.post("photo-question", headers={"x-study-joint":"confirmed"}, json=data)
    frames = [json.loads(line) for line in response.text.splitlines()]
    assert frames[-2]["stage"] == "正在核验"
    result = frames[-1]["result"]
    assert result["mode"] == ("textbook" if book else "general")
    assert bool(result.get("recognized")) == photo
    assert bool(logs[-1]["image"]) == photo
    assert len(logs) == 1 + photo
    if book:
        assert "外层导数" in logs[-1]["quotes"] and "蓝色" not in logs[-1]["quotes"]
        assert result["refs"][0]["page"] == 2
    else:
        assert not linked_books and not logs[-1]["quotes"] and result["refs"] == []


def test_joint_no_empty_input_or_scope_downgrade(qa):
    c, model, data = qa
    data.update(image="")
    assert c.post("photo-question", headers={"x-study-joint":"confirmed"}, json=data).status_code == 400
    data.update(question="示例")
    assert c.post("photo-question", json=data).status_code == 415

    @contextmanager
    def team(progress):
        yield lambda **packet: pytest.fail("must not send")
    model.team = team
    data.update(book="deleted")
    assert c.post("photo-question", headers={"x-study-joint":"confirmed"}, json=data).json()["error"] == 409


def test_independent_solutions_then_comparison(monkeypatch):
    calls=[]
    gate=asyncio.Event()
    async def generate(name,prompt):
        assert all(x not in prompt for x in ("稿甲","稿乙","稿丙"))
        assert "知识点" in prompt
        calls.append(name)
        if len(calls)==3:
            gate.set()
        await asyncio.wait_for(gate.wait(),timeout=1)
        return json.dumps(dict(answer={"q":"稿丙",joint.ark.DEEPSEEK:"稿甲",joint.ark.DOUBAO:"稿乙"}[name],calc=["4*6"]))

    async def specialist(model,messages,publish):
        assert sum(len(m["content"].encode()) for m in messages)<=3650
        return await generate(model,messages[-1]["content"])

    async def reply(client,packet,publish):
        if "匿名" in packet["prompt"]:
            assert all(x in packet["prompt"] for x in ("稿甲","稿乙","稿丙","24"))
            return {"answer":"计算结果24 [1]"}
        return {"answer":await generate("q",packet["prompt"])}

    monkeypatch.setattr(joint.managed,"reply",reply)
    client=SimpleNamespace(ark=SimpleNamespace(models=list(joint.ark.RATES)),specialist=specialist)
    result=asyncio.run(joint.collaborate(client,dict(question="求乘积",topic="题目",quotes="知识点"*800,image="test"),lambda _:None))
    assert len(calls)==3
    assert "4*6 = 24" in result["answer"]


def test_shared_budget(tmp_path):
    ledger = joint.JointBudget(tmp_path)
    for model in joint.ark.RATES:
        ledger.finish_ark(ledger.reserve("llm", model), model, 200, 100)
    assert ledger.available() == 38
    assert ledger.summary()["pending"] == 0
    (tmp_path/"STOP").touch()
    with pytest.raises(joint.pilot.Stop):
        ledger.reserve("llm",joint.ark.DEEPSEEK)


def test_workspace_counts_past_daily_limits_and_preserves_stop(tmp_path):
    ledger = joint.JointBudget(tmp_path, usage_only=True)
    for _ in range(42):
        ticket = ledger.reserve("llm", joint.ark.DOUBAO)
        ledger.finish_ark(ticket, joint.ark.DOUBAO, 4000, 1000)
    token = joint.managed.reservation.set(80000)
    try:
        ledger.finish(ledger.reserve("llm"), 1000, 500)
    finally:
        joint.managed.reservation.reset(token)
    assert ledger.available() is None and ledger.summary()["llm"] == 43
    assert ledger.summary()["settled_list_price_micro"] > joint.pilot.CEILING
    assert ledger.summary()["pending"] == 0
    with pytest.raises(joint.pilot.Stop):
        joint.JointBudget(tmp_path).reserve("llm", joint.ark.DOUBAO)
    (tmp_path / "STOP").touch()
    with pytest.raises(joint.pilot.Stop):
        ledger.reserve("llm", joint.ark.DOUBAO)


@pytest.mark.parametrize("failures", [1, 2])
def test_network_interruption_only_retries_review_once(monkeypatch, failures):
    calls = []
    async def specialist(model, messages, publish):
        calls.append(model)
        return json.dumps(dict(answer="方法"))

    async def audit(client, packet, publish):
        if "匿名" not in packet["prompt"]:
            return {"answer":json.dumps(dict(answer="独立答案"))}
        calls.append("audit")
        if calls.count("audit") <= failures:
            raise joint.httpx.ReadError("test")
        return {"answer":"方法"}

    monkeypatch.setattr(joint.managed, "reply", audit)
    client = SimpleNamespace(ark=SimpleNamespace(models=list(joint.ark.RATES)), specialist=specialist)
    packet = dict(question="解题", topic="", quotes="", image=None)
    run = joint.collaborate(client, packet, lambda _: None)
    if failures == 2:
        with pytest.raises(joint.httpx.ReadError):
            asyncio.run(run)
    else:
        assert asyncio.run(run)["answer"] == "方法"
    assert calls.count("audit") == 2
    assert all(calls.count(model) == 1 for model in joint.ark.RATES)


def test_read_and_correct_before_solving(qa):
    c, model, data = qa
    seen = []

    @contextmanager
    def team(progress):
        def exchange(**packet):
            seen.append(packet)
            return {"answer": "原题" if packet["kind"] == "read" else "解答"}
        yield exchange

    model.team = team
    headers = {"x-study-joint": "confirmed"}

    def post(**fields):
        return c.post("photo-question", headers=headers, json={**data, **fields})

    first = json.loads(post(transcribe=True).text.splitlines()[-1])["result"]
    assert first == {"mode": "transcript", "recognized": "原题", "refs": [], "answer": ""}
    assert [p["kind"] for p in seen] == ["read"]
    last = json.loads(post(checked="已核对题干").text.splitlines()[-1])["result"]
    assert last["recognized"] == seen[-1]["topic"] == "已核对题干"
    assert [p["kind"] for p in seen] == ["read", "solve"]
    assert seen[-1]["image"] and last["continuation"]
    for bad in (dict(image="", transcribe=True), dict(checked=" "), dict(checked="a" * 3001),
                dict(transcribe=1), dict(transcribe=True, checked="冲突")):
        assert post(**bad).status_code == 400
    assert c.post("photo-question", json={**data, "transcribe": True}).status_code == 400
    assert len(seen) == 2


@pytest.mark.parametrize("style", ["hint", "steps"])
def test_guidance_uses_real_solver_without_polluting_student_text(qa, style):
    c, model, data = qa
    logs = []

    @contextmanager
    def team(progress):
        def exchange(**packet):
            logs.append(packet)
            return {"answer": "提示：先画出切线。\n分步推导"}
        yield exchange

    model.team = team
    headers = {"x-study-joint": "confirmed"}
    data.update(image="", question="求导", guidance=style)
    frames = c.post("photo-question", headers=headers, json=data).text.splitlines()
    result = json.loads(frames[-1])["result"]
    assert ("提示" if style == "hint" else "分步") in logs[-1]["question"]
    assert result.get("hint") == ("先画出切线。" if style == "hint" else None)
    data.update(continuation=result["continuation"], guidance="auto", question="继续")
    c.post("photo-question", headers=headers, json=data)
    assert logs[-1]["history"][-1]["question"] == "求导"
    data["guidance"] = "unknown"
    assert c.post("photo-question", headers=headers, json=data).status_code == 400
