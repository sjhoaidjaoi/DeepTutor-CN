"""06-I. Local synthetic materials, fixed independent numeric oracles."""
import pytest
from uuid import uuid4

from deeptutor.services.cn_study import bank, evidence, training
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict

ORACLES = {
    "slope": (12, 18, -8), "product": (8, 14, -5), "chain": (20, 42, -12),
    "dot": (11, 17, -5), "entry": (10, 11, 7), "det": (-2, 10, 13),
    "force": (6, 20, -12), "momentum": (12, 21, -10), "energy": (9, 32, 75),
}


@pytest.mark.parametrize("condition", ORACLES)
def test_three_numeric_forms(condition):
    forms = [bank.item_for(condition, role) for role in bank.ROLES]
    assert len({bank.fingerprint(item) for item in forms}) == 3
    for form, value in zip(forms, ORACLES[condition], strict=True):
        result, steps = bank.solve(form)
        assert result == str(value) and len(steps) >= 2
        assert not set(form) & {"answer", "solution", "steps"}
        assert bank.grade(str(value), result) == "correct"
        assert bank.grade(str(value+1), result) == "incorrect"


@pytest.fixture
def run(tmp_path):
    store = DoubtStore(tmp_path, "learner", "1", "main")
    cid = store.course_change("", 0, "create", dict(course="理工",term="冬"))
    def send(action, now=100, goal="calculus", **options):
        cmd = dict(action=action, goal=goal, minutes=15, focus=[], exclude=[], locked=[],
                   request_id=uuid4().hex)
        return training.run(store,cid,cmd|options,now=now)
    return send


def test_due_rotation_and_independent_review(run):
    with pytest.raises(RevisionConflict):
        run("start", condition="chain")
    active = run("start", condition="slope")["active"]
    assert active["role"]=="lesson"
    run("submit", 101, attempt_id=active["id"], answer="12")
    first = run("plan", 110, minutes=5)
    assert first["due"] == []
    later = run("plan", evidence.DAY+102, minutes=5)
    assert "product" in later["due"] and later["plan"]==["product"]
    new = run("start", evidence.DAY+103, condition="product")["active"]
    assert new["role"]=="transfer" and not new["eligible"]
    end = run("submit", evidence.DAY+105, attempt_id=new["id"],answer="-5")
    assert end["last"]["correct"] and end["status"]["product"]=="pending_review"
    assert not end["objectives"]["calculus"]["multi_condition"]


@pytest.mark.parametrize("goal,first", [("linear","dot"),("physics","force")])
def test_subject_budget_scope_and_steps(run,goal,first):
    p=run("plan",goal=goal,minutes=8,locked=[first])
    assert p["plan"][0]==first and p["estimated_min"]<=8
    assert all(p["goals"][k]==goal for k in p["plan"])
    a=run("start",goal=goal,condition=first)["active"]
    wrong=run("submit",101,goal=goal,attempt_id=a["id"],answer="999")
    assert not wrong["last"]["correct"]
    assert first in run("plan",102,goal=goal,minutes=4)["plan"]


@pytest.fixture
def lesson(tmp_path,monkeypatch):
    from deeptutor.services.cn_study import course_files, live_study, sources
    root=tmp_path/"kb"
    (root/"raw").mkdir(parents=True)
    monkeypatch.setattr(course_files,"destination",lambda cid:("notes",root/"raw"))
    monkeypatch.setattr(sources,"_directory",lambda kb:root)
    store=DoubtStore(tmp_path,"student","1","main")
    cid=store.course_change("",0,"create",dict(course="数理",term="春"))
    def upload(name,data,revision=1):
        return course_files.upload(store,cid,revision,name,data)
    def act(action,**kw):
        previous=live_study.latest(store,cid) or {}
        cmd=dict(action=action,id=previous.get("id",""),revision=previous.get("revision",0),
                 request_id=uuid4().hex,minutes=14)
        return live_study.command(store,cid,cmd|kw)
    def ask(q,**kw):
        t=act("ask",question=q,**kw)
        for _ in range(5):
            if t["state"]=="running":
                t=act("advance")
        return t
    act.ask,act.upload,act.store,act.cid,act.root=ask,upload,store,cid,root
    return act


