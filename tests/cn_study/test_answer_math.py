import asyncio
import json
import random
from types import SimpleNamespace

import pytest

from scripts import joint_model as joint
from scripts.answer_math import calculation, graph_answer


def exercise():
    return dict(rows=[[1,4],[5],[2,3]],
                edges=[[1,5],[2,1],[2,3],[3,5],[4,1],[4,3],[5,2],[5,4]],
                asks=[["pair",2,5,[1,2,3,4]],["pair",5,5,[1,2,3,4]],
                      ["all",4],["closed",4],["reach"]])


def test_walks_from_different_starts():
    values, text = graph_answer(exercise())
    assert values==[[0,2,0,0],[0,0,4,0],32,12,[[1]*5]*5]
    assert "v2→v1" in text
    changed=exercise()
    changed["edges"][1]=[1,2]
    assert graph_answer(changed)[0]!=values


def test_random_graphs_against_path_enumeration():
    rng=random.Random(310)
    for n in range(2,7):
        for _ in range(6):
            labels=list(range(1,n+1))
            edges=[[i,j] for i in labels for j in labels if rng.random()<0.45] or [[1,2]]
            paths=[[x] for x in labels]
            counts=[]
            closed=0
            reach=[[0]*n for _ in labels]
            for k in range(1,n+1):
                paths=[p+[j] for p in paths for i,j in edges if i==p[-1]]
                closed+=sum(p[0]==p[-1] for p in paths)
                counts.append(sum(p[0]==1 and p[-1]==n for p in paths))
                for path in paths:
                    reach[path[0]-1][path[-1]-1]=1
            values,_=graph_answer(dict(rows=[labels],edges=edges,asks=[
                ["pair",1,n,labels],["all",n],["closed",n],["reach"]]))
            assert values==[counts,len(paths),closed,reach]


@pytest.mark.parametrize("expr,result",[
    ("0.1+0.2","3/10"),("1/3+1/6","1/2"),("-2^2","-4"),
    (["mul",[[1,2]],[[2],[3]]],"[[8]]"),(["det",[[0,3],[4,5]]],"-12"),
    (["solve",[[1,2],[1,-1]],[[3],[0]]],"[[1], [1]]"),
    (["pow",[[1,1],[1,0]],4],"[[5, 3], [3, 2]]"),
    (["C",10,2],"45"),(["P",10,2],"90"),
    ("1/0",None),("9^900000",None),("open('file')",None),
    ("1.0.__class__",None),(["pow",[[1]],-2],None),
])
def test_exact_bounded(expr,result):
    assert calculation(expr)==result


def test_explicit_return_vertex():
    graph=exercise()
    graph["asks"][1:2]=[["trace",k] for k in range(1,5)]
    item=joint.read_record(json.dumps(dict(text="求v5到v5长度为1，2，3，4的回路数",graph=graph)))
    assert item["graph"]==exercise()


def test_no_arbitrary_pick_when_images_conflict(monkeypatch):
    readings=iter(["3+1","2+1","4+1"])
    async def read(*args):
        return json.dumps({"text":next(readings)})
    monkeypatch.setattr(joint,"qwen",read)
    from scripts import diagram_check
    monkeypatch.setattr(diagram_check,"focus",lambda image:image)
    assert asyncio.run(joint.read_picture(None,{},lambda _:None))==("UNREADABLE",None)


def test_bad_majority_cannot_override_counts(monkeypatch):
    async def wrong(*args):
        return '{"answer":"bad","values":[25]}'
    monkeypatch.setattr(joint,"qwen",wrong)
    client=SimpleNamespace(ark=SimpleNamespace(models=list(joint.ark.RATES)),specialist=wrong)
    packet=dict(graph=exercise(),topic="图",question="求解",image={},quotes="")
    result=asyncio.run(joint.collaborate(client,packet,lambda _:None))
    assert "**32**" in result["answer"] and "bad" not in result["answer"]
    assert "0/3" in result["summary"]


def test_direction_check_reacts_to_reversed_arrow():
    import numpy as np
    from scripts.diagram_check import arrow
    mask=np.zeros((80,200),dtype=bool)
    mask[39:42,10:191]=True
    for depth in range(20):
        for sign in (-1,1):
            mask[40+sign*depth,100-depth:103-depth]=True
    left,right=np.array([10,40]),np.array([190,40])
    assert arrow(mask,left,right)==1
    assert arrow(mask[:,::-1],left,right)==-1
    mask[:38]=False
    assert arrow(mask,left,right)==0


def test_direct_expression_uses_exact_result(monkeypatch):
    async def wrong(*args):
        raise AssertionError("pure arithmetic should not need a model")
    monkeypatch.setattr(joint,"qwen",wrong)
    client=SimpleNamespace(ark=SimpleNamespace(models=list(joint.ark.RATES)),specialist=wrong)
    packet=dict(topic="",question="计算 1/3+2/5",image=None,quotes="")
    result=asyncio.run(joint.collaborate(client,packet,lambda _:None))
    assert "11/15" in result["answer"] and "99" not in result["answer"]
    assert result["roles"] == ["本机有理数精确计算"]
