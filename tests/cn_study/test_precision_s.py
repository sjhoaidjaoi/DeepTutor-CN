"""06-S. Local-only acceptance for evidence, durable learning and recovery."""
import asyncio
import json
import pytest
from deeptutor.services.cn_study import team, training, course_files, team_ai, team_memory

RULES=["若市场需求上升，则均衡价格上涨。","若均衡价格上涨，则购买预算增加。"]
QUESTION="已知市场需求上升，讲解能否推出购买预算增加？"
MATH="链式法则要求复合函数求导时将外层导数乘以内层导数。"


def test_two_hop_explanation_and_reverse():
    sources=[dict(quote=x) for x in reversed(RULES)]
    out=team.specialize("teacher",QUESTION,"",sources)
    assert "购买预算增加" in out["text"] and "均衡价格上涨" in out["text"]
    assert out["evidence"]==[2,1]
    reverse=team.specialize("teacher","已知购买预算增加，能否推出市场需求上升？","",sources)
    assert reverse["status"]=="missing" and "不能" in reverse["text"]


@pytest.mark.parametrize("other",["若均衡价格上涨且税率提高，则购买预算增加。",
                                  "若均衡价格没有上涨，则购买预算增加。",
                                  "若均衡价格上涨，则市场需求上升。"])
def test_no_unjustified_chain(other):
    result=team.specialize("teacher",QUESTION,"",[dict(quote=x) for x in (RULES[0],other)])
    assert result["status"]=="missing"


def test_repeated_gap_and_cross_course_cooldown(flow):
    flow.upload(MATH)
    other=flow.store.course_change("",0,"create",dict(course="数值分析",term="秋季"))
    course_files.upload(flow.store,other,1,"讲义.md",MATH.encode())
    for _ in range(2):
        flow.ask("链式法则怎么用？")
        flow("subjective")
        flow("submit", answer="内层导数和外层导数相加")
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?",(24*training.DAY,))
    data=team.run(flow.store,other,"讲解链式法则",[flow.cid],18,"")
    target,origin=data["memory"]
    assert target["transfer_from"]==["测试"] and not target["weak"]
    assert origin["recurring"]==["链式法则"]
    assert target["retest_after"]>0 and origin["retest_after"]==target["retest_after"]
    assert len({p["title"] for p in data["plan"]})==2
    assert sum(r["minutes"] for r in data["plan"])==18
    assert not team.run(flow.store,other,"讲解链式法则",[],10,"")["memory"][0]["transfer_from"]
    assert "相加" not in json.dumps(data,ensure_ascii=False)
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?",(70*training.DAY,))
    after=team.run(flow.store,other,"讲解链式法则",[flow.cid],18,"")
    assert not after["memory"][0]["transfer_from"]
    assert not after["memory"][1]["recurring"]


def test_match_explanatory_prose_over_repeated_headers():
    rows=[dict(ref=str(i),section="动态内存",filename="a.pdf",digest="x",page=i,formula=False,
               quote="第 14 章 malloc 堆空间函数") for i in range(120)]
    rows.append(dict(rows[0],ref="target",page=121,quote="忘记释放已经分配的内存会造成内存泄漏，进程将逐渐耗尽可用内存。"))
    hits=team.textbook_hits("malloc 动态申请的堆空间没有归还会怎样？",rows)
    assert any(r["ref"]=="target" for r in hits)
    assert len(hits)<=3 and max(len(r["quote"]) for r in hits)<=240


def test_repeated_task_rejection_is_bounded():
    m=list(team_ai.INSTRUCTIONS)
    assert "repair" in m
    from scripts.cn_study_precision import Trial
    gate=Trial.__new__(Trial)
    from threading import Lock
    gate.lock=Lock()
    gate.used={}
    for i in range(2):
        gate.admit("a","bundle",2)
        gate.admit("a","review",2)
    with pytest.raises(Exception):
        gate.admit("a","bundle",2)