def test_long_pdf_indexes_reuse_and_pin_secondary(lesson,tmp_path,monkeypatch):
    from deeptutor.services.cn_study import course_files, live_study
    from scripts import cn_study_tutor as runner
    runner.fixtures(tmp_path)
    name=runner.NAMES[0]
    doc=(tmp_path/name).read_bytes()
    assert lesson.upload(name,doc)["added"]==144
    monkeypatch.setattr(course_files,"pages",lambda *_:pytest.fail("Indexed book reopened for parsing"))
    t=lesson.ask(runner.QUESTIONS[0])
    assert {s["page"] for s in t["sources"]}=={2,141}
    assert len(t["steps"])==2
    lesson.store.course_change(lesson.cid,2,"unlink",dict(link_id=t["sources"][1]["ref"]))
    assert live_study.latest(lesson.store,lesson.cid)["state"]=="revoked"
    with lesson.store.read() as db:
        assert db.execute("select count(*) from lesson_pages").fetchone()[0]==143
    lesson("cancel")
    next((lesson.root/"raw").iterdir()).write_bytes(b"changed")
    assert lesson.ask(runner.QUESTIONS[0])["state"]=="missing"


def test_context_is_opt_in_and_stale_questions_blocked(lesson):
    text="牛顿第二定律说明合力等于质量乘以加速度。"
    lesson.upload("牛顿.txt",text.encode())
    with pytest.raises(RevisionConflict):
        lesson.ask("什么是合力？", cloud=True)
    with pytest.raises(RevisionConflict):
        lesson.ask("继续",follow_up=True)
    t=lesson.ask("什么是合力？")
    assert t["goal"]=="physics"
    t=lesson("practice")
    assert not {"pitfall","sources","quote","steps","plan"} & t.keys()
    lesson("submit",answer="不是")
    with pytest.raises(RevisionConflict):
        lesson.ask("继续",follow_up=True,id=uuid4().hex)
    new=lesson.ask("再解释一下",follow_up=True)
    assert new["previous_question"]=="什么是合力？"
    lesson("cancel")
    assert lesson.ask("再解释一下")["state"]=="missing"


@pytest.mark.parametrize("fault",["valid","invalid_ref","veto","timeout","bad_term"])
def test_personal_provider_and_private_boundaries(lesson,monkeypatch,fault):
    from deeptutor.services.cn_study import lesson_agents, pilot
    text="动能等于质量乘速度平方再除以二。"
    lesson.upload("任意新教材.md",text.encode())
    events=[]
    class Model:
        personal=True
        def allows(self,q,ss):
            return ss==[text]
        async def embed(self,strings):
            events.append("vector")
            if fault=="timeout":
                raise TimeoutError
            return [[1.0]+[0.0]*(pilot.DIM-1) for _ in strings]
        async def ask(self,role,instruction,material):
            events.append(role)
            assert not set(material)&{"owner","filename","name","id","page"}
            if role=="教学员":
                return dict(lesson="教学结果只在核验后显示",pitfall="先平方再代入",steps=[
                    dict(text="先代入速度",ref=1),dict(text="再求出动能",ref=9 if fault=="invalid_ref" else 1)])
            if role=="练习员":
                return dict(term="外部" if fault=="bad_term" else "动能")
            return dict(answer="动能",ok=fault!="veto")
    monkeypatch.setattr(lesson_agents,"provider",Model())
    question="用这本教材解释怎样计算动能？"
    assert not lesson.ask(question)["model"] and not events
    lesson("cancel")
    task=lesson.ask(question,cloud=True)
    assert task["state"]=="ready"
    if fault=="valid":
        assert task["model"] and task["pitfall"]=="先平方再代入"
        assert events==["vector","vector","教学员","练习员","核验员"]
    else:
        assert task["fallback"] and "教学结果" not in str(task) and not task["model"]
        assert len(events)==dict(timeout=1,invalid_ref=3,bad_term=4,veto=5)[fault]


