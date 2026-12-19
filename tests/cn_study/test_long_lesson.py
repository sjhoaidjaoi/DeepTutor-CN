"""Local 06-N development cases, independent of the reserved evaluation set."""
from types import SimpleNamespace
from time import time_ns

import pytest

from deeptutor.services.cn_study import coach, lesson_agents, open_practice, training

GUIDE = [
    "栈在栈顶执行入栈和出栈操作，特点是后进先出。",
    "队列在队尾入队，在队首出队，先入先出。",
    "二分查找要求数组有序，每轮通过中间值排除一半。",
    "归并排序先拆分数组，再合并有序子数组。",
]
QUERY = "（1）栈的入栈和出栈在哪里操作？（2）队列如何入队和出队？（3）二分查找要求什么前提？（4）归并排序如何合并数组？"


def test_four_questions_linked_to_original_order(flow):
    flow.upload("\n".join(GUIDE))
    t = flow.ask(QUERY)
    assert t["state"] == "ready"
    parts = t["mission"]["parts"]
    assert [t["sources"][p["ref"] - 1]["quote"] for p in parts] == GUIDE
    assert [s["ref"] for s in t["steps"]] == [1, 2, 3, 4]
    assert all(p["mode"] for p in parts)
    assert sum(item["minutes"] for item in t["plan"]) == t["minutes"]


def test_missing_part_is_identified(flow):
    flow.upload("\n".join(GUIDE[:3]))
    t = flow.ask(QUERY.replace("归并排序如何合并数组","光合作用如何产生氧气"))
    assert t["state"] == "missing"
    assert t["mission"]["missing"] == [4]
    assert "lesson" not in t


def test_bounded_and_no_false_decimal_split():
    assert not coach.mission("若 a=1.2，求 f(1) 和 f(2) 的差。", 9)["parts"]
    assert len(coach.mission("1. 分析有序数组 2. 解释二分查找 3. 说明区间变化", 9)["parts"]) == 3
    assert coach.mission("；".join(["怎样使用栈顶"] * 7),9)["overflow"]


def test_search_prepares_corpus_once(monkeypatch):
    from deeptutor.services.cn_study import personal
    rows = [dict(quote=q) for q in GUIDE] + [dict(quote=f"零散干扰材料{i}。") for i in range(510)]
    calls = []
    original = lesson_agents.features
    def count(text):
        calls.append(text)
        return original(text)
    monkeypatch.setattr(lesson_agents, "features", count)
    personal.candidates(dict(question=QUERY, mission=coach.mission(QUERY,12)), rows, lesson_agents.search)
    assert calls.count(rows[-1]["quote"]) == 1


