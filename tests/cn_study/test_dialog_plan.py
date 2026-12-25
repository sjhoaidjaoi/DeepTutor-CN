import asyncio
from types import SimpleNamespace
import pytest
from scripts import joint_model as j
from scripts.dialog_plan import plan
from deeptutor.services.cn_study.home_chat import TemporaryFailure


def packet(q):
    return dict(question=q, image=None, history=[], topic="", quotes="")


@pytest.mark.parametrize("q,lead,helpers", [
    ("谢谢你！","豆包",0), ("什么是机会成本","千问",0),
    ("用Python写二分查找","DeepSeek",1), ("翻译成英文：新学期","豆包",1),
    ("比较这两个方案的优缺点","千问",2), ("求解方程 x+2=5","核算",0)
])
def test_plan(q, lead, helpers):
    route = plan(packet(q))
    assert route.lead == lead and len(route.tasks) == helpers


def test_only_stream_final_and_reset_on_transport_failure(monkeypatch):
    events=[]
    async def specialist(model, messages, publish):
        assert model==j.ark.DEEPSEEK and "边界" in messages[-1]["content"]
        publish("中断")
        raise TemporaryFailure
    async def respond(client, request, publish):
        text = "边界" if "只完成这一项" in request["prompt"] else "最终内容"
        publish(text)
        return dict(answer=text)
    monkeypatch.setattr(j.managed, "reply", respond)
    client=SimpleNamespace(ark=SimpleNamespace(models=list(j.ark.RATES)),specialist=specialist)
    result=asyncio.run(j.collaborate(client,packet("给出python代码"),events.append))
    assert result["answer"]=="最终内容"
    assert [e for e in events if "stage" not in e]==[dict(delta="中断"),dict(reset=True),dict(delta="最终内容")]


def test_bound_never_streams_unchecked_citations(monkeypatch):
    events=[]
    async def respond(client, request, publish):
        publish("无效引用[99]")
        return dict(answer="NO_MATCH")
    monkeypatch.setattr(j.managed,"reply",respond)
    result=asyncio.run(j.collaborate(SimpleNamespace(ark=None),dict(packet("解释定义"),quotes="[1] 定义"),events.append))
    assert result["answer"]=="NO_MATCH" and all("delta" not in e for e in events)


def test_linear_is_exact_and_preserves_other_requests():
    from scripts.dialog_plan import arithmetic
    assert arithmetic("已知 3x+5=20，求解并逐步验算")["verified"]=="x=5"
    assert arithmetic("-3x-1=1")["verified"]=="x=-2/3"
    for text in ["0x+1=3","只给提示 2x+1=3","解释为什么 3x+5=20","x^2=1"]:
        assert arithmetic(text) is None
    assert plan(packet("计算机组成原理是什么")).intent=="知识问答"


def test_short_comparison_does_not_skip_requested_checks():
    assert not plan(packet("比较数组与链表的优缺点，80字以内")).tasks
    assert plan(packet("比较两种方案，交叉验证后简答")).tasks
    assert plan(packet("求解方程，简短回答")).lead=="核算"


def test_physics_image_and_changed_condition_retain_domain():
    question=dict(packet("给出步骤和单位"),image=True,topic="物体质量为2 kg，从静止开始，求3秒末速度和位移")
    assert plan(question).intent=="物理"
    follow=dict(packet("如果改为6 N，重新算。"),history=[question])
    assert plan(follow).intent=="物理"
    assert plan(dict(packet("刚才第二个结果为什么要除以二？一句话说明。"),history=[follow])).intent=="追问解释"


@pytest.mark.parametrize("a,b", [("5 kg","5 g"),("5 m","5 cm"),("至少3次","至多3次"),("不放回抽2次","有放回抽2次")])
def test_ocr_needs_matching_units_and_qualifiers(a,b):
    assert j.signature({"text":a})!=j.signature({"text":b})


def test_compare_selected_graph_question_and_reuse_only_for_unchanged_graph():
    from tests.cn_study.test_answer_math import exercise
    graph = exercise()
    values, _ = j.graph_answer(graph)
    assert j.graph_match({"values":[32]},values,3)
    assert j.graph_match({"values":values},values,3)
    assert not j.graph_match({"values":[32]},values,None)
    prior = j.compact(dict(顶点=graph["rows"],有向边=graph["edges"],小问=graph["asks"],结果=values))
    history=[{"verified":prior}]
    answer=j.graph_followup("第4问呢？为什么要看对角线？",history)["answer"]
    assert "对角线" in answer and "**12**" in answer and "**（3）" not in answer
    assert not j.graph_followup("去掉一条边后第4问呢？",history)