def test_trial_boundary(tmp_path):
    import asyncio
    from scripts import cn_study_tutor as runner
    client=runner.TutorClient(tmp_path,"ws-test","sk-test-local",trial=True)
    assert client.allows(runner.QUESTIONS[0],list(runner.PAGES.values()))
    assert not client.allows(runner.QUESTIONS[0],["别的教材"])
    with pytest.raises(runner.pilot.Stop):
        asyncio.run(client.embed(["真实个人信息"]))
    with pytest.raises(runner.pilot.Stop):
        asyncio.run(client.ask("教学员","",{"问题":runner.QUESTIONS[0],"资料":["其他课本"]}))
    assert client.budget.summary()["reserved_micro"]==0


@pytest.mark.parametrize(("q","quote","expected"),[
    ("f(x)=(3x-1)² 在 x=-2 时的导数？","链式法则求复合函数导数。",-42),
    ("矩阵乘法第一行是 (2,-1)，第二列是 (3,4) 的转置。","矩阵乘法要进行点积。",2),
    ("质量为四千克，速度为零米每秒，动能是多少？","动能由质量和速度的平方决定。",0),
    ("质量为2千克，速度为-5米每秒，动能是多少？","动能与速度的平方成正比。",25),
])
def test_independent_formula_checker(q,quote,expected):
    from deeptutor.services.cn_study import formula_check
    result=formula_check.compute(q,[{"quote":quote}])
    assert result["value"]==expected and result["ref"]==1
    assert formula_check.compute(q,[{"quote":"题外材料"}]) is None
    with pytest.raises(ValueError):
        formula_check.reconcile({"lesson":"最终结果为 999。","steps":[],"pitfall":"注意正负号"},result)
    draft={"lesson":f"答案为{expected}。","steps":[],"pitfall":"注意正负号"}
    assert formula_check.reconcile(draft,result)["lesson"]==draft["lesson"]


def test_positive_squares_must_consider_zero():
    from deeptutor.services.cn_study import formula_check
    draft={"lesson":"动能为9焦耳。速度平方恒为正。","pitfall":"平方后必为正。",
           "steps":[dict(text="速度的平方总是正数。",ref=1)]}
    checked=formula_check.reconcile(draft,dict(skill="energy",value=9))
    assert "恒为正" not in checked["lesson"] and "必为正" not in checked["pitfall"]
    assert "非负" in checked["steps"][0]["text"] and "零" in checked["pitfall"]


def test_follow_up_reorders_only_relevant_citations():
    from deeptutor.services.cn_study import personal
    rows=[dict(quote="平方函数的导数为两倍自变量。"),dict(quote="链式法则要乘以内层导数。")]
    task=dict(question="这个复合函数用链式法则如何算？",previous_question="如何求导？")
    assert personal.prioritize(task,rows)[0]==rows[1]
    assert personal.prioritize(dict(question="导数"),rows)==rows


def test_http_cloud_approval_is_per_request_and_origin(lesson,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from deeptutor.api.routers import practice
    from deeptutor.services.cn_study import lesson_agents
    from scripts.cn_study_tutor import TutorClient
    monkeypatch.setattr(practice,"_doubts",lambda response:lesson.store)
    app=FastAPI()
    app.include_router(practice.router)
    path="/cn/v1/courses/"+lesson.cid+"/lesson"
    with TestClient(app) as client:
        payload=dict(action="ask",question="如何解释动能？",cloud=True,request_id=uuid4().hex)
        assert client.post(path,json=payload).status_code==403
        fake=SimpleNamespace(personal=True,browser_origin=TutorClient.browser_origin)
        monkeypatch.setattr(lesson_agents,"provider",fake)
        assert client.post(path,json=payload,headers={"Origin":"https://example.invalid"}).status_code==403
        result=client.post(path,json=payload,headers={"Origin":TutorClient.browser_origin})
        assert result.status_code==200 and result.json()["state"]=="running"
