"""06-Q: run real upstream classes with a deterministic model transport."""
import asyncio
import json
import pytest

from scripts.cn_study_collaboration import FIRST, SECOND, CODE, BINARY, tutor
from deeptutor.services.cn_study import course_files, team, team_ai, team_memory, native_team

MATH = tutor.PAGES[141]


class Model:
    def __init__(self):
        self.steps = []
        self.corrupt = set()

    async def generate(self, stage, packet, publish):
        self.steps.append(stage)
        text = {
            "solve": "根据链式法则，外层导数乘内层导数。最终结果为20。",
            "code": "第2行的 ^ 表示按位异或，乘方应写成 **，用零和负数检查。",
            "FINISH": "链式法则要求乘以内层导数，二分查找要求有序。",
            "OUTLINE": '{"title":"两门课程的前提","sections":[{"title":"条件对照","intent":"对照前提","block_ids":["block_1"]}]}',
            "INTRO": "比较给定材料的前提。",
            "SECTION": "链式法则要求外层导数乘以内层导数 [[CIT-1-01]]。二分查找要求数组有序 [[CIT-1-03]]。",
            "CONCLUSION": "两种方法的前提不可互换。",
        }[stage]
        if stage in ("INTRO", "SECTION", "CONCLUSION"):
            text += "微积分课程说明复合函数的内外层关系，程序设计课程解释有序数组如何缩小查找范围。先确认各自的条件，才能使用对应的方法。对照课堂原文时应区分适用的对象，不把不同学科的规则混为一谈。"
        if stage in self.corrupt:
            text = "最终结果为999。虚构论文 [[CIT-1-77]]。" + ("不能伪造证据。" * 15 if stage=="SECTION" else "")
        for i in range(0,len(text),6):
            publish(text[i:i+6])
            await asyncio.sleep(.001)
        return text


@pytest.fixture
def courses(flow):
    flow.upload(MATH+"\n"+tutor.PAGES[2])
    cid = flow.store.course_change("",0,"create",dict(course="程序设计",term="秋"))
    course_files.upload(flow.store,cid,1,"讲义.md",BINARY.encode())
    return flow, cid


@pytest.mark.parametrize("role", ["solve","code","research"])
def test_real_pipeline(role):
    m = Model()
    events = []
    result = asyncio.run(native_team.execute(role, m, FIRST, CODE, [MATH, tutor.PAGES[2], BINARY], events.append))
    assert result["text"] and result["capability"] == (team.ROUTES[role] or "chat")
    assert m.steps == (["FINISH","OUTLINE","INTRO","SECTION","CONCLUSION"] if role=="research" else [role])
    assert len(events)>2
    if role == "research":
        assert "条件对照" in result["text"] and "CIT-1-03" in result["text"]
        assert result["blocks"] == 1 and result["citations"] == 3
    if role == "solve":
        assert "20" in result["text"]
    if role == "code":
        assert "异或" in result["text"]



@pytest.mark.parametrize("role,stage", [("solve","solve"),("code","code"),("research","SECTION")])
def test_bad_native_is_never_certified(role, stage):
    m=Model()
    m.corrupt.add(stage)
    with pytest.raises(ValueError):
        asyncio.run(native_team.execute(role,m,FIRST,CODE,[MATH,tutor.PAGES[2],BINARY],lambda _:None))


def test_stream_auto_files_and_hides_raw_prose(courses,monkeypatch):
    f,cid=courses
    m=Model()
    monkeypatch.setattr(team_ai,"provider",m)
    async def collect():
        return [frame async for frame in team.stream(f.store,f.cid,FIRST,[cid],20,CODE,native=True)]
    frames=asyncio.run(collect())
    result=frames[-1]["task"]
    assert frames[-1]["type"]=="final" and any(x["type"]=="delta" for x in frames[:-1])
    assert len([b for b in result["branches"] if b.get("native")])==3
    assert sum(r["minutes"] for r in result["plan"])==20
    for c in (cid,f.cid):
        h,=team_memory.history(f.store,c)
        assert set(h["native"])=={"research","solve","code"}
        assert "def square" not in str(h) and "两门课程的前提" not in str(h)
    assert not team_memory.complete(f.store,result["receipt"]+".solve","deep_solve","答案为20")
    with f.store.read() as db:
        assert db.execute("SELECT count(*) FROM team_exposures").fetchone()[0]>0
        assert not db.execute("SELECT * FROM c1_events").fetchone()


