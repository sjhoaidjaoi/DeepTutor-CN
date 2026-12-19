"""06-M offline tests. No network credentials or user course."""
import asyncio
import json
from threading import Event
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import lesson_agents, live_study, open_practice, training

CHAIN="链式法则要求复合函数求导时将外层导数乘以内层导数。"
QUESTION="换成复合函数 f(x)=(3x+1)² 在 x=2 处的导数，用链式法则如何计算？"


class Stream:
    personal=adaptive=compact=progressive=True
    def __init__(self,ending="42。"):
        self.ending=ending
        self.pause=Event()
        self.done=Event()
        self.count=0

    async def teach_stream(self,data,publish):
        self.count+=1
        publish("内层")
        await asyncio.to_thread(self.pause.wait,5)
        text="导数为3，相乘得到"+self.ending
        publish(text)
        self.done.set()
        return "内层"+text

    async def embed(self,strings):
        raise AssertionError("exact proof needs no embedding")


def start(flow,monkeypatch,model,question=QUESTION):
    monkeypatch.setattr(lesson_agents,"provider",model)
    flow.upload(CHAIN)
    return live_study.stream(flow.store,flow.cid,dict(action="ask",request_id=uuid4().hex,
                                  minutes=10,cloud=True,question=question))


def test_first_character_while_upstream_is_blocked(flow,monkeypatch):
    model=Stream()
    frames=start(flow,monkeypatch,model)
    try:
        for f in frames:
            if f["type"]=="delta":
                assert f["text"]=="内" and not model.done.is_set()
                with flow.store.read() as db:
                    assert training._exposures(db,(flow.store.owner,flow.cid))["calculus"]
                break
        else:
            pytest.fail("expected a live character before completion")
    finally:
        model.pause.set()
    rest=list(frames)
    t=rest[-1]["task"]
    assert "内"+"".join(f["text"] for f in rest if f["type"]=="delta")==t["lesson"]
    assert len(t["log"])==5 and t["model"] and t["mission"]["parallel"]
    assert model.count==1 and t["state"]=="ready" and not t["vector"]


def test_wrong_final_number_replaced_without_second_send(flow,monkeypatch):
    model=Stream("41。")
    model.pause.set()
    frames=list(start(flow,monkeypatch,model))
    t=frames[-1]["task"]
    assert "42" in t["lesson"] and "41" not in t["lesson"]
    assert t["fallback"] and not t["model"] and model.count==1
    assert any(x["type"]=="discard" for x in frames)


def test_pretest_keeps_model_hidden(flow,monkeypatch):
    model=Stream()
    model.pause.set()
    frames=list(start(flow,monkeypatch,model,"先测后讲，"+QUESTION))
    assert not any(x["type"] in ("delta","content") for x in frames)
    assert frames[-1]["task"]["state"]=="answer" and model.count==1


def test_sse_reading_does_not_expose_reasoning():
    from scripts import cn_study_stream as channel
    async def lines(stop=True):
        for row in [dict(choices=[dict(delta={"reasoning_content":"private"})]),
                    dict(choices=[dict(delta={"content":"中"})]),
                    dict(choices=[dict(delta={"content":"文"},finish_reason="stop")]),
                    dict(choices=[],usage=dict(prompt_tokens=4,completion_tokens=2,total_tokens=6))]:
            yield "data: "+json.dumps(dict(model="qwen3.7-plus",**row))
        if stop:
            yield "data: [DONE]"
    observed=[]
    answer=asyncio.run(channel.decode(lines(),observed.append))
    assert observed==["中","文"] and answer["text"]=="中文"
    with pytest.raises(channel.studio.pilot.Stop):
        asyncio.run(channel.decode(lines(False),lambda _:None))


@pytest.mark.parametrize("skill,answer,expected",[
 ("chain","不能把两个导数相加，应当将外层导数和内层导数相乘。","pass"),
 ("chain","外函数求导后乘里面函数的变化率。","pass"),
 ("entry","取左边一行与右边一列，逐对相乘后累加。","pass"),
 ("energy","速度平方非负，零速时动能为零，因此动能不会为负。","pass"),
 ("chain","外层导数和内层导数相乘，也可以相加。","conflict"),
 ("entry","左矩阵的行和右矩阵的列对应相乘，不用相加。","conflict"),
 ("energy","速度平方非负，速度为零时动能不为零。","conflict"),
 ("chain","外层导数与内层导数相乘吗？","review"),
])
def test_contrastive_rubric(skill,answer,expected):
    t=dict(exercise=dict(skill=skill,subjective=True),round=1)
    assert open_practice.grade(t,answer)["level"]==expected

