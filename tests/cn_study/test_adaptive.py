"""06-K end-to-end transitions with temporary, student-owned materials."""
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import evidence, lesson_agents, live_study, training
from deeptutor.services.cn_study.store import RevisionConflict

ENERGY="动能等于质量乘以速度的平方再除以二，因此动能非负。"
CHAIN="链式法则要求复合函数求导时将外层导数乘以内层导数。"
NUM="质量为二千克，速度为负三米每秒，动能是多少焦耳？为什么不是负数？"


def test_ask_for_clarification_before_network(flow, monkeypatch):
    flow.upload("栈遵循后进先出，入栈和出栈均在栈顶。")
    flow.upload("栈遵循先进先出，入栈和出栈均在栈顶。","勘误.md")
    class Never:
        personal=compact=True
        def allows(self,*args):
            pytest.fail("Conflict must be resolved locally")
    monkeypatch.setattr(lesson_agents,"provider",Never())
    t=flow.ask("栈遵循什么规则？",cloud=True)
    assert t["state"]=="clarify" and len(t["conflicts"])==2
    assert not {"lesson","blank","answer","plan"} & t.keys()
    with pytest.raises(RevisionConflict):
        flow("open_practice")
    good=next(s for s in t["conflicts"] if "后进先出" in s["quote"])
    assert flow.ask("栈遵循什么规则？",citation_id=good["ref"])["state"]=="ready"


def test_scoped_heading_formula_and_table(flow):
    flow.upload("# 旧版数据\n|方法|平均耗时|\n|---|---|\n|定位|80毫秒|\n"
                "# 新版数据\n|方法|平均耗时|\n|---|---|\n|定位|15毫秒|\n"
                "## 动能计算\n速度可能为负数，\n但速度平方一定非负。\n$$\nE_k=mv^2/2\n$$")
    t=flow.ask("新版数据中定位的平均耗时是多少？")
    assert "15毫秒" in t["quote"] and "新版数据" in t["sources"][0]["section"]
    t=flow.ask("动能计算中的速度平方为什么非负？")
    assert "速度可能为负数" in t["quote"] and "平方" in t["quote"]
    assert any("mv^2" in s["quote"] for s in t["sources"])


def test_does_not_teach_half_of_a_compound_question(flow):
    flow.upload(CHAIN)
    t=flow.ask("链式法则如何应用；火星土壤中铁元素比例是多少？")
    assert t["state"]=="missing" and "lesson" not in t


def begin(flow,question="请说明链式法则。",doc=CHAIN):
    flow.upload(doc)
    assert flow.ask(question)["state"]=="ready"
    t=flow("open_practice")
    assert t["state"]=="answer" and t["prompt"]
    assert not {"answer","lesson","turns","sources","quote","steps","rubric","feedback","blank"} & t.keys()
    return t


@pytest.mark.parametrize("answer,level",[
    ("先求外函数的导数，再乘以内函数的导数。","pass"),
    ("把外层导数与内层导数相乘。","pass"),
    ("只需要外层导数，不用乘内层导数。","conflict"),
    ("把外层导数与内层导数相加。","conflict"),
    ("我先求外函数的导数。","partial"),
    ("链式法则 内层 外层 乘法","review"),
    ("外层导数与内层导数不相乘。","conflict"),
    ("无从回答","review"),
])
def test_concept_rubric(flow,answer,level):
    begin(flow)
    done=flow("submit",answer=answer)
    assert done["feedback"]["level"]==level
    assert done["correct"]=={"pass":True,"review":None}.get(level,False)
    assert done["feedback"]["items"] and done["feedback"]["next"]
    assert sum(x["minutes"] for x in done["plan"])==15


@pytest.mark.parametrize("answer,level",[
    ("E=0.5×4×(-3)²=18 J","pass"),("18焦耳","partial"),
    ("0.5×4×(-3)²=18牛顿","conflict"),("0.5×4×(-3)²=-18 J","conflict"),
    ("-18 J 或 18 J","review"),("E=2×9=18J","partial"),
    ("E=0.5×4×(-3)²=180 J","conflict"),
])
def test_calculation_requires_work_and_units(flow,answer,level):
    t=begin(flow,NUM,ENERGY)
    assert "4" in t["prompt"] and "18" not in t["prompt"]
    result=flow("submit",answer=answer)
    assert result["feedback"]["level"]==level
    assert "18" in result["feedback"]["reference"]


