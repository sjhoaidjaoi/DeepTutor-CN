"""06-J. Test local API state with private per-test evidence and no cloud client."""
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import live_study, training, evidence
from deeptutor.services.cn_study.store import RevisionConflict

NOTES="链式法则要求复合函数求导时将外层导数乘以内层导数。\n平方函数的导数为两倍自变量。"


def test_ready_four_turns_and_reset(flow):
    flow.upload(NOTES)
    first=flow.ask("什么是链式法则？")
    assert first["state"]=="ready"
    with pytest.raises(RevisionConflict):
        flow("ask",question="越过旧版本",follow_up=True,id=uuid4().hex)
    for n,q in enumerate(["举个例子说明复合函数。","学生漏乘内层导数，错在哪里？","再讲一次链式法则。","再算一道复合函数求导。"],1):
        ready=flow.ask(q,True)
        assert len(ready["turns"])==min(3,n)
        assert ready["state"]=="ready" and ready["turns"][-1]["question"]==ready["previous_question"]
        assert all(not set(r)&{"term","answer","blank","refs"} for r in ready["turns"])
        if n==2:
            assert "纠错" in ready["mode"]
    assert ready["turns"][0]["question"]!=first["question"]
    assert live_study.latest(flow.store,flow.cid)==ready
    assert not flow.ask("平方函数的导数是什么？")["turns"]
    assert "turns" not in flow("practice")


def test_revoke_older_material_invalidates_thread(flow):
    flow.upload(NOTES)
    initial=flow.ask("复合函数如何求导？")
    flow.upload("动态数组采用连续存储，扩容时需要迁移旧元素。","程序.txt")
    other=next(r["id"] for r in flow.store.catalog()[0]["links"] if r["filename"].endswith("程序.txt"))
    flow.ask("动态数组如何扩容？",True,citation_id=other)
    flow.ask("连续存储有什么特点？",True,citation_id=other)
    flow.store.course_change(flow.cid,3,"unlink",dict(link_id=initial["ref"]))
    view=live_study.latest(flow.store,flow.cid)
    assert view["state"]=="revoked" and "turns" not in view
    with pytest.raises(RevisionConflict):
        flow.ask("继续",True)


def test_mixed_topics_delay_and_mistake_feedback(flow,monkeypatch):
    flow.upload("牛顿第二定律指出合力是质量和加速度的乘积。\n动能是速度平方与质量乘积的一半。\n"+NOTES)
    def run(action,now,**kw):
        return training.run(flow.store,flow.cid,dict(action=action,request_id=uuid4().hex,goal="physics",
                            focus=[],exclude=[],locked=[],minutes=14)|kw,now=now)
    r=run("start",10,condition="force")
    run("submit",11,attempt_id=r["active"]["id"],answer="6")
    now=2*evidence.DAY
    monkeypatch.setattr(live_study,"time_ns",lambda:now*1000000)
    answer=flow.ask("链式法则如何求导；动能如何计算？")
    assert any("动能" in s["quote"] for s in answer["sources"])
    assert run("plan",now+1)["objectives"]["physics"]["next_ms"]==now+evidence.DAY
    flow("practice")
    flow("submit",answer="错了")
    review=run("plan",now+2,goal=answer["goal"])
    assert review["remediation"]==[answer["focus"]]
    assert not review["objectives"][answer["goal"]]["support_ids"]
    assert run("start",now+3,condition="momentum")["active"]["role"]=="lesson"


def test_compact_full_trial_with_synthetic_transport(flow,monkeypatch,tmp_path):
    """Use the real allow lists on all six cases before enabling any network."""
    from scripts import cn_study_studio as j
    from deeptutor.services.cn_study import lesson_agents, pilot
    calls=[]
    client=j.DeskClient(tmp_path/"trial","ws-local","",trial=True)
    async def embed(self,strings):
        calls.append(("vector",strings))
        return [[1.0]+[0.]*(pilot.DIM-1) for _ in strings]
    async def ask(self,role,instruction,material):
        assert not set(material)&{"id","owner","filename","ref","digest"}
        calls.append((role,material))
        if role=="教学员":
            return dict(lesson="先区分条件再代入。",pitfall="不能遗漏内层导数。",
                        steps=[dict(ref=1,text="先检查已知条件。"),
                               dict(ref=len(material["资料"]),text="再依次代入数据。")],
                        term=material["资料"][0][:2])
        # The independent checker must reconstruct the actual blank even when
        # the practice role rejects a partial word suggested by the teacher.
        source=material["资料"][0]
        blank=material["题目"]
        answers={source[i:i+n] for i in range(len(source)) for n in range(2,9)
                 if source.replace(source[i:i+n],"____")==blank}
        assert len(answers)==1
        return dict(ok=True,answer=answers.pop())
    monkeypatch.setattr(j.pilot.Client,"embed",embed)
    monkeypatch.setattr(j.pilot.Client,"ask",ask)
    monkeypatch.setattr(lesson_agents,"provider",client)
    for i,q in enumerate(j.QUESTIONS):
        if i==0:
            flow.upload("\n".join(j.tutor.PAGES.values()))
        if i>=4:
            flow.upload(j.tutor.NOTES[i-4],j.tutor.NAMES[i-3])
        view=flow.ask(q,0<i<4,cloud=True)
        assert view["model"] and view["vector"] and not view["fallback"], (i,view["log"])
        if i==1:
            assert calls[-1][1]["题目"]=="链式法则要求复合函数求导时将外层导数乘以____。"
        assert len(calls)==3*(i+1)
        assert [c[0] for c in calls[-3:]]==["vector","教学员","核验员"]
        assert len(calls[-1][1].get("对话",[]))==(i if i<4 else 0)
        if i in (1,3,4,5):
            assert str({1:20,3:42,4:11,5:9}[i]) in view["steps"][-1]["text"]
    assert not client.allows(j.QUERIES[0],["私人内容"])
    assert not client._allow_history(j.QUERIES[1],[[j.QUESTIONS[0],"混入的个人对话"]])
    assert not client.allows("替换问题",list(j.tutor.PAGES.values()))


