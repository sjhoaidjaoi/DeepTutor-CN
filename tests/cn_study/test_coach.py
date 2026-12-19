"""06-L isolated learning, privacy and evidence tests."""
from uuid import uuid4
import json

import pytest

from deeptutor.services.cn_study import course_files, lesson_agents, live_study, training
from deeptutor.services.cn_study.store import RevisionConflict

CHAIN="链式法则要求复合函数求导时将外层导数乘以内层导数。"
ANSWER="外函数求导后，和内函数的变化率相乘。"


def test_plan_first_and_recall_before_reading(flow):
    flow.upload(CHAIN)
    t=flow.ask("先测后讲，链式法则怎么用？", minutes=5)
    assert t["state"]=="answer" and t["subjective"]
    assert t["log"][1]["role"]=="practice" and "lesson" not in t and "quote" not in t
    assert not flow("hint")["profile"]["attempts"]
    t=flow("submit",answer="外层导数与内层导数相乘")
    assert t["helped"] and t["profile"]["assisted"]==1
    assert t["lesson"] and sum(i["minutes"] for i in t["plan"])==5


def test_subtasks_require_both_materials(flow):
    flow.upload(CHAIN)
    t=flow.ask("先解释链式法则，再解释动能计算")
    assert t["state"]=="missing"
    flow.upload("动能等于质量乘以速度的平方再除以二，因此动能非负。","力学.md")
    t=flow.ask("先解释链式法则，再解释动能计算")
    assert [x["ref"] for x in t["mission"]["parts"]]==[1,2]
    assert len(t["sources"])>=2


class Model:
    personal=assessment=True
    def __init__(self,mode="ok"):
        self.data=[]
        self.mode=mode

    async def assess(self,data):
        self.data.append(data)
        marks=[dict(id=i,state="met",source=s,evidence=e)
               for i,(s,e) in enumerate(zip(["外层导数","内层导数","乘以"],
                                              ["外函数求导","内函数的变化率","相乘"]),1)]
        if self.mode=="fail":
            raise TimeoutError
        if self.mode=="fake":
            marks[1]["source"]="根本没有"
        if self.mode=="weight":
            marks[1]["weight"]=100
        if self.mode=="partial":
            marks[1].update(state="missing",evidence="")
        return {"marks":marks}


@pytest.mark.parametrize("mode,level", [("ok","pass"),("partial","partial"),("fake","review"),
                                         ("weight","review"),("fail","review")])
def test_opt_in_send_once(flow,monkeypatch,mode,level):
    model=Model(mode)
    monkeypatch.setattr(lesson_agents,"provider",model)
    flow.upload(CHAIN)
    flow.ask("怎么用链式法则？")
    q=flow("subjective")
    cmd=dict(action="submit",cloud=True,request_id=uuid4().hex,id=q["id"],revision=q["revision"],answer=ANSWER)
    t=live_study.command(flow.store,flow.cid,cmd)
    assert t["feedback"]["level"]==level
    assert live_study.command(flow.store,flow.cid,cmd)==t
    assert len(model.data)==1 and set(model.data[0])=={"题目","原文","答卷","要点"}
    assert t["profile"]["attempts"]==int(level!="review")
    with flow.store.read() as db:
        assert ANSWER not in db.execute("SELECT payload FROM course_lessons").fetchone()[0]
    if level=="pass":
        assert t["feedback"]["score"]==100


def test_cloud_grading_not_inherited(flow,monkeypatch):
    model=Model()
    monkeypatch.setattr(lesson_agents,"provider",model)
    flow.upload(CHAIN)
    flow.ask("链式法则怎么用？")
    flow("subjective")
    assert flow("submit",answer="外层导数与内层导数相加")["feedback"]["level"]=="conflict"
    assert not model.data
    t=flow.ask("链式法则怎么用？")
    assert t["profile"]["weak"] and "订正" in t["plan"][0]["title"]
    flow("open_practice")
    with pytest.raises(RevisionConflict):
        flow("submit",answer=ANSWER,cloud=True)


def test_stream_never_exposes_draft(flow):
    flow.upload(CHAIN)
    frames=list(live_study.stream(flow.store,flow.cid,dict(action="ask",request_id=uuid4().hex,
                            question="链式法则怎么用？",minutes=13)))
    assert frames[0]["type"]=="start" and frames[-1]["type"]=="final"
    assert frames[-1]["task"]["state"]=="ready"
    assert any(f["type"]=="content" for f in frames)
    assert "draft" not in json.dumps(frames)
    assert all("lesson" not in f.get("task",{}) for f in frames[:-1])


def test_book_repeated_edges_and_line_wrap():
    pages={i:f"大学数学教程\n3.2 链式法则\n复合函数求导要把外层导数乘以\n内层导数。第{i}个算例。\n{i}" for i in range(1,8)}
    lines=course_files.pdf_sections(pages)
    assert "乘以内层导数" in lines[1] and "大学数学教程" not in lines[1]
    assert any("链式法则" in s for s,_,_ in course_files._segments(lines[1],".pdf"))

def test_trusted_batch_only(monkeypatch,tmp_path):
    import asyncio
    from scripts import cn_study_coach as l
    from deeptutor.services.cn_study import coach
    calls=[]
    async def send(self,role,instruction,data):
        calls.append(data)
        return {}
    monkeypatch.setattr(l.studio.pilot.Client,"ask",send)
    client=l.CoachClient(tmp_path,"ws-local","",trial=True)
    data=coach.material(coach.subjective(dict(source=dict(quote=CHAIN))),CHAIN,l.SAMPLES[0])
    for invalid in [dict(data,答卷="私有内容"),dict(data,原文=CHAIN+"xx"),dict(data,额外=True)]:
        with pytest.raises(l.studio.pilot.Stop):
            asyncio.run(client.assess(invalid))
    asyncio.run(client.assess(data))
    with pytest.raises(l.studio.pilot.Stop):
        asyncio.run(client.assess(data))
    assert calls==[data]