def test_preview_disconnect_records_exposure_only(courses,monkeypatch):
    f,cid=courses
    monkeypatch.setattr(team_ai,"provider",Model())
    async def leave():
        stream=team.stream(f.store,f.cid,FIRST,[cid],20,CODE,native=True)
        async for event in stream:
            if event["type"]=="delta":
                await stream.aclose()
                return
    asyncio.run(leave())
    assert not team_memory.history(f.store,cid)
    with f.store.read() as db:
        assert db.execute("SELECT count(*) FROM team_exposures").fetchone()[0]>0


def test_focus_outweighs_unrelated_history():
    mem=dict(weak={},due=[],attempts=0,recent=0,pending=0,ready=[])
    cs=[dict(course=k,id=k,memory={**mem,"weak":{"chain":3} if k=="A" else {}}) for k in ("A","B")]
    plan=team._schedule(cs,20,[dict(quote=BINARY,course_id="B")])["plan"]
    assert sum(r["minutes"] for r in plan)==20
    assert next(r["minutes"] for r in plan if r["course_id"]=="B")>10


def test_quick_and_correction(courses,monkeypatch):
    from scripts.cn_study_native import Simulation
    f,cid=courses
    monkeypatch.setattr(team_ai,"provider",Simulation())
    result=team.run(f.store,f.cid,FIRST,[cid],20,CODE)
    assert result["coordination"]["requests"]==3
    assert result["coordination"]["retried"]=="solve"
    assert all(b["verified"] for b in result["branches"])
    assert "999" not in str(result["branches"])
    follow=team.run(f.store,f.cid,SECOND,[cid],20,"")
    assert follow["coordination"]["waves"]==[["teacher"],["practice"]]
    assert follow["coordination"]["requests"]==2
    assert "无序数组" in follow["branches"][0]["text"]


def test_invalidation_during_stream(courses,monkeypatch):
    from deeptutor.services.cn_study.store import RevisionConflict
    f,cid=courses
    m=Model()
    monkeypatch.setattr(team_ai,"provider",m)
    async def change():
        stream=team.stream(f.store,f.cid,FIRST,[cid],20,CODE,native=True)
        assert (await anext(stream))["type"]=="delta"
        with f.store.write() as db:
            db.execute("update courses set revision=revision+1 where id=?",(cid,))
        async for frame in stream:
            assert frame["type"]=="progress"
    with pytest.raises(RevisionConflict):
        asyncio.run(change())
    assert not team_memory.history(f.store,f.cid)


def test_trial_budget_fails_closed(tmp_path):
    from scripts.cn_study_native import Round, pilot
    b=Round(tmp_path)
    tickets=[b.reserve("llm") for i in range(3)]
    with pytest.raises(pilot.Stop):
        b.reserve("llm")
    with pytest.raises(pilot.Stop):
        Round(tmp_path).reserve("llm")
    with pytest.raises(pilot.Stop):
        b.reserve("embedding")
    for t in tickets:
        b.finish(t,4000,1000)
    for i in range(15):
        b.finish(b.reserve("llm"),4000,1000)
    with pytest.raises(pilot.Stop):
        b.reserve("llm")
    assert b.summary()["settled_list_price_micro"]==288000


def test_research_unknown_link_and_missing_course():
    from types import SimpleNamespace
    text="链式法则和二分查找各自有不同的条件。"*7
    raw=text+"[[CIT-1-01]]"
    client=SimpleNamespace(completed={"INTRO":text,"SECTION":raw,"CONCLUSION":text})
    with pytest.raises(native_team.Mismatch):
        native_team._report(client,raw,[1,2])
    client.completed["SECTION"]+="[[CIT-1-99]]"
    with pytest.raises(native_team.Mismatch):
        native_team._report(client,raw,[1])