def test_chain_finds_bridge_and_refuses_conflicting_rule(flow,monkeypatch):
    calls=[]
    class Client:
        async def request(self,*args):
            calls.append(args)
            return {}
    monkeypatch.setattr(team_ai,"provider",Client())
    flow.upload("若库存短缺，则需要补货。\n若就是今天，则天气晴朗。\n若需要补货，则启动采购。\n若启动采购，则生成订单。")
    question="已知库存短缺，能否推出生成订单？"
    result=team.run(flow.store,flow.cid,question,[],9,"")
    teacher=result["branches"][0]
    assert teacher["status"]=="done" and len(teacher["evidence"])==3
    assert not calls and len(result["sources"])==3
    assert "启动采购" in teacher["text"]
    conflict=team.specialize("teacher",question,"",result["sources"]+[dict(quote="若启动采购，则不会生成订单。")])
    assert conflict["status"]=="missing"


def test_value_equivalence_and_denials():
    from deeptutor.services.cn_study.native_team import Mismatch,check_values
    check_values("最终结果为20.00。",[20])
    for text in ("最终结果为20/3","最终结果为20e5","最终结果为20。答案为20/3。","最终结果为20，答案为24。","最终结果为20.00000000000000001"):
        with pytest.raises(Mismatch):
            check_values(text,[20])


def test_burst_progress_is_lossless_and_does_not_release_unchecked_text(flow,monkeypatch):
    flow.upload(MATH)
    original=team._dispatch
    async def burst(*args,**kwargs):
        for i in range(140):
            kwargs["emit"](dict(kind="native_delta",role="solve",stage="solve",chars=1))
        kwargs["emit"](dict(kind="phase",role="solve",stage="solve"))
        return await original(*args,**kwargs)
    monkeypatch.setattr(team,"_dispatch",burst)
    async def read():
        return [f async for f in team.stream(flow.store,flow.cid,"讲解链式法则",[],18,"")]
    events=asyncio.run(read())
    tasks=[x["task"] for x in events if x["type"]=="progress"]
    tick=next(i for i,x in enumerate(tasks) if x.get("kind")=="phase")
    assert 0<tick<20 and all(t["kind"]=="native_delta" for t in tasks[:tick])
    assert sum(t["chars"] for t in tasks[:tick])==140
    assert sum(t["fragments"] for t in tasks[:tick])==140
    assert events[-1]["type"]=="final"


def test_short_budget_and_four_course_diversity(flow):
    flow.upload(MATH)
    ids=[]
    for name in ("数值分析","优化方法","数学分析"):
        cid=flow.store.course_change("",0,"create",dict(course=name,term="秋季"))
        course_files.upload(flow.store,cid,1,"讲义.md",MATH.encode())
        ids.append(cid)
    for minutes in (3,5,12,16,180):
        out=team.run(flow.store,flow.cid,"讲解链式法则",ids,minutes,"")
        assert sum(row["minutes"] for row in out["plan"])==minutes
        assert len({row["title"] for row in out["plan"]})==len(out["plan"])
        assert len(out["plan"])+len(out["deferred"])==4


def test_wrong_parallel_plan_becomes_dependent_and_bad_explanation_is_withdrawn(flow,monkeypatch):
    flow.upload("若袋中球全为白色，则任取一球是白色。")
    class Client:
        fast=True
        async def request(self,stage,packet):
            if stage=="bundle":
                return dict(groups=[["practice","teacher"]],facts={
                    "teacher":dict(source=1,why="只有袋中球全为白色，才可能任取一球是白色。"),
                    "practice":dict(source=1)})
            assert stage=="review"
            return {"reject":[]}
    monkeypatch.setattr(team_ai,"provider",Client())
    out=team.run(flow.store,flow.cid,"先讲解袋中白色球的例子，再出练习题。",[],12,"")
    assert out["coordination"]["waves"]==[["teacher"],["practice"]]
    assert out["coordination"]["reordered"] and out["coordination"]["requests"]==2
    assert not out["branches"][0]["verified"]
    assert "才可能" not in str(out) and "撤回" in str(out)
    assert out["branches"][1]["answer"]=="任取一球是白色"


def test_instructions_limit_roles():
    s=team_ai.instruction("bundle",{"required":["research","solve"],"sources":["已知条件"]})
    assert "code" not in s and "practice" not in s and "values" in s and "sources" in s
    assert len(s)<len(team_ai.INSTRUCTIONS["bundle"])


