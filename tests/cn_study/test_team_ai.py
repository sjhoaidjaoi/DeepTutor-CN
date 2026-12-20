"""06-P: model choices, trusted replay and course memory."""
import asyncio
import json

import pytest

from deeptutor.services.cn_study import team, team_ai, team_memory
from deeptutor.services.cn_study.store import RevisionConflict

Q = "求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。检查 Python 代码。"
CODE = "def square(x):\n    return x ^ 2"
MATH = "链式法则要求复合函数求导时将外层导数乘以内层导数。"


def run(flow, q=Q, code=CODE):
    return team.run(flow.store, flow.cid, q, [], 20, code)


class Model:
    def __init__(self):
        self.calls = []
        self.current = self.peak = 0
        self.graph = {"tasks": [{"role": r, "after": []} for r in ("code", "solve")]}
        self.reject = []
        self.wrong = False

    async def request(self, stage, packet):
        self.calls.append((stage, packet))
        self.current += 1
        self.peak = max(self.peak, self.current)
        await asyncio.sleep(0.02)
        self.current -= 1
        return {"plan": self.graph, "solve": {"values": [999 if self.wrong else 20]},
                "code": {"issue": "xor", "line": 2}, "review": {"reject": self.reject},
                "teacher": {"source": 1}}[stage]


@pytest.fixture
def model(flow, monkeypatch):
    flow.upload(MATH)
    m = Model()
    monkeypatch.setattr(team_ai, "provider", m)
    return m


def test_model_controls_parallel_wave_and_review(flow, model):
    out = run(flow)
    assert out["coordination"]["waves"] == [["code", "solve"]]
    assert model.peak == 2
    assert all(b["verified"] for b in out["branches"])
    assert [c[0] for c in model.calls] == ["plan", "code", "solve", "review"]
    assert "20" in json.dumps(model.calls[-1][1])
    assert flow.cid not in json.dumps(model.calls)


def test_replan_after_rejection_and_dependent_work(flow, model):
    model.graph["tasks"][1]["after"] = ["code"]
    model.reject = ["solve"]
    out = run(flow)
    assert model.peak == 1 and model.calls[2][1]["parents"]["code"]["issue"] == "xor"
    assert [c[0] for c in model.calls][-2:] == ["review", "solve"]
    assert out["coordination"]["retried"] == "solve"
    assert out["branches"][1]["verified"]


@pytest.mark.parametrize("graph", [
    [("exec", [])], [("code", [])], [("code", []), ("code", []), ("solve", [])],
    [("code", ["solve"]), ("solve", ["code"])], [("solve", ["fake"]), ("code", [])]
])
def test_invalid_graph_never_dispatches_tools(flow, model, graph):
    model.graph = {"tasks": [dict(role=r, after=a) for r, a in graph]}
    out = run(flow)
    assert len(model.calls) == 1 and out["coordination"]["mode"] == "fallback"
    assert "20" in out["branches"][0]["text"]


def test_wrong_consensus_uses_local_fact_and_no_false_mastery(flow, model):
    model.wrong = True
    out = run(flow)
    assert "999" not in str(out["branches"]) and "20" in out["branches"][1]["text"]
    assert not out["branches"][1]["verified"] and len(model.calls) == 5
    history = team_memory.history(flow.store, flow.cid)
    assert len(history) == 1 and CODE not in str(history)
    with flow.store.read() as db:
        for table in ("drills", "review_plans", "c1_events"):
            assert not db.execute("SELECT 1 FROM " + table).fetchone()


def test_native_binding_idempotent_and_scoped(flow, model, monkeypatch):
    # A valid receipt may contain the same digits as the rejected answer.
    from uuid import UUID
    receipts = iter([UUID("99900000-0000-4000-8000-000000000001"),
                     UUID("99900000-0000-4000-8000-000000000002")])
    monkeypatch.setattr(team_memory, "uuid4", lambda: next(receipts))
    result = run(flow)
    key = result["receipt"] + ".solve"
    save = team_memory.complete
    assert not save(flow.store, key, "chat", "结果为20")
    assert not save(flow.store, "a"*32 + ".solve", "deep_solve", "结果为20")
    assert save(flow.store, key, "deep_solve", "结果为20")
    original = team_memory.history(flow.store, flow.cid)
    assert not save(flow.store, key, "deep_solve", "结果为999")
    row = team_memory.history(flow.store, flow.cid)[0]
    assert [row] == original
    assert row["receipt"] == result["receipt"]
    assert row["native"] == {"solve": "数值与本地复算一致 20"}
    assert row["summary"]["solve"] == "复算结果 20"
    assert "结果为999" not in str(row)
    assert run(flow)["memory"][0]["sessions"] == 1


