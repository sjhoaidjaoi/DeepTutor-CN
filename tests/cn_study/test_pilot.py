"""06-G. All external transports are replaced before an authorized mode is simulated."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import httpx
import pytest

from deeptutor.services.cn_study import pilot, pilot_team
from deeptutor.services.llm import request_budget as rb, usage_ledger
from scripts import cn_study_pilot as runner


def test_reservations_serial_and_persistent(tmp_path):
    def attempt(_):
        try:
            runner.Budget(tmp_path).reserve("llm")
            return True
        except runner.Stop:
            return False

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(attempt, range(5))) == 1
    with pytest.raises(runner.Stop):
        runner.Budget(tmp_path).reserve("embedding")


def test_both_limits_money_and_stop(tmp_path, monkeypatch):
    budget = runner.Budget(tmp_path)
    for kind, count in [("embedding", 20), ("llm", 40)]:
        for _ in range(count):
            ticket = budget.reserve(kind)
            budget.finish(ticket, 100, 0 if kind == "embedding" else 100)
        with pytest.raises(runner.Stop):
            budget.reserve(kind)
    assert budget.summary()["reserved_micro"] == 665000
    monkeypatch.setattr(runner, "CEILING", 15999)
    other = runner.Budget(tmp_path / "other")
    with pytest.raises(runner.Stop):
        other.reserve("llm")
    (other.root / "STOP").touch()
    with pytest.raises(runner.Stop):
        other.reserve("embedding")


@pytest.mark.parametrize("workspace", ["localhost", "ws-a@host", "ws-1/path", "ws-1.cn-beijing", "llm-x\n"])
def test_invalid_host(workspace):
    with pytest.raises(runner.Stop):
        runner.endpoint(workspace)


def test_offline_guard(tmp_path):
    with pytest.raises(runner.Stop):
        asyncio.run(runner.Client(tmp_path, "llm-test", "unused").embed(["模拟"]))
    assert runner.Budget(tmp_path).summary()["reserved_micro"] == 0


def test_semantic_ranking_and_refusal():
    with pytest.raises(ValueError):
        pilot.vector([0.0] * pilot.DIM)
    with pytest.raises(ValueError):
        pilot.vector([float("nan")] * pilot.DIM)
    with pytest.raises(ValueError):
        pilot.vector([1.0])
    x, y = [1] + [0]*(pilot.DIM-1), [0, 1] + [0]*(pilot.DIM-2)
    assert pilot.rank(x, {"pop": y, "full": x})[0][0] == "full"
    assert pilot.accept("full", pilot.rank(x, {"pop": y})) is False
    assert pilot.accept("none", pilot.rank(x, {"pop": x})) is False
    assert pilot.accept("pop", pilot.rank(x, {"pop": x, "full": x})) is False


def synthetic_payload(body):
    # Oracle for protocol tests only. This cannot measure ranking or language quality.
    intents = dict(pilot.QUESTIONS)
    if body["model"] == pilot.EMBED:
        texts = {v: k for k, v in pilot.PASSAGES.items()} | intents
        def embedding(text):
            position = [*pilot.PASSAGES, "none"].index(texts[text])
            return [float(i == position) for i in range(pilot.DIM)]
        return dict(data=[dict(index=i, embedding=embedding(t))
                          for i, t in reversed(list(enumerate(body["input"])))])
    assert body["model"] == pilot.CHAT and body["max_tokens"] == 1000
    assert body["enable_thinking"] is False
    material = json.loads(body["messages"][1]["content"])
    query = material["问题"]
    if isinstance(query, list):
        result = dict(intents=list(intents.values()))
    else:
        focus = intents[query]
        result = dict(quote=pilot.PASSAGES[focus], lesson="从初始状态开始，逐步检查操作的边界。",
                      focus=focus, n=42, review="复习时先画出边界，再尝试改变输入。", ok=True,
                      answer=pilot.example(focus, 42)["answer"])
    return dict(choices=[dict(message=dict(content=json.dumps(result)), finish_reason="stop")])


@pytest.fixture
def transport(tmp_path, monkeypatch):
    calls = []
    async def send(self, request):
        assert request.url.host == "llm-test.cn-beijing.maas.aliyuncs.com"
        assert request.url.path in ("/compatible-mode/v1/chat/completions", "/compatible-mode/v1/embeddings")
        body = json.loads(request.content)
        calls.append(body)
        output = 10 if body["model"] == pilot.CHAT else 0
        data = dict(model=body["model"], usage=dict(prompt_tokens=30, completion_tokens=output,
                                                    total_tokens=30+output))
        data.update(synthetic_payload(body))
        return httpx.Response(200, json=data)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "current_day", lambda: runner.PRICED_DATE)
    monkeypatch.setattr(usage_ledger, "ledger_path", lambda: tmp_path / "usage.sqlite3")
    for key, value in dict(DEEPTUTOR_MODEL_RUNTIME_MODE="live_test", DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="1",
                           DEEPTUTOR_MODEL_BUDGET_LIVE_MAX_CALLS="60",
                           DEEPTUTOR_MODEL_BUDGET_ENABLED="1").items():
        monkeypatch.setenv(key, value)
    return runner.Client(tmp_path, "llm-test", "sk-test-local"), calls


def test_http_pipeline_and_usage(transport, tmp_path, monkeypatch):
    client, calls = transport
    data = asyncio.run(pilot_team.evaluate(client))
    data["origin"] = "simulation"
    assert pilot_team.metrics(data) == dict(samples=10, relevant=8, unrelated=2, intent=10, top1=8,
                                            top3=8, refused=2, grounded=8, verified=8, baseline_quote=8)
    assert len(calls) == 44
    assert client.budget.summary() == dict(llm=33, embedding=11, pending=0, reserved_micro=541750,
                                            settled_list_price_micro=4785)
    with sqlite3.connect(rb.budget_path()) as db:
        assert db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 44
    path = tmp_path / "result.json"
    path.write_text(json.dumps(data))
    monkeypatch.setenv("DEEPTUTOR_CN_PILOT_FILE", str(path))
    for q, focus in pilot.QUESTIONS:
        value = pilot.sample(q)
        if focus == "none":
            assert value is None
        else:
            assert value["focus"] == focus
            assert pilot.sample(q, page=pilot.PASSAGES[focus]) == value
            assert pilot.sample(q, page="课程大纲") is None
    data["origin"] = "bailian"
    path.write_text(json.dumps(data))
    assert pilot.sample(pilot.QUESTIONS[0][0]) is None
    data["origin"] = "simulation"
    data["cases"][0]["card"]["quote"] = "虚构来源不能引用"
    path.write_text(json.dumps(data))
    assert pilot.sample(pilot.QUESTIONS[0][0]) is None


@pytest.mark.parametrize("fault", ["timeout", "usage", "model", "redirect", "tokens"])
def test_uncertain_cost_halts(transport, monkeypatch, fault):
    client, _ = transport
    calls = []
    async def fail(self, request):
        calls.append(True)
        if fault == "timeout":
            raise httpx.ReadTimeout("test")
        return httpx.Response(302 if fault == "redirect" else 200, headers={"Location":"https://invalid.test/"},
                              json=dict(model="other" if fault == "model" else pilot.EMBED,
                                        usage={} if fault == "usage" else
                                        dict(prompt_tokens=3000, total_tokens=3000)))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fail)
    for _ in range(2):
        with pytest.raises((httpx.ReadTimeout, runner.Stop, KeyError)):
            asyncio.run(client.embed(["模拟"]))
    assert len(calls) == 1 and client.budget.summary()["pending"] == 1


def test_blind_rerank_only_for_unverified_candidates():
    first = [1, 0]+[0]*(pilot.DIM-2)
    second = [0, 1]+[0]*(pilot.DIM-2)
    query = [.8, .6]+[0]*(pilot.DIM-2)
    row = dict(id=0, query=query, intent="pop", accepted=False)
    data = dict(documents={"mixed":first, "pop":second}, cases=[row])
    class Fake:
        async def ask(self, role, instruction, material):
            if role == "资料复核员":
                assert set(material) == {"问题", "段落"}
            return dict(quote=pilot.PASSAGES["pop"], focus="pop", lesson="空栈不会继续删除元素。",
                        review="每一步都检查是否为空。", n=52, ok=True, answer="52,EMPTY")
    asyncio.run(pilot_team.recover(Fake(), data))
    assert row["card"]["n"] == 52
    assert row["accepted"]
    row["rerank"]["quote"] = "引用不一致"
    assert not pilot.grounded(row, pilot.rank(query, data["documents"]))


def test_guided_verifier_has_no_solution_or_access_to_user_data():
    row = dict(id=0, intent="pop", accepted=True, discarded=True, query=[1]+[0]*(pilot.DIM-1))
    data = dict(cases=[row], documents={"pop":row["query"]})
    calls = []
    class Fake:
        async def ask(self, role, instruction, material):
            calls.append(role)
            assert "34,EMPTY" not in str(material)
            if role == "栈教学员":
                return dict(lesson="没有元素时会返回空标记。", review="逐次记录每一步的弹出结果。")
            return dict(rows=[dict(ok=True, answer="34,EMPTY")])
    asyncio.run(pilot_team.guided(Fake(), data))
    assert len(calls) == 2 and row["bounded_example"] and row["card"]["n"] == 34