@pytest.mark.parametrize("invalid", [False,True])
def test_bundle_repairs_dependencies_in_one_request(courses,monkeypatch,invalid):
    f,cid=courses
    calls=[]
    class Client:
        fast=True
        async def request(self,stage,packet):
            calls.append(stage)
            if stage=="bundle":
                return dict(groups=[["solve","research"],["code"]],
                            facts=dict(solve={"values":[999]},research={"sources":[99]},code={"line":2,"issue":"xor"}))
            if stage=="review":
                return dict(reject=["solve","research"])
            assert stage=="repair"
            assert set(packet["required"])=={"research","code","solve"}
            return dict(facts=dict(solve={"values":[20]},research={"sources":[1,99 if invalid else 3]},
                                   code={"issue":"xor","line":2}))
    monkeypatch.setattr(team_ai,"provider",Client())
    data=team.run(f.store,f.cid,FIRST,[cid],20,CODE)
    assert calls==["bundle","review","repair"]
    assert [b["verified"] for b in data["branches"]]==[True,not invalid,not invalid]
    assert "999" not in str(data["branches"])
    assert "有序" in data["branches"][1]["text"]
    assert "内层导数" in data["branches"][1]["text"]


def test_review_conditions_and_unknown_source():
    from types import SimpleNamespace
    raw=("链式法则适用于连续可微函数，二分查找在无序数据中将导致搜索失败。"*3)+"[[CIT-1-01]]"
    client=SimpleNamespace(completed=dict(INTRO=raw,SECTION=raw,CONCLUSION=raw))
    text=native_team._report(client,raw,[1])
    assert "可导" in text and "可能" in text and "适用于连续可微函数" not in text
    with pytest.raises(native_team.Mismatch):
        native_team.validate_marks("求导 [[CIT-1-03]]",2)


@pytest.mark.parametrize("case", ["wrong_origin","not_owner","no_consent","allowed"])
def test_personal_stream_checks_before_dispatch(case,courses,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from deeptutor.api.routers import practice

    f,cid=courses
    model=Model()
    model.personal=True
    model.browser_origin="http://127.0.0.1:19002"
    monkeypatch.setattr(team_ai,"provider",model)
    monkeypatch.setattr(practice,"_doubts",lambda _:f.store)
    owner="student" if case=="not_owner" else "local-admin"
    monkeypatch.setattr(practice,"get_current_user",lambda:SimpleNamespace(id=owner))
    app=FastAPI()
    app.include_router(practice.router)
    with TestClient(app) as client:
        response=client.post(f"/cn/v1/courses/{f.cid}/team/stream",
                    headers={"origin":model.browser_origin if case!="wrong_origin" else "http://elsewhere"},
                    json=dict(question=FIRST,others=[cid],code=CODE,native=True,use_model=case!="no_consent"))
    if case=="allowed":
        assert response.status_code==200 and len(model.steps)==7
        assert "no-store" in response.headers["cache-control"]
        assert json.loads(response.text.strip().split("\n\n")[-1][6:])["type"]=="final"
    else:
        assert response.status_code==403 and not model.steps
        assert not team_memory.history(f.store,cid)


def test_failed_native_only_returns_checked_local(courses,monkeypatch):
    f,cid=courses
    m=Model()
    m.corrupt.update(["solve","code"])
    monkeypatch.setattr(team_ai,"provider",m)
    async def run():
        return [e async for e in team.stream(f.store,f.cid,FIRST,[cid],20,CODE,native=True)]
    events=asyncio.run(run())
    assert m.steps.count("code")==m.steps.count("solve")==2
    assert "虚构论文" not in str(events)
    assert [r["status"] for r in events[-1]["task"]["branches"]]==["recovered","done","recovered"]
    assert set(team_memory.history(f.store,cid)[0]["native"])=={"research"}