def test_revision_and_exam_hide_old_records(flow, model):
    receipt = run(flow)["receipt"]
    flow.ask("先测后讲，链式法则怎么用？")
    with pytest.raises(RevisionConflict):
        team_memory.history(flow.store, flow.cid)
    with pytest.raises(RevisionConflict):
        team_memory.complete(flow.store, receipt+".solve", "deep_solve", "结果为20")


def test_failure_no_model_leak(flow, model):
    async def fail(*_):
        raise RuntimeError("hidden_key")
    model.request = fail
    result = run(flow)
    assert "hidden_key" not in str(result)
    assert result["coordination"]["mode"] == "fallback"


def test_round_concurrency_seal_unknown_and_caps(tmp_path):
    from scripts.cn_study_collaboration import Round
    from scripts.cn_study_pilot import Stop

    budget = Round(tmp_path)
    tickets = [budget.reserve("llm") for _ in range(3)]
    with pytest.raises(Stop):
        budget.reserve("llm")
    with pytest.raises(Stop):
        Round(tmp_path).reserve("llm")
    for ticket in tickets:
        budget.finish(ticket, 4000, 1000)
    for _ in range(9):
        budget.finish(budget.reserve("llm"), 4000, 1000)
    assert budget.summary()["settled_list_price_micro"] == 192000
    with pytest.raises(Stop):
        budget.reserve("llm")
    with pytest.raises(Stop):
        budget.reserve("embedding")
    fresh = Round(tmp_path/"other")
    (fresh.root/"STOP").touch()
    with pytest.raises(Stop):
        fresh.reserve("llm")


def test_unverified_native_return_adds_revisit_not_a_grade(flow, model):
    result = run(flow)
    assert team_memory.complete(flow.store, result["receipt"]+".solve", "deep_solve", "结果为999")
    after = run(flow)
    assert after["memory"][0]["revisit"] == "链式法则"
    assert after["memory"][0]["weak"] == []
    history = team_memory.history(flow.store, flow.cid)
    returned = next(row for row in history if row["receipt"] == result["receipt"])
    assert returned["native"] == {"solve": "已返回，待核对"}
    assert "结果为999" not in str(history)
    for row in history:
        assert "999" not in str((row["summary"], row["native"], row["title"]))
    with flow.store.write() as db:
        db.execute("UPDATE courses SET revision=revision+1")
    assert not team_memory.history(flow.store, flow.cid)


def test_order_is_required_for_safe_elimination(flow):
    flow.upload("二分查找要求数组有序，使用左闭右开区间，每次缩小区间。")
    out = run(flow, "先讲解二分查找要求数组有序的原因，再出一道练习题。", "")
    explanation = out["branches"][0]["text"]
    assert "升序" in explanation and "中间" in explanation and "排除" in explanation
    assert "无序" in explanation


def test_private_mode_requires_separate_per_task_consent(flow, model):
    model.personal = True
    out = run(flow)
    assert out["coordination"]["mode"] == "local" and model.calls == []
    explicit = team.run(flow.store, flow.cid, Q, [], 20, CODE, use_model=True)
    assert explicit["coordination"]["mode"] == "model" and model.peak == 2
    run(flow)
    assert len(model.calls) == 4


def test_review_rejects_wrong_lecture_source_and_its_dependent(flow, model):
    flow.upload("二分查找要求数组有序，每次可缩小查找区间。", "额外讲义.md")
    model.graph = dict(tasks=[dict(role="teacher", after=[]), dict(role="practice", after=["teacher"])])
    async def choose(stage, packet):
        if stage == "plan":
            return model.graph
        if stage == "review":
            return {"reject": ["teacher"]}
        return {"source": 2}
    model.request = choose
    out = run(flow, "讲解链式法则和二分查找，再练习", "")
    assert not any(b["verified"] for b in out["branches"])


@pytest.mark.parametrize("mode", ["wrong_origin", "valid"])
def test_personal_session_restricts_local_origin(flow, model, mode, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from deeptutor.api.routers import practice

    model.personal = True
    model.browser_origin = "http://127.0.0.1:18992"
    monkeypatch.setattr(practice, "_doubts", lambda _: flow.store)
    monkeypatch.setattr(practice, "get_current_user", lambda: SimpleNamespace(id="local-admin"))
    app = FastAPI()
    app.include_router(practice.router)
    path = "/cn/v1/courses/{course_id}/team"
    with TestClient(app) as client:
        response = client.post(path.replace("{course_id}", flow.cid),
                               headers={"origin": model.browser_origin if mode=="valid" else "http://other"},
                               json=dict(question=Q, code=CODE, use_model=True))
    if mode == "valid":
        assert response.status_code == 200 and response.json()["coordination"]["mode"] == "model"
    else:
        assert response.status_code == 403 and not model.calls