def test_replay_rejects_unjustified_necessity_from_first_trial():
    from scripts.cn_study_cooperative import EXTRA
    q=next(iter(EXTRA))
    for text in ("页面缺失且后备存储存在是调入页面的充分条件。仅当内存无页且后备有页时，系统才执行调入以恢复访问，缺一不可，不得推断其他情况必然发生。",
                 "仅当页面不在内存时，系统才会调入该页面并恢复访问。"):
        decision=team_ai.checked("teacher",dict(source=1,why=text),dict(status="done"),
                              [dict(quote=EXTRA[q][1])],q)
        assert decision.get("withheld") and "why" not in decision


def test_structured_decisions_do_not_guess_missing_fields():
    from scripts.cn_study_precision import Trial
    roles=["solve","research","code"]
    prompt=team_ai.instruction("bundle",dict(required=roles,sources=["甲","乙"]))
    assert '"values":[' in prompt and '"line":' in prompt and '"sources":[' in prompt
    assert "20" not in prompt
    sources=[dict(quote="二分查找需要有序数组。")]
    check=lambda raw:team_ai.checked("teacher",raw,dict(status="done"),sources,"讲解二分查找")
    assert check({"source":"1"})=={"source":1}
    for bad in (0,"1.0","01","1/2",True,"1和2",None,{}):
        assert check({"source":bad}) is None


def test_recheck_scope_and_budget(tmp_path):
    from scripts.cn_study_precision import RecheckBudget,pilot
    b=RecheckBudget(tmp_path)
    for _ in range(20):
        b.finish(b.reserve("llm"),4000,1000)
    assert b.summary()["settled_list_price_micro"]==320000
    with pytest.raises(pilot.Stop):
        b.reserve("llm")
    with pytest.raises(pilot.Stop):
        b.reserve("embedding")


def test_sparse_question_needs_context_and_rare_anchor():
    rows=[dict(quote="操作手册介绍了任务执行的先后次序和对象的具体使用。",filename="f",ref=str(i),
               section="第1章",digest="d",page=i,formula=False) for i in range(510)]
    rows[0].update(quote="阀门必须按编号依次检修，停机检查后才可以打开。")
    rows[1].update(quote="评价可靠性应考虑长期故障率和累计运行时间。",page=0,ref="0")
    hits=team.textbook_hits("怎样判断一个阀门是否可靠？",rows)
    assert hits and "阀门" in hits[0]["quote"] and "可靠" in hits[0]["quote"]
    assert not team.textbook_hits("怎样判断一个地层是否可靠？",rows)


def test_third_passage_contributes_explanation_beyond_matching_headers():
    rows=[dict(quote="阀门可靠性。",filename="f",ref=str(i),section="1.1 阀门可靠性",
               digest="d",page=i,formula=False) for i in range(510)]
    rows[-1]["quote"]="阀门可靠性评估的关键在于检查寿命分布，因为多次定期检测可以估计失效率。"
    hits=team.textbook_hits("阀门可靠性如何评估？",rows)
    assert any("失效率" in r["quote"] for r in hits)
    assert len({r["quote"] for r in hits})==len(hits)


def test_report_corrections_preserve_registered_references():
    from deeptutor.services.cn_study import native_team
    raw=("二分查找要求有序 [[CIT-1-03]]。若对无序数据执行二分查找或对非复合函数强行套用链式法则，均会导致结果错误。"
         "链式法则必然要求识别内外层函数并相乘。")
    answer=native_team.qualify(raw)
    assert "均会导致结果错误" not in answer and "可能" in answer
    assert "函数并相乘" not in answer and "导数" in answer
    assert native_team.validate_marks(answer,3)==["CIT-1-03"]


def test_correct_invalid_xor_example_without_running_code():
    from deeptutor.services.cn_study import native_team
    from scripts.cn_study_collaboration import CODE
    text="第2行：^是异或，平方应用**。正确为 x ** 2。边界测试：x=0返回0；x=-1应返回1而非-1。"
    fixed=native_team.checked_code(text,CODE)
    assert "(-1) ** 2 = 1" in fixed
    assert "而非-1" not in fixed and "-3" in fixed and "0 ^ 2 = 2" in fixed
    with pytest.raises(native_team.Mismatch):
        native_team.checked_code("第3行异或应改**。",CODE)


def test_repeated_research_review_does_not_duplicate_teaching_notes():
    from deeptutor.services.cn_study.native_team import qualify
    text="二分查找采用左闭右开区间。链式法则对连续可微函数也适用。"
    first=qualify(text)
    assert first==qualify(first)
