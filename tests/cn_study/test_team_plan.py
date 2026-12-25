"""A1–A3. Synthetic material only. No access to sealed items."""
import pytest

from deeptutor.services.cn_study import course_files, recall, team

BINARY = "二分查找依赖有序序列，比较中点后缩小区间。"
STACK = "栈遵守后进先出原则，非空才允许出栈。"
QUESTION = "比较二分查找和出栈的前提，如何缩小区间？"


def pair(flow, second):
    flow.upload(BINARY)
    cid = flow.store.course_change("", 0, "create", dict(course="数据结构", term="秋"))
    course_files.upload(flow.store, cid, 1, "讲义.md", second.encode())
    return cid, team.run(flow.store, flow.cid, QUESTION, [cid], 20, "")


@pytest.mark.parametrize("text", [STACK, "栈遵守后进先出原则。"])
def test_same_filename_and_missing_premise(flow, text):
    other, data = pair(flow, text)
    plans = {p["course_id"]: p for p in data["plan"]}
    a, b = plans[flow.cid], plans[other]
    assert a["minutes"] + b["minutes"] == 20
    assert "有序" in a["title"] and "区间" in a["title"]
    assert a["goal"] == "binary"
    for row, quote in [(a, BINARY), (b, text)]:
        for i in row["evidence"]:
            src = data["sources"][i - 1]
            assert src["course_id"] == row["course_id"]
            assert src["ref"] == row["ref"] and src["quote"] == quote
            assert src["filename"].endswith("讲义.md") and src["page"] == 1
            assert "digest" not in src
    if text == STACK:
        assert "出栈" in b["title"] and "非空" in b["title"]
        assert (b["goal"], b["focus"]) == ("stack", "pop")
        assert a["evidence"] and b["evidence"] and a["ref"] != b["ref"]
    else:
        assert "补充" in b["title"] and not b["goal"] and not b["evidence"]
        assert not b["ref"]
    with flow.store.read() as db:
        for table in ("drills", "c1_events", "review_plans"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0



def schedule(*quotes, question="讲解二分查找和出栈条件"):
    course = dict(id="one", course="算法", memory=dict(
        weak={}, due=[], ready=[], attempts=0, recent=0, pending=0))
    sources = [dict(quote=q, course_id="one", ref=f"ref-{i}", filename="讲义.md", page=2)
               for i, q in enumerate(quotes)]
    return team._schedule([course], 8, sources, question=question)["plan"][0]


def test_second_passage_wins_over_a_heading_and_unrelated_goal():
    row = schedule("链式法则与求导的教程。", BINARY)
    assert row["ref"] == "ref-1" and row["evidence"] == [2]
    assert row["goal"] == "binary" and not row["focus"]
    assert row["minutes"] == 8


def test_partial_support_and_split_proof():
    premise = "二分查找的前提是数组有序。"
    row = schedule(premise)
    assert row["goal"] == "binary" and "区间" not in row["title"] and "区间" in row["gap"]
    # Another course or a bare sentence about an interval cannot supply the missing method.
    row = schedule(premise, "比较中点以后缩小范围。")
    assert row["evidence"] == [1] and row["gap"]
    row = schedule(premise, "二分搜索每次将区间减半。")
    assert row["evidence"] == [1, 2] and row["ref"] == "ref-0" and not row["gap"]


@pytest.mark.parametrize("quote", [
    "二分查找并不需要有序数组。",
    "二分查找无需排序，也可处理无序数据。",
    "二分查找是否要求有序？",
    "二分查找与有序序列的关系尚未说明。",
    "二分查找要求数据有序的说法是错误的。",
    "出栈的前提是什么？",
    "空栈也允许出栈。",
    "只有栈非空才允许出栈吗？",
    "后进先出描述的是操作的先后顺序。",
])
def test_rejects_unproven_claims(quote):
    row = schedule(quote)
    assert row["gap"] and row["evidence"] == [] and not row["goal"] and not row["ref"]


def test_disagreement_disables_handoff_for_both_courses(flow):
    _, data = pair(flow, "二分查找不要求数组有序。")
    assert all(not row["goal"] and row["gap"] for row in data["plan"])


def test_real_ranking_does_not_lose_the_condition_behind_headings(flow):
    flow.upload("二分查找算法导论。\n二分查找算法概述。\n二分查找算法术语。\n" + BINARY)
    result = team.run(flow.store, flow.cid, "复习二分查找算法", [], 18, "")
    row = result["plan"][0]
    assert row["goal"] == "binary" and not row["gap"]
    assert result["sources"][row["evidence"][0] - 1]["quote"] == BINARY


def test_question_scope_avoids_a_different_algorithm():
    row = schedule(STACK, question="二分查找必须有序吗？")
    assert not row["goal"] and not row["evidence"] and row["gap"]


@pytest.mark.parametrize("quote", [
    "执行出栈操作前栈不能为空。",
    "空栈不能出栈，应先检查元素数量。",
    "只有栈非空时才可以弹出栈顶元素。",
])
def test_stack_wording(quote):
    row = schedule(quote)
    assert row["goal"] == "stack" and row["focus"] == "pop"
    assert row["ref"] == "ref-0" and row["evidence"] == [1]


def test_repair_text_never_uses_injected_solution(flow, monkeypatch):
    flow.upload("链式法则要求复合函数求导时将外层导数乘以内层导数。")
    original = team.specialize

    def wrong(*args):
        return dict(original(*args), text="结果为999", steps=["伪造的推导 999"])

    monkeypatch.setattr(team, "specialize", wrong)
    result = team.run(flow.store, flow.cid, "求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。", [], 18, "")
    solve = result["branches"][0]
    assert solve["status"] == "recovered" and "20" in solve["text"]
    assert "999" not in str(solve) and "伪造的推导" not in str(result)


def test_recall_and_plan_select_the_same_passage(flow):
    flow.upload("链式法则是复合函数求导的基本法则，应用时注意内层导数。", "第一份.md")
    flow.upload(BINARY, "第二份.md")
    courses = team._snapshot(flow.store, [flow.cid])
    sources = sorted(courses[0]["rows"], key=lambda r: r["filename"].endswith("第二份.md"))
    for source in sources:
        source["course_id"] = flow.cid
    result = team._schedule(courses, 20, sources, question="二分查找的前提")
    result["sources"] = sources
    row = result["plan"][0]
    assert row["ref"] == sources[1]["ref"]
    payload = {"actions": {flow.cid: row}}
    recall.attach(payload, courses, result)
    assert payload["recall"][flow.cid]["ref"] == row["ref"]


def test_long_document_keeps_evidence_on_the_correct_page():
    base = dict(course_id="one", filename="材料.pdf", section="算法", formula=False)
    rows = [dict(base, ref=str(i), page=i, digest="v1", quote="本页列出二分查找的练习目录。")
            for i in range(1, 102)]
    rows[-1]["quote"] = BINARY
    found = team._rank([dict(id="one", course="算法", rows=rows)], "二分查找的有序条件和区间")
    assert found[0]["ref"] == "101" and found[0]["page"] == 101
    assert found[0]["quote"] == BINARY


def test_plan_alias_is_counted_as_exposure_in_other_courses(flow):
    from deeptutor.services.cn_study import training
    flow.upload("折半查找依赖有序序列，比较中点后缩小区间。")
    other = flow.store.course_change("", 0, "create", dict(course="算法基础", term="秋"))
    data = team.run(flow.store, flow.cid, "折半查找如何缩小区间？", [], 10, "")
    assert data["plan"][0]["goal"] == "binary"
    with flow.store.read() as db:
        assert training._exposures(db, (flow.store.owner, other)).get("binary")
    assert data["memory"][0]["retest_after"] is not None


def test_do_not_read_an_unrelated_algorithm_as_the_requested_topic():
    row = schedule("二分查找依赖有序序列。", question="Dijkstra 怎样确定最短路径？")
    assert not row["goal"] and not row["evidence"]


@pytest.mark.parametrize("index, full, incomplete", [
    (0, "选课事务并发时先读后写可能导致超额选课，使用原子更新在剩余名额大于零时扣减，以受影响行数为一判断成功。",
        "选课表记录学生的选课时间和剩余名额。"),
    (1, "Dijkstra 适用于非负权有向图，每次确定当前距离最小的未确定节点并松弛出边，当目标节点被确定时可以停止。",
        "Dijkstra 用于求有向图中的最短路径。"),
])
def test_teammate_questions_remain_grounded(flow, index, full, incomplete):
    # Freeze D's two original prompts so edits to the handoff notes cannot change the cases.
    question = (
        "一张选课表的剩余名额为 1。两名学生各自在事务中先读取名额，再扣减并写入选课记录。"
        "请画出一种超额选课的执行顺序，并给出一条原子更新语句和应用判断是否选课成功的条件。",
        "在一个权重均为正的有向图中，已知 `S→A=2`、`S→B=5`、`A→B=1`、`A→T=7`、`B→T=2`。"
        "请按 Dijkstra 算法逐步列出确定节点的顺序和当前距离，说明何时可以停止搜索到 `T` 的最短路。",
    )[index]
    flow.upload(full)
    other = flow.store.course_change("", 0, "create", dict(course="导读", term="秋"))
    course_files.upload(flow.store, other, 1, "讲义.md", incomplete.encode())
    result = team.run(flow.store, flow.cid, question, [other], 20, "")
    plans = {row["course_id"]: row for row in result["plan"]}
    a, b = plans[flow.cid], plans[other]
    assert not b["goal"] and b["gap"] and not b["evidence"]
    assert not a["goal"] and a["evidence"] and not a["gap"]
    assert ("受影响行数" if index == 0 else "松弛") in a["title"]
    assert result["sources"][a["evidence"][0] - 1]["quote"] == full


def test_graph_guidance_cannot_use_negated_stopping_rule():
    row = schedule("Dijkstra 面向非负权图，选择距离最小节点做松弛，但目标节点确定后不能停止。",
                   question="Dijkstra 怎样求最短距离？")
    assert not row["goal"] and not row["evidence"] and row["gap"]