def test_profile_and_repeated_gap(flow):
    from types import SimpleNamespace
    from time import time_ns
    flow.upload("矩阵乘法规则是左矩阵对应行与右矩阵对应列进行点积，即对应元素乘积求和。")
    for _ in range(2):
        flow.ask("如何做矩阵乘法？")
        flow("subjective")
        t=flow("submit",answer="左矩阵对应行和右矩阵对应列对应相乘。")
        assert t["profile"]["weak"][0]["missing"]==["求和"]
    with flow.store.read() as db:
        signals=training._corrections(SimpleNamespace(db=db,scope=(flow.store.owner,flow.cid),
                                      now=time_ns()//1000000),[],lambda _:True)
        assert signals["entry"]==(4,"repeat")
    t=flow.ask("如何做矩阵乘法？")
    assert "求和" in t["plan"][0]["title"]


def test_cancel_during_generation(flow,monkeypatch):
    model=Stream()
    frames=start(flow,monkeypatch,model)
    for frame in frames:
        if frame["type"]=="delta":
            flow("cancel")
            model.pause.set()
            break
    with pytest.raises((LookupError,live_study.RevisionConflict)):
        list(frames)
    assert live_study.latest(flow.store,flow.cid)["state"]=="cancelled"
    assert model.count==1


def test_long_book_relation_not_isolated_heading():
    rows=[dict(section="2.1 函数",quote="复合函数的定义域有何规定。") for _ in range(502)]
    rows.extend([dict(section="2.1 函数",quote="极限与连续性密切相关，连续要求函数值和极限相等。"),
                 dict(section="2.2 连续性",quote="研究连续性的性质。")])
    assert "极限" in lesson_agents.search("极限与连续性有什么关系？",rows)[0]["quote"]

def test_intermediate_value_is_not_final_answer():
    from deeptutor.services.cn_study import progressive,formula_check
    task=dict(source=dict(quote=CHAIN),calculation=formula_check.compute(QUESTION,[dict(quote=CHAIN)]))
    gap=dict(term="导数",blank=CHAIN.replace("导数","____"))
    valid="设内层为3x+1，内层导数为3。外层导数为14。两者相乘，最终结果为42。"
    assert progressive.verify(task,valid,gap,lesson_agents)["lesson"]==valid
    for bad in ("内层导数为4。结果为42。","最终结果为41。内层导数为3。","结果为41，又说结果为42。"):
        with pytest.raises(ValueError):
            progressive.verify(task,bad,gap,lesson_agents)


def test_local_proof_continuation_only(tmp_path):
    from scripts import cn_study_stream as m
    from deeptutor.services.cn_study import formula_check
    client=m.StreamClient(tmp_path,"ws-local","",trial=True)
    q=m.studio.QUESTIONS[1]
    trusted=formula_check.compute(q,[dict(quote=CHAIN)])["text"]
    client.accepted(m.studio.QUERIES[0],"已通过的讲解")
    history=[[m.studio.QUESTIONS[0][:48],"已通过的讲解"],[q[:48],trusted[:48]]]
    assert client._allow_history(m.studio.QUERIES[2],history)
    history[1][1]="私人材料"
    assert not client._allow_history(m.studio.QUERIES[2],history)

def test_supplement_limit_and_no_grading(tmp_path):
    from scripts import cn_study_speed as speed
    client=speed.SpeedClient(tmp_path,"ws-local","",trial=True)
    assert client.embedding_limit==2 and client.text_limit==6 and not client.assessment
    with pytest.raises(speed.studio.pilot.Stop):
        asyncio.run(client.assess({}))
    with pytest.raises(speed.studio.pilot.Stop):
        asyncio.run(client.embed(["unapproved"]))
    for kind,count in [("llm",6),("embedding",2)]:
        for _ in range(count):
            key=client.budget.reserve(kind)
            client.budget.finish(key,50,10 if kind=="llm" else 0)
        with pytest.raises(speed.studio.pilot.Stop):
            client.budget.reserve(kind)
    assert client.budget.summary()["reserved_micro"]==98500
