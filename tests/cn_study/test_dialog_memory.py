import asyncio
from contextlib import contextmanager
import json
from types import SimpleNamespace

import pytest

from scripts import joint_model as joint
from tests.cn_study.test_answer_math import exercise
from tests.cn_study.test_photo_qa import qa, store, linked_books  # noqa: F401


def run(monkeypatch, question, **data):
    prompts = []
    async def provider(client, prompt, images, send):
        prompts.append(prompt)
        if "匿名" in prompt:
            return "按题意逐步说明"
        return '{"answer":"解法","values":[0]}'

    async def specialist(model, messages, callback):
        prompts.append(messages[-1]["content"])
        assert sum(len(m["content"].encode()) for m in messages) <= 3650
        return '{"answer":"解法","values":[0]}'

    monkeypatch.setattr(joint, "qwen", provider)
    client = SimpleNamespace(ark=SimpleNamespace(models=list(joint.ark.RATES)), specialist=specialist)
    packet = dict(question=question, topic="", image=None, quotes="")
    packet.update(data)
    return asyncio.run(joint.collaborate(client, packet, lambda _: None)), prompts


def test_graph_explains_intermediate_counts(monkeypatch):
    result, _ = run(monkeypatch, "给出详细的解题步骤", graph=exercise())
    text = result["answer"]
    assert "v2→v1→v5" in text and "v2→v3→v5" in text
    assert "4 + 8 + 4 + 8 + 8" in text and "**32**" in text
    assert "2 + 2 + 2 + 2 + 4" in text and "**12**" in text
    assert "对角线" in text and "最后一步" in text
    assert "4,8,4,8,8" in result["verified"]


def test_do_not_publish_rejected_calculations(monkeypatch):
    async def provider(client, prompt, images, send):
        if "匿名" in prompt:
            return "各行合计为 4 + 8 + 4 + 8 + 8 = 32。"
        return '{"answer":"32","calc":["4+8+4+8+8"]}'

    async def specialist(model, messages, callback):
        return '{"answer":"32","calc":["3+8+3+8+10"]}'

    monkeypatch.setattr(joint, "qwen", provider)
    client = SimpleNamespace(ark=SimpleNamespace(models=list(joint.ark.RATES)), specialist=specialist)
    packet = dict(question="为什么是32？", topic="", image=None, quotes="")
    answer = asyncio.run(joint.collaborate(client, packet, lambda _: None))["answer"]
    assert "3+8+3+8+10" not in answer and "32" in answer


def test_graph_scope_and_short_answer(monkeypatch):
    answer, _ = run(monkeypatch, "只讲第3问，给出详细步骤", graph=exercise())
    assert "4 + 8 + 4 + 8 + 8" in answer["answer"] and "可达矩阵" not in answer["answer"]
    short, _ = run(monkeypatch, "只要答案", graph=exercise())
    assert "**32**" in short["answer"] and "邻接矩阵" not in short["answer"]


def test_arithmetic_shows_common_denominator(monkeypatch):
    result, _ = run(monkeypatch, "计算 1/3+2/5")
    assert all(term in result["answer"] for term in ["5/15", "6/15", "11/15"])


def test_recent_turn_reaches_every_solver_and_reviewer(monkeypatch):
    history = [dict(question="图中的通路", topic="有向边 v1→v5", answer="共有32条")]
    result, prompts = run(monkeypatch, "为什么这么多？", history=history)
    assert len(prompts) == 4
    for prompt in prompts:
        assert all(term in prompt for term in ["为什么这么多", "v1→v5", "共有32条"])


@pytest.mark.parametrize("book", ["", "a1"])
def test_follow_up_scoped_to_one_dialog_and_book(qa, book):
    c, model, data = qa
    calls = []
    @contextmanager
    def team(progress):
        def exchange(**packet):
            calls.append(packet)
            if packet["kind"] == "read":
                return {"answer":"链式法则的复合函数"}
            return {"answer":"外层导数乘内层导数 [1]", "roles":["核验"]}
        yield exchange
    model.team = team

    def ask(**params):
        r = c.post("photo-question", headers={"x-study-joint":"confirmed"}, json={**data, **params})
        return json.loads(r.text.splitlines()[-1])["result"]

    first = ask(book=book, question="讲一下")
    token = first["continuation"]
    second = ask(image="", book=book, question="为什么要乘？", continuation=token)
    assert second["mode"] == first["mode"]
    assert calls[-1]["history"][0]["topic"] == "链式法则的复合函数"
    assert "外层导数乘内层导数" in calls[-1]["history"][0]["answer"]
    assert "base64" not in json.dumps(calls[-1]["history"])
    third = ask(image="", book=book, question="换个例子呢", continuation=second["continuation"])
    assert len(calls[-1]["history"]) == 2
    ask(image="", book="" if book else "a1", question="链式法则", continuation=third["continuation"])
    assert not calls[-1].get("history")
    ask(image="", book=book, question="链式法则")
    assert not calls[-1].get("history")
