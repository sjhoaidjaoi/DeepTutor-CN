import asyncio
from types import SimpleNamespace
from scripts import joint_model as joint
from scripts.diagram_math import area, motion, exact_diagram


def test_labels_are_attached_to_their_objects():
    def key(*items):
        return joint.signature(dict(text="求解", diagram=list(items)))
    assert key("AD=9 cm", "BD=16cm") == key("DB=16cm", "AD=9cm")
    assert key("AD=9cm", "BD=16cm") != key("AD=16cm", "BD=9cm")
    assert key("R1并联R2") != key("R1串联R2")
    assert key("(4,-3)") != key("(4,3)")
    assert joint.read_record('{"text":"求解","diagram":[{}]}') is None


def test_exact_bounds_and_different_lines():
    answer = area(["y=x^2","y=x+2"])
    assert "F(-1)=-7/6" in answer and "F(2)=10/3" in answer and "=9/2" in answer
    assert "=32/3" in area(["y=-2x+3","y=x^2"])
    assert area(["y=x^2","y=x+2","y=2x"]) is None
    assert area(["y=x^2","y=x-3"]) is None


def test_split_at_zero_and_decline_partial_intervals():
    labels = ["t/s","v/(m/s)","(0,6)","(4,-2)"]
    result = motion(labels, "0到4 s")
    assert "得到 8 m" in result and "得到 10 m" in result
    assert motion(labels, "0到3 s") is None
    assert motion(labels + ["(4,1)"], "0到4 s") is None
    assert motion(["t/s","v/(km/h)"]+labels[2:], "0到4 s") is None


def test_hints_are_not_overridden():
    topic = "求图中两条曲线在两个交点之间围成的阴影面积。\n图示标注：y=x^2；y=x+2"
    assert exact_diagram(topic, "只给提示") is None
    assert "9/2" in exact_diagram(topic, "求解")


def test_confirmed_graph_skips_llm_arithmetic():
    graph = dict(rows=[[1,2]], edges=[[1,2],[2,1]], asks=[["all",4]], confirmed=True)
    packet = dict(graph=graph, topic="求通路数", question="求解", image="img", quotes="")
    stages = []
    result = asyncio.run(joint.collaborate(SimpleNamespace(ark=None), packet, stages.append))
    assert "**2**" in result["answer"]
    assert "0/0" not in result["summary"] and "部分核验未完成" not in result["roles"]


def test_repeated_source_label_requires_matching_voltage():
    text = "电源电压恒为 12 V，开关 S 已闭合。"
    def key(*items):
        return joint.signature(dict(text=text, diagram=list(items)))
    assert key("S","12V","R1=2Ω") == key("U=12V","R1=2Ω")
    assert key("U=10V","R1=2Ω") != key("U=12V","R1=2Ω")


def test_motion_request_scope():
    topic = "物体做直线运动，图中各段均为直线。求0到4s内的位移、路程与平均速度。\n图示标注：t/s；v/(m/s)；(0,6)；(4,-2)"
    assert "得到 10 m" in exact_diagram(topic,"请解答这道题")
    assert exact_diagram(topic,"假如时间变成3秒呢") is None
    assert exact_diagram(topic.replace("直线。","曲线。"), "求解") is None
