"""End-to-end local instruction with synthetic notes and graph counterexamples."""
import pytest

from deeptutor.services.cn_study import team

NOTE = "Dijkstra 适用于非负权有向图，每次确定当前距离最小的未确定节点并松弛出边，当目标节点被确定时可以停止。"
EDGES = "S→A=2、S→B=5、A→B=1、A→T=7、B→T=2"
QUESTION = f"在一个权重均为正的有向图中，已知 {EDGES}。请按 Dijkstra 算法逐步列出确定节点的顺序和当前距离，说明何时可以停止搜索到 T 的最短路。"


def test_graph_lesson_is_checked_and_replayable(flow):
    flow.upload(NOTE)
    data = team.run(flow.store, flow.cid, QUESTION, [], 15, "")
    branch = next(b for b in data["branches"] if b["role"] == "teacher")
    assert branch["verified"] and branch["status"] == "done"
    assert "S → A → B → T" in branch["text"] and "距离为 5" in branch["text"]
    assert len(branch["steps"]) >= 4 and "T=9" in branch["steps"][1]
    assert "T=5" in branch["steps"][2] and "停止" in branch["steps"][3]
    assert not data["plan"][0]["goal"]
    with flow.store.read() as db:
        assert db.execute("SELECT COUNT(*) FROM c1_events").fetchone()[0] == 0


@pytest.mark.parametrize("edges, expected", [
    ("S->T:9, S->B:0, B->T:3", "距离为 3"),
    ("S→B=3，T→B=1", "不可达"),
    ("S→T=-1", "负权"),
    ("S→T=7、S→T=1", "重复"),
    ("S→A=3、A→T=?", "边权"),
    ("S→T=2.5", "边权"),
])
def test_graph_variants(edges, expected):
    result = team.specialize("teacher", f"有向图 {edges}。用 Dijkstra 从 S 到 T 求最短路", "", [{"quote": NOTE}])
    assert expected in result["text"]
    assert (result["status"] == "done") == (expected in ("距离为 3", "不可达"))


def test_unverified_graph_does_not_claim_a_result():
    result = team.specialize("teacher", QUESTION, "", [{"quote": "Dijkstra 用于求最短路径。"}])
    assert result["status"] == "missing" and "距离为" not in result["text"]


def test_concurrent_registration_teaches_rollback_only_with_evidence(flow):
    flow.upload("选课事务并发时先读后写可能导致超额选课，使用原子更新在剩余名额大于零时扣减，以受影响行数为一判断成功。")
    q = "剩余名额为 1，两名学生在事务中先读取名额再写入，如何避免超额选课？请给出原子更新。"
    result = team.run(flow.store, flow.cid, q, [], 20, "")["branches"][0]
    assert "remaining > 0" in result["text"] and "回滚" in result["text"]
    assert "1 行" in result["text"] and "0 行" in result["text"]
    assert len(result["steps"]) >= 3

def test_final_check_replaces_incorrect_distance_and_rejects_conflicting_conditions():
    branch = dict(role="teacher", text="距离为 9。", steps=["第一次发现即结束"], status="done")
    team._verify([branch], QUESTION, [{"quote": NOTE}])
    assert branch["verified"] and "距离为 5" in branch["text"]
    assert branch["status"] == "recovered" and branch["evidence"] == [1]
    assert "第一次发现即结束" not in branch["steps"]
    unsafe = NOTE.replace("适用于非负权", "不适用于非负权")
    team._verify([branch], QUESTION, [{"quote": unsafe}])
    assert branch["status"] == "missing" and not branch["verified"]
    assert not branch["steps"] and not branch.get("evidence")


def test_mixed_examples_must_be_split():
    mixed = QUESTION + "并发事务如何避免超额选课？"
    result = team.specialize("teacher", mixed, "", [{"quote": NOTE}])
    assert result["status"] == "missing" and "拆开" in result["text"]


@pytest.mark.parametrize("contrary", [
    "Dijkstra 不适用于非负权有向图。",
    "Dijkstra 第一次发现目标节点就可以停止。",
])
def test_conflicting_supplement_is_not_silently_ignored(contrary):
    sources = [{"quote": NOTE}, {"quote": contrary}]
    result = team.specialize("teacher", QUESTION, "", sources)
    assert result["status"] == "missing" and "矛盾" in result["text"]
    assert "距离为 5" not in result["text"]


def test_registration_checks_both_affected_row_claims():
    sources = [
        {"quote": "选课事务并发时先读后写可能导致超额选课，使用原子更新在剩余名额大于零时扣减，以受影响行数为一判断成功。"},
        {"quote": "选课原子更新影响行数为 0 也算成功。"},
    ]
    result = team.specialize("teacher", "并发选课事务如何原子更新？", "", sources)
    assert result["status"] == "missing" and "矛盾" in result["text"]


def test_warning_about_negative_edges_is_compatible_with_nonnegative_condition():
    sources = [{"quote": NOTE}, {"quote": "Dijkstra 不允许负权边，不适用于负权图。"}]
    assert team.specialize("teacher", QUESTION, "", sources)["verified"]