def test_revision_scope_and_replay(flow,monkeypatch):
    now=10*evidence.DAY
    monkeypatch.setattr(live_study,"time_ns",lambda:now*1000000)
    def plan(**kw):
        return training.run(flow.store,flow.cid,dict(action="plan",request_id=uuid4().hex,goal="physics",
                            focus=[],exclude=[],locked=[],minutes=14)|kw,now=now+1)
    before=plan()
    t=begin(flow,NUM,ENERGY)
    receipt=dict(action="submit",request_id=uuid4().hex,answer="-18 J",id=t["id"],revision=t["revision"])
    wrong=live_study.command(flow.store,flow.cid,receipt)
    assert live_study.command(flow.store,flow.cid,receipt)==wrong
    assert wrong["feedback"]["round"]==1
    after=plan()
    assert after["remediation"]==["energy"] and after["reasons"]["energy"]
    assert after["status"]==before["status"] and after["estimated_min"]<=14
    assert after["plan"].index("force")<after["plan"].index("energy")
    assert not plan(exclude=["energy"])["remediation"]
    now+=4000
    retry=flow("revise")
    assert retry["state"]=="answer" and "feedback" not in retry
    assert plan()["remediation"]==["energy"]
    now+=5000
    done=flow("submit",answer="E=0.5×4×(-3)²=18焦耳")
    assert done["correct"] and done["feedback"]["round"]==2
    assert not plan()["remediation"] and plan()["status"]==before["status"]
    with flow.store.read() as db:
        assert training._exposures(db,(flow.store.owner,flow.cid))["physics"]==now
    with pytest.raises(RevisionConflict):
        flow("revise")
    flow.store.course_change(flow.cid,2,"unlink",dict(link_id=wrong["ref"]))
    assert "feedback" not in live_study.latest(flow.store,flow.cid)


def test_no_grade_for_unknown_language(flow):
    begin(flow, "如何理解机会成本？","机会成本是为取得某种选择而放弃的最高收益。")
    t=flow("submit",answer="我选择了一项活动，需要考虑错过的可能性。")
    assert t["correct"] is None and t["feedback"]["level"]=="review"


def test_numeric_uses_local_teacher_then_independent_validation(flow,monkeypatch):
    from deeptutor.services.cn_study import pilot
    roles=[]
    class Judge:
        adaptive=personal=compact=True
        def allows(self,*args):
            return True
        async def embed(self,strings):
            return [[1.]+[0.]*(pilot.DIM-1) for _ in strings]
        async def ask(self,role,instruction,material):
            roles.append(role)
            return dict(ok=True,answer="速度的平方")
    flow.upload(ENERGY)
    monkeypatch.setattr(lesson_agents,"provider",Judge())
    t=flow.ask(NUM,cloud=True)
    assert t["model"] and roles==["核验员"]
    assert "9" in t["lesson"] and "复算" in t["route"]
    assert len(t["log"])==5 and all(r["elapsed_ms"]>=0 for r in t["log"])
    flow("open_practice")
    flow("submit",answer="个人作答内容")
    assert roles==["核验员"]


def test_verifier_can_veto_local_proof(flow,monkeypatch):
    from deeptutor.services.cn_study import pilot
    class Veto:
        adaptive=personal=compact=True
        def allows(self,*args):
            return True
        async def embed(self,strings):
            return [[1.]+[0.]*(pilot.DIM-1) for _ in strings]
        async def ask(self,*args):
            return dict(ok=False,answer="任意内容")
    flow.upload(ENERGY)
    monkeypatch.setattr(lesson_agents,"provider",Veto())
    t=flow.ask(NUM,cloud=True)
    assert t["fallback"] and not t["model"]
    assert "核验" in t["reason"] and "任意内容" not in str(t)


def test_unknown_answer_does_not_create_mistake(flow):
    begin(flow,NUM,ENERGY)
    flow("submit",answer="我还没弄懂这个题")
    result=training.run(flow.store,flow.cid,dict(action="plan",request_id=uuid4().hex,
                            goal="physics",focus=[],exclude=[],locked=[],minutes=14))
    assert "energy" not in result["remediation"]


def test_k_limits_and_material_allowlist(tmp_path):
    import asyncio
    from scripts import cn_study_adaptive as k
    from scripts import cn_study_studio as j
    b=k.KBudget(tmp_path)
    for kind,total in [("embedding",6),("llm",8)]:
        for _ in range(total):
            ticket=b.reserve(kind)
            b.finish(ticket,2500 if kind=="embedding" else 4000,0 if kind=="embedding" else 1000)
        with pytest.raises(j.pilot.Stop):
            b.reserve(kind)
    assert b.summary()["reserved_micro"]==135500
    client=k.AdaptiveClient(tmp_path,"ws-local","",trial=True)
    assert not client.allows(j.QUERIES[0],["个人材料"])
    with pytest.raises(j.pilot.Stop):
        asyncio.run(client.ask("教学员","",{"问题":j.QUERIES[5],"资料":j.tutor.NOTES[1].splitlines()}))
    with pytest.raises(j.pilot.Stop):
        asyncio.run(client.ask("核验员","",{"问题":j.QUERIES[5],"资料":j.tutor.NOTES[1].splitlines(),
                                            "讲解":{"lesson":"任意正文"},"题目":"任意"}))


