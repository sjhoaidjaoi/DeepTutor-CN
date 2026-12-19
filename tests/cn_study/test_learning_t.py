"""06-T learning path. Local simulation only."""
from concurrent.futures import ThreadPoolExecutor
import json
from time import time_ns

import pytest

from deeptutor.services.cn_study import course_files, team, team_memory, training
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict

MATH = "链式法则要求复合函数求导时将外层导数乘以内层导数。"
OTHER = "二分查找要求数组有序，使用左闭右开区间，每次缩小区间。"


def plan(flow):
    flow.upload(MATH)
    other = flow.store.course_change("",0,"create",dict(course="程序设计",term="秋季"))
    course_files.upload(flow.store,other,1,"课本.md",OTHER.encode())
    result=team.run(flow.store,flow.cid,"比较链式法则和二分查找",[other],20,"")
    assert len(result["cards"])==2
    return other,result


def act(flow, data, action="open", revision=0, answer="", cid=None):
    from deeptutor.services.cn_study import recall
    return recall.command(flow.store,cid or flow.cid,data["receipt"],action,revision,answer)


def test_recall_keeps_feedback_private_and_restores_next_course(flow):
    other,data=plan(flow)
    card=act(flow,data)
    assert "____" in card["prompt"] and "answer" not in card and "quote" not in card
    assert card["state"]=="ready"
    feedback=act(flow,data,"submit",0,"不懂，私人测试短句")
    assert feedback["state"]=="review" and feedback["answer"] in MATH
    assert feedback["revision"]==1 and feedback["retest_after"]>=time_ns()//1_000_000+training.DAY-2000
    history=team_memory.history(flow.store,other)
    assert history[0]["receipt"]==data["receipt"]
    assert {c["course_id"]:c["state"] for c in history[0]["cards"]}=={flow.cid:"review",other:"ready"}
    with pytest.raises(RevisionConflict):
        act(flow,data,"submit",0,feedback["answer"])
    reopened=act(flow,data,revision=1)
    assert "answer" not in reopened
    result=act(flow,data,"submit",1,feedback["answer"])
    assert result["state"]=="corrected"
    assert act(flow,data,revision=2)["state"]=="corrected"
    with pytest.raises(RevisionConflict):
        act(flow,data,"submit",2,feedback["answer"])
    with flow.store.read() as db:
        row=db.execute("SELECT payload FROM team_runs").fetchone()[0]
        assert "私人测试" not in row and MATH not in row and OTHER not in row
        for name in ("drills","c1_events","review_plans"):
            assert not db.execute("SELECT count(*) FROM "+name).fetchone()[0]


def test_cards_do_not_bypass_course_owner_or_retention(flow):
    other,data=plan(flow)
    from deeptutor.services.cn_study import recall
    for student,workspace in [("another","workspace"),("student","new")]:
        store=DoubtStore(flow.store.path.parent,student,"v1",workspace)
        with pytest.raises(LookupError):
            recall.command(store, other,data["receipt"],"open",0,"")
    with pytest.raises(LookupError):
        act(flow,data,cid="x"*32)
    with flow.store.write() as db:
        db.execute("UPDATE team_runs SET at=at-?",(91*training.DAY,))
    with pytest.raises(RevisionConflict):
        act(flow,data)


def test_planning_reacts_only_to_current_course_and_newer_feedback(flow):
    other,data=plan(flow)
    initial=next(p["minutes"] for p in data["plan"] if p["course_id"]==other)
    prompt="比较链式法则和二分查找"
    def run():
        return team.run(flow.store,flow.cid,prompt,[other],20,"")
    first=act(flow,data,"reveal",0,cid=other)
    assert first["state"]=="review"
    after=run()
    assert after["memory"][1]["recall_pending"] and not after["memory"][0]["recall_pending"]
    assert next(p["minutes"] for p in after["plan"] if p["course_id"]==other)>initial
    assert not after["memory"][1]["weak"]
    again=act(flow,data,"submit",1,first["answer"],other)
    assert again["state"]=="corrected"
    assert not run()["memory"][1]["recall_pending"]
    flow.upload(MATH,"课本2.md")
    with pytest.raises(RevisionConflict):
        act(flow,after,cid=other)


def test_parallel_submit_does_not_duplicate(flow):
    _,data=plan(flow)
    from deeptutor.services.cn_study import lesson_agents
    def submit():
        try:
            return act(flow,data,"submit",0,lesson_agents.cloze(MATH))["state"]
        except RevisionConflict:
            return "stale"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _:submit(),range(2)))==["matched","stale"]


def test_no_recall_when_time_or_evidence_is_missing(flow):
    other,data=plan(flow)
    short=team.run(flow.store,flow.cid,"比较链式法则与二分查找",[other],3,"")
    assert len(short["cards"])==1 and short["cards"][0]["course_id"]==short["plan"][0]["course_id"]
    none=team.run(flow.store,flow.cid,"火星轨道周期",[],6,"")
    assert not none["cards"]
    with pytest.raises(LookupError):
        act(flow,none)
    with pytest.raises(ValueError):
        act(flow,data,"submit",0,"  ")