def test_assisted_exposure_and_repeated_errors(flow,monkeypatch):
    from types import SimpleNamespace
    from deeptutor.services.cn_study.evidence import DAY
    now=1
    monkeypatch.setattr(live_study,"time_ns",lambda:now*1000000)
    flow.upload(CHAIN)
    for _ in range(2):
        flow.ask("如何使用链式法则？")
        flow("subjective")
        flow("submit",answer="内层导数与外层导数相加")
    flow.ask("链式法则怎么用？")
    flow("subjective")
    now+=DAY
    flow("hint")
    with flow.store.read() as db:
        scope=(flow.store.owner,flow.cid)
        assert training._exposures(db,scope)["calculus"]==now
        def boost():
            return training._corrections(SimpleNamespace(db=db,scope=scope,now=now),[],lambda r:True)
        assert any(v[0]==3 for v in boost().values())
    flow("submit",answer="内层导数和外层导数相乘")
    with flow.store.read() as db:
        assert any(v[0]==3 for v in boost().values())

def test_verified_teaching_arrives_before_planner_and_records_exposure(flow,monkeypatch):
    original=lesson_agents.work
    async def simulated(t,rows):
        await original(t,rows)
        if t["log"][-1]["role"]=="validator":
            t.update(model=True,lesson="已核验示例",steps=[dict(text="第一步。",ref=1)])
    monkeypatch.setattr(lesson_agents,"work",simulated)
    flow.upload(CHAIN)
    frames=live_study.stream(flow.store,flow.cid,dict(action="ask",request_id=uuid4().hex,
                           question="链式法则怎么用？",minutes=13))
    for frame in frames:
        if frame["type"]=="content":
            assert frame["text"]=="已核验示例"
            assert live_study.latest(flow.store,flow.cid)["state"]=="running"
            with flow.store.read() as db:
                assert training._exposures(db,(flow.store.owner,flow.cid))["calculus"]>0
            break
    else:
        pytest.fail("no verified content")
    assert [s["type"] for s in frames]==["content","final"]


def test_explicit_grade_does_not_hold_writer_and_cancel_wins(flow,monkeypatch):
    flow.upload(CHAIN)
    flow.ask("如何使用链式法则？")
    flow("subjective")
    class Cancels(Model):
        async def assess(self,data):
            with flow.store.write() as db:
                t=live_study._current(db,(flow.store.owner,flow.cid))
                t.update(state="cancelled",claim=None)
                live_study._save(db,(flow.store.owner,flow.cid),t)
            return await super().assess(data)
    model=Cancels()
    monkeypatch.setattr(lesson_agents,"provider",model)
    with pytest.raises(RevisionConflict):
        flow("submit",answer=ANSWER,cloud=True)
    assert live_study.latest(flow.store,flow.cid)["state"]=="cancelled"
    assert len(model.data)==1

def test_batch_has_exact_limited_payloads(tmp_path,flow,monkeypatch):
    from scripts import cn_study_coach as launch
    j=launch.studio
    from deeptutor.services.cn_study import pilot
    sent=[]
    async def embed(self,strings):
        sent.append("向量")
        return [[1.]+[0.]*(pilot.DIM-1) for _ in strings]
    async def ask(self,role,instruction,data):
        sent.append(role)
        if role=="批改员":
            return {}
        if role=="教学员":
            return dict(lesson="结合当前材料求导。",pitfall="不能遗漏内层导数。",
                        steps=[dict(ref=1,text="先检查已知条件。"),dict(ref=len(data["资料"]),text="再按法则代入。")])
        text=data["资料"][0]
        term,={text[i:i+n] for i in range(len(text)) for n in range(2,9)
               if text.replace(text[i:i+n],"____")==data["题目"]}
        return dict(ok=True,answer=term)
    monkeypatch.setattr(j.pilot.Client,"ask",ask)
    monkeypatch.setattr(j.pilot.Client,"embed",embed)
    monkeypatch.setattr(lesson_agents,"provider",launch.CoachClient(tmp_path,"ws-local","",trial=True))
    flow.upload("\n".join(j.tutor.PAGES.values()))
    for i,q in enumerate(j.QUESTIONS):
        if i>=4:
            flow.upload(j.tutor.NOTES[i-4],j.tutor.NAMES[i-3])
        t=flow.ask(q,0<i<4,cloud=True)
        assert t["model"] and t["vector"] and not t["fallback"]
        if i>=3:
            flow("subjective")
            flow("submit",cloud=True,answer=launch.SAMPLES[{3:0,4:1,5:3}[i]])
            if i==4:
                flow("revise")
                flow("submit",cloud=True,answer=launch.SAMPLES[2])
    assert len(sent)==18 and sent.count("向量")==6 and sent.count("批改员")==4


def test_profile_is_scoped_and_requires_current_source(flow):
    from deeptutor.services.cn_study import coach
    from time import time_ns
    flow.upload(CHAIN)
    flow.ask("如何使用链式法则？")
    flow("subjective")
    view=flow("submit",answer="内层导数与外层导数相加")
    assert view["profile"]["weak"]
    with flow.store.write() as db:
        scope=flow.store.owner,flow.cid
        for s in [(flow.store.owner,"other"),("other",flow.cid)]:
            assert not coach.profile(db,s,time_ns()//1000000)["attempts"]
        db.execute("DELETE FROM citations WHERE owner=? AND course_id=?",scope)
        assert not coach.profile(db,scope,time_ns()//1000000)["attempts"]
    assert live_study.latest(flow.store,flow.cid)["state"]=="revoked"