def test_six_tasks_in_isolated_transport(flow,monkeypatch,tmp_path):
    from scripts import cn_study_adaptive as k
    from scripts import cn_study_studio as j
    from deeptutor.services.cn_study import pilot
    events=[]
    async def embed(self,strings):
        events.append("vector")
        return [[1.]+[0.]*(pilot.DIM-1) for _ in strings]
    async def ask(self,role,instruction,material):
        events.append(role)
        if role=="教学员":
            return dict(lesson="结合当前材料求导。",pitfall="不能遗漏内层导数。",
                        steps=[dict(ref=1,text="先检查已知条件。"),
                               dict(ref=len(material["资料"]),text="再按法则代入。")])
        source=material["资料"][0]
        blank=material["题目"]
        words={source[i:i+n] for i in range(len(source)) for n in range(2,9)
               if source.replace(source[i:i+n],"____")==blank}
        assert len(words)==1
        return dict(ok=True,answer=words.pop())
    monkeypatch.setattr(j.pilot.Client,"ask",ask)
    monkeypatch.setattr(j.pilot.Client,"embed",embed)
    monkeypatch.setattr(lesson_agents,"provider",k.AdaptiveClient(tmp_path,"ws-local","",trial=True))
    for i,q in enumerate(j.QUESTIONS):
        if not i:
            flow.upload("\n".join(j.tutor.PAGES.values()))
        if i>=4:
            flow.upload(j.tutor.NOTES[i-4],j.tutor.NAMES[i-3])
        t=flow.ask(q,0<i<4,cloud=True)
        assert t["model"] and not t["fallback"], (i,t["log"])
        assert t["vector"] and len(t["log"])==5
        if i in (1,3,4,5):
            assert str({1:20,3:42,4:11,5:9}[i]) in t["lesson"]
    assert events.count("vector")==6 and events.count("核验员")==6 and events.count("教学员")==2


def test_delayed_open_practice_restarts_exposure_not_mastery(flow,monkeypatch):
    def run(action,now,**changes):
        return training.run(flow.store,flow.cid,dict(action=action,request_id=uuid4().hex,goal="physics",
                            focus=[],exclude=[],locked=[],minutes=14)|changes,now=now)
    first=run("start",10,condition="force")
    run("submit",11,attempt_id=first["active"]["id"],answer="6")
    now=evidence.DAY
    monkeypatch.setattr(live_study,"time_ns",lambda:now*1000000)
    flow.upload(ENERGY)
    flow.ask(NUM)
    now+=2*evidence.DAY
    assert "momentum" in run("plan",now)["due"]
    flow("open_practice")
    t=run("plan",now+1)
    assert t["objectives"]["physics"]["next_ms"]==now+evidence.DAY
    assert not t["due"] and not t["objectives"]["physics"]["support_ids"]
    assert run("start",now+1,condition="momentum")["active"]["role"]=="lesson"


def test_reviewed_prior_material_still_counts_on_follow_up(flow,monkeypatch):
    now=1
    monkeypatch.setattr(live_study,"time_ns",lambda:now*1000000)
    flow.upload(ENERGY)
    flow.ask(NUM)
    flow.upload(CHAIN,"数分.md")
    ref=next(r["id"] for r in flow.store.catalog()[0]["links"] if r["filename"].endswith("数分.md"))
    now=evidence.DAY*2
    flow.ask("换个话题，链式法则怎么用？",True,citation_id=ref)
    with flow.store.read() as db:
        seen=training._exposures(db,(flow.store.owner,flow.cid))
        assert seen["physics"]==seen["calculus"]==now


def test_fast_check_refuses_wrong_partial_work(flow):
    begin(flow,NUM,ENERGY)
    assert flow("submit",answer="E=0.5×4×-3²=18 J")["feedback"]["level"]!="pass"


def test_wrong_explicit_sign_should_not_pass_as_correct(flow):
    begin(flow,NUM,ENERGY)
    assert flow("submit",answer="我认为答案为-18 J，E=0.5×4×(-3)²=18J")["feedback"]["level"]!="pass"


def test_negative_wording_not_accepted_as_law(flow):
    begin(flow)
    assert flow("submit",answer="外层导数与内层导数相乘是错的")["feedback"]["level"]!="pass"