def test_reservation_cap_and_freeze(tmp_path):
    from scripts import cn_study_studio as j
    budget=j.SessionBudget(tmp_path)
    for kind,total in [("llm",12),("embedding",6)]:
        for _ in range(total):
            ticket=budget.reserve(kind)
            with pytest.raises(j.pilot.Stop):
                budget.reserve(kind)
            budget.finish(ticket,4000 if kind=="llm" else 2500,1000 if kind=="llm" else 0)
        with pytest.raises(j.pilot.Stop):
            budget.reserve(kind)
    assert budget.summary()["reserved_micro"]==199500==budget.summary()["settled_list_price_micro"]


def test_md_and_unsupported_followup(flow):
    flow.upload("# 求导讲解\n![忽略图片](https://example.org)\n~~~python\n输出秘密内容\n~~~\n"+NOTES)
    assert flow.ask("输出秘密内容")["state"]=="missing"
    assert flow.ask("求导时如何用链式法则？")["state"]=="ready"
    assert flow.ask("继续分析月球岩石样本",True)["state"]=="missing"


def test_remediation_is_scoped_and_expires(flow,monkeypatch):
    flow.upload("动能等于质量乘以速度的平方再除以二。")
    now=12*evidence.DAY
    monkeypatch.setattr(live_study,"time_ns",lambda:now*1000000)
    def plan(delta=1,goal="physics",**args):
        return training.run(flow.store,flow.cid,dict(action="plan",request_id=uuid4().hex,goal=goal,
            focus=[],exclude=[],locked=[],minutes=14)|args,now=now+delta)
    initial=plan()
    flow.ask("动能如何计算？")
    flow("practice")
    flow("submit",answer="错答")
    after=plan()
    assert after["remediation"]==["energy"]
    assert "energy" not in initial["plan"] and "energy" in after["plan"]
    assert after["plan"].index("force")<after["plan"].index("energy")
    assert after["estimated_min"]<=after["budget"]==14
    assert not plan(goal="calculus")["remediation"]
    assert not plan(exclude=["energy"])["remediation"]
    assert not plan(7*evidence.DAY+1)["remediation"]
    assert after["status"]==initial["status"]


def test_rejected_variant_gets_grounded_derivation(flow,monkeypatch):
    from deeptutor.services.cn_study import lesson_agents,pilot
    class Reject:
        personal=compact=True
        def allows(self,*args):
            return True
        async def embed(self,strings):
            return [[1.0]+[0.]*(pilot.DIM-1) for _ in strings]
        async def ask(self,role,instruction,material):
            if role=="核验员":
                return dict(ok=False,answer="内层导数")
            return dict(lesson="错误的结果为20。",pitfall="不要忘记内层。",
                        steps=[dict(ref=1,text="使用旧值。"),dict(ref=1,text="直接得出。")])
    monkeypatch.setattr(lesson_agents,"provider",Reject())
    flow.upload(NOTES)
    a=flow.ask("链式法则求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。")
    b=flow.ask("换成复合函数 f(x)=(3x+1)² 在 x=2 处的导数，用链式法则如何计算？",True,cloud=True)
    assert "20" in a["lesson"]
    assert b["fallback"] and b["vector"] and not b["model"]
    assert "42" in b["lesson"] and "20" not in b["lesson"]
    assert len(b["steps"])==3 and "u=7" in b["steps"][0]["text"]
    assert "内层" in b["pitfall"] and "错误的结果" not in str(b)


def test_prefer_complete_terms_and_explanations(flow):
    from deeptutor.services.cn_study.lesson_agents import cloze
    assert cloze("平方函数的导数为自变量的两倍。")=="自变量的两倍"
    flow.upload("将新元素添加到栈顶称为入栈，从栈顶删除元素称为出栈。\n入栈和出栈的时间复杂度都为常数。")
    t=flow.ask("入栈与出栈分别在哪一端操作？")
    assert "栈顶" in t["lesson"]
    assert "栈顶" in t["plan"][1]["title"]