def test_cannot_read_during_test(flow,monkeypatch):
    other,data=plan(flow)
    def blocked(*_):
        raise RevisionConflict
    monkeypatch.setattr(team,"_guard_independent",blocked)
    with pytest.raises(RevisionConflict):
        act(flow,data,cid=other)


@pytest.mark.parametrize("suffix",["，除非供水中断","，但还需市政批准","，只在审批通过后有效","，前提是库存足够"])
def test_exceptions_never_become_unconditional(suffix):
    text="若需求上涨，则启动生产"+suffix+"。"
    answer=team.specialize("teacher","已知需求上涨，能否推出启动生产？","",[dict(quote=text)])
    assert answer["status"]=="missing"
    assert team.condition_pair(text) is None


@pytest.mark.parametrize("extra",["结论为19。","最终答案：20/2。","计算结果为20.1。","答案为20焦耳/秒。"])
def test_competing_numeric_claims_are_not_verified(extra):
    from deeptutor.services.cn_study import native_team
    with pytest.raises(native_team.Mismatch):
        native_team.check_values("最终结果为20。"+extra,[20])


def test_incorrect_operator_explanation_with_correct_line_is_withdrawn():
    from deeptutor.services.cn_study import native_team
    with pytest.raises(native_team.Mismatch):
        native_team.checked_code("第2行的 ^ 并不是异或，应该换用 **。","def square(x):\n    return x ^ 2")


def test_concepts_with_one_character_each_survive_headers():
    rows=[dict(quote="工程技术基础教程",filename="f",ref=str(i),section="工程技术基础",
               digest="d",page=i,formula=False) for i in range(510)]
    rows[-1].update(quote="轴与轮之间通过键连接，从而实现两者之间的转矩传递。")
    hits=team.textbook_hits("工程技术基础中的轮和轴是什么关系？",rows)
    assert any("转矩传递" in r["quote"] for r in hits)


def test_answer_does_not_leak_via_alias_cards(flow):
    other,data=plan(flow)
    opened=act(flow,data)
    wrong=act(flow,data,"submit",0,"非本人记录")
    assert wrong["answer"] not in opened["prompt"]
    with flow.store.write() as db:
        db.execute("UPDATE team_runs SET payload=json_remove(payload,'$.recall')")
    assert not team_memory.history(flow.store,other)[0]["cards"]
    with pytest.raises(LookupError):
        act(flow,data)


def test_endpoint_is_bound_to_server_receipt_and_revision(flow,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from deeptutor.api.routers import practice
    _,data=plan(flow)
    monkeypatch.setattr(practice,"_doubts",lambda _:flow.store)
    app=FastAPI()
    app.include_router(practice.router)
    client=TestClient(app)
    url=f"/cn/v1/courses/{flow.cid}/team/recall"
    body=dict(receipt=data["receipt"],action="open",revision=0)
    assert client.post(url,json=body).status_code==200
    for delta in (dict(answer="forged"),dict(action="promote"),dict(revision=True),
                  dict(answer="x"*121),dict(goal="anything")):
        assert client.post(url,json=body|delta).status_code==422
    assert client.post(url,json=body|dict(receipt="f"*32)).status_code==404
    assert client.post(url,json=body|dict(action="reveal")).status_code==200
    assert client.post(url,json=body).status_code==409


def test_one_course_does_not_clear_other_objectives(flow):
    flow.upload(MATH+"\n"+OTHER)
    math=team.run(flow.store,flow.cid,"讲解链式法则",[],12,"")
    first=act(flow,math,"reveal")
    binary=team.run(flow.store,flow.cid,"讲解二分查找",[],12,"")
    other=act(flow,binary,"reveal")
    assert other["answer"]!=first["answer"]
    act(flow,binary,"submit",1,other["answer"])
    after=team.run(flow.store,flow.cid,"讲解链式法则",[],12,"")
    assert after["memory"][0]["recall_pending"]


def test_unfamiliar_material_takes_priority_over_an_unrelated_old_gap(flow):
    flow.upload(MATH)
    flow.ask("链式法则怎么用？")
    flow("subjective")
    flow("submit",answer="相加")
    flow.upload("若库存短缺，则需要补货。若需要补货，则启动采购。若启动采购，则生成订单。","管理.md")
    result=team.run(flow.store,flow.cid,"已知库存短缺，能否推出生成订单？",[],20,"")
    m=result["memory"][0]
    assert m["weak"]==["链式法则"]
    assert m["goal"]=="" and m["focus"] is None
    assert "链式法则" not in result["plan"][0]["title"]
    feedback=act(flow,result,"reveal")
    assert feedback["goal"]=="" and not feedback["retest_after"]


def test_history_rechecks_each_distinct_citation_once_per_lookup(flow,monkeypatch):
    from deeptutor.services.cn_study import sources
    flow.upload(MATH)
    for _ in range(4):
        team.run(flow.store,flow.cid,"讲解链式法则",[],10,"")
    counted=[]
    real=sources.validate_citation
    def validate(row):
        counted.append(row["id"])
        return real(row)
    monkeypatch.setattr(sources,"validate_citation",validate)
    assert len(team_memory.history(flow.store,flow.cid))==4
    assert len(counted)==1
    def unavailable(_):
        raise LookupError
    monkeypatch.setattr(sources,"validate_citation",unavailable)
    assert not team_memory.history(flow.store,flow.cid)