def test_corrected_needs_unaided_recall(flow):
    flow.upload("矩阵乘法规则是左矩阵对应行与右矩阵对应列进行点积，即对应元素乘积求和。")
    flow.ask("矩阵乘法如何计算？")
    flow("subjective")
    flow("submit", answer="左行右列对应相乘")
    flow("revise")
    t=flow("submit",answer="左行右列对应相乘求和")
    assert t["correct"] and t["profile"]["fixed"] == 1
    assert t["profile"]["recheck"] == 1
    with flow.store.read() as db:
        ctx=SimpleNamespace(db=db,scope=(flow.store.owner,flow.cid),now=time_ns()//1000000)
        assert training._corrections(ctx, [], lambda _:True)["entry"] == (1,"corrected")
        passed=dict(condition="entry",status="closed",excluded=False,closed=ctx.now,correct=True,eligible=True)
        assert not training._corrections(ctx,[passed],lambda _:True)
        for detail in (dict(helped=True),dict(pending_review=True),dict(eligible=False)):
            assert training._corrections(ctx,[dict(passed,**detail)],lambda _:True)
    assert "无提示" in flow.ask("矩阵乘法如何计算？")["plan"][-1]["title"]


@pytest.mark.parametrize("skill,answer,expected",[
    ("chain","外层导数和内层导数不是相加，而是相乘。","pass"),
    ("chain","外层导数与内层导数相乘，不可以相除。","pass"),
    ("entry","左矩阵行和右矩阵列对应相乘，不用求和。","conflict"),
    ("energy","速度平方非负，动能非负，速度为零时动能也为零。","pass"),
])
def test_rules(skill,answer,expected):
    assert open_practice.grade(dict(exercise=dict(skill=skill),round=1),answer)["level"] == expected


def test_full_score_must_have_evidence_for_sum():
    data=dict(答卷="选左行右列对应相乘。",原文="对应元素乘积求和。",要点=["左行右列","对应相乘","求和"])
    result=dict(marks=[dict(id=i,state="met",evidence="对应相乘",source="乘积求和") for i in (1,2,3)])
    with pytest.raises(ValueError):
        coach.validate(data,result,dict(level="partial",items=[dict(label="求和",met=False)]))


def test_long_verification_and_recovery(flow,monkeypatch):
    from deeptutor.services.cn_study import live_study
    from uuid import uuid4
    class Provider:
        compact=personal=progressive=True
        count=0
        def allows(self,*_): return True
        async def embed(self,texts): return [[1.]+[0.]*1023]*len(texts)
        async def teach_stream(self,data,publish):
            self.count+=1
            assert len(data["子问题"])==4
            text="①栈顶入栈出栈。②队尾入队，队首出队。③二分查找需要有序。④归并排序合并子数组。"
            if self.count==2:
                text=text.split("④")[0]
            publish(text)
            return text

    p=Provider()
    monkeypatch.setattr(lesson_agents,"provider",p)
    flow.upload("\n".join(GUIDE))
    def run():
        return list(live_study.stream(flow.store,flow.cid,dict(action="ask",question=QUERY,minutes=12,
                                                        cloud=True,request_id=uuid4().hex)))
    good=run()[-1]["task"]
    assert good["model"] and len(good["steps"])==4
    flow("cancel")
    bad=run()
    assert any(f["type"]=="discard" for f in bad)
    assert bad[-1]["task"]["fallback"] and len(bad[-1]["task"]["steps"])==4 and p.count==2


def test_authorization_boundaries(tmp_path):
    from scripts import cn_study_long as n
    import asyncio
    client=n.TrialClient(tmp_path,"ws-local","",trial=True)
    with pytest.raises(n.studio.pilot.Stop):
        asyncio.run(client.teach_stream(dict(问题=n.LONG[0],资料=["个人笔记"],子问题=["a"]*4),lambda x:None))
    with pytest.raises(n.studio.pilot.Stop):
        asyncio.run(client.assess({"答卷":"真实答卷"}))
    with pytest.raises(n.studio.pilot.Stop):
        asyncio.run(client.embed([n.LONG[1],"未授权片段"]))
    for kind,count in (("llm",15),("embedding",5)):
        for _ in range(count):
            ticket=client.budget.reserve(kind)
            client.budget.finish(ticket,52,10 if kind=="llm" else 0)
        with pytest.raises(n.studio.pilot.Stop):
            client.budget.reserve(kind)
    assert client.budget.summary()["reserved_micro"]==246250


def test_single_vector_booking(tmp_path):
    import asyncio
    from scripts import cn_study_long as n

    class Fake(n.TrialClient):
        async def _send(self, kind, payload):
            return dict(data=[dict(index=i, embedding=[1.] + [0.]*1023)
                              for i in range(len(payload["input"]))])

    client=Fake(tmp_path,"ws-local","",trial=True)
    request=[n.LONG[0], n.studio.tutor.PAGES[141]]
    assert len(asyncio.run(client.embed(request)))==2
    with pytest.raises(n.studio.pilot.Stop):
        asyncio.run(client.embed(request))


def test_nonzero_error_cannot_earn_boundary_point():
    t=dict(exercise=dict(skill="energy"),round=1)
    test=open_practice.grade(t,"速度的平方不会为负，动能非负，零速时动能仍然大于零。")
    assert test["level"]=="conflict" and not test["items"][2]["met"]


def test_contradiction_and_rejected_claim_are_distinct():
    from deeptutor.services.cn_study.long_lesson import _verify_piece
    quote = "质量为正时，动能与速度平方成正比，因此动能非负。"
    _verify_piece("速度为负并不意味着动能为负，速度平方非负。", quote, None, lesson_agents)
    for bad in ("速度为负意味着动能为负。", "同学说动能非负，但其实动能为负。"):
        with pytest.raises(ValueError):
            _verify_piece(bad, quote, None, lesson_agents)


def test_repeated_numeric_subgoals_are_independent(flow):
    flow.upload("链式法则要求复合函数求导时将外层导数乘以内层导数。")
    task = flow.ask("；".join(f"求复合函数 f(x)=({k}x+1)² 在 x=2 处的导数" for k in [2,3,4]))
    assert [step["text"].split(" = ")[-1] for step in task["steps"]] == ["20。","42。","72。"]
    assert all(step["ref"]==1 for step in task["steps"])


def test_cover_preserves_full_book_top_hit():
    mission = coach.mission("先比较两个函数；再解释变化方向；最后说明函数值", 12)
    hits = [dict(quote=f"段落{i}", subgoals=[i]) for i in [3, 1, 2]]
    # Recomputing IDF on a tiny shortlist can invert the full-corpus decision.
    selected = coach.cover(dict(mission=mission), hits, lambda _, rows: rows)
    assert [r["quote"] for r in selected] == ["段落1","段落2","段落3"]
