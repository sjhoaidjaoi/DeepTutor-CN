"""Multi-part local tutoring through the real course pipeline and branch guard."""
import pytest

from deeptutor.services.cn_study import team

OHM = "在温度不变的欧姆导体中，欧姆定律给出电压、电流与电阻的关系 U=IR。"
PROB = "条件概率的定义为 P(A|B)=P(A∩B)/P(B)，前提是 P(B)>0。"
LINEAR = "求解二元一次方程组可用消元法，消去未知数后回代并检查两个方程。"
Q1 = "按欧姆定律，U=12V，R=4Ω，求电流"
Q2 = "条件概率 P(A∩B)=0.12，P(B)=0.3，求 P(A|B)"
Q3 = "用消元法解方程组 2x+y=5，x-y=1"


def run(flow, q):
    return team.run(flow.store, flow.cid, q, [], 18, "")


def test_teachers_and_practice_use_separate_references_and_preserve_gaps(flow):
    flow.upload("\n".join((OHM, PROB, LINEAR)))
    lesson = run(flow, "？".join((Q1, Q2, Q3, "什么是地质年代表")) + "？")
    assert lesson["parallel"]
    tutor, practice = lesson["branches"]
    assert [tutor["role"], practice["role"]] == ["teacher", "practice"]
    assert tutor["status"] == "done" and not tutor["verified"]
    units = tutor["units"]
    assert len(units) == 4 and not units[3]["refs"] and not units[3]["ok"]
    for unit, term, value in zip(units, ["欧姆", "条件概率", "消元"], ["3 A", "2/5", "x=2，y=1"]):
        assert unit["ok"] and value in unit["answer"] and len(unit["steps"]) >= 2
        assert all(term in lesson["sources"][i-1]["quote"] for i in unit["refs"])
    assert len(practice["drills"]) == 3
    assert all(d["answer"] and d["prompt"] for d in practice["drills"])
    assert sum(p["minutes"] for p in lesson["plan"]) <= 18
    assert lesson["memory"][0]["action"] == lesson["plan"][0]["title"]
    assert "1、2、3" in lesson["memory"][0]["action"] and not lesson["memory"][0]["goal"]


def test_course_comparison_uses_each_definition_and_checks_answers(flow):
    flow.upload("边际成本是每增加一单位产量所增加的成本。\n平均成本是总成本除以产量后得到的单位成本。")
    output = run(flow, "边际成本和平均成本有什么区别？")
    teacher = output["branches"][0]
    assert len(teacher["units"]) == 2 and teacher["verified"]
    assert "增加" in teacher["units"][0]["answer"] and "总成本" in teacher["units"][1]["answer"]
    assert "对照" in teacher["text"]
    assert teacher["units"][0]["refs"] != teacher["units"][1]["refs"]


@pytest.mark.parametrize("question,note,answer", [
    (Q1, OHM, "3 A"), (Q2, PROB, "2/5"), (Q3, LINEAR, "x=2，y=1"),
    (Q1.replace("4Ω", "0Ω"), OHM, None), (Q1.replace("4Ω", "4kΩ"), OHM, None),
    (Q1+"，R=3Ω", OHM, None), (Q2.replace("0.12", "0.6"), PROB, None),
    (Q2.replace("0.3", "0"), PROB, None), (Q2.replace("A|B", "B|A"), PROB, None),
    (Q1, "电阻可以测量。", None), (Q3.replace("x-y=1", "4x+2y=10"), LINEAR, "无穷多解"),
    (Q3.replace("x-y=1", "4x+2y=11"), LINEAR, "无解"),
    (Q3.replace("2x", "0.5x"), LINEAR, "x=4，y=3"),
])
def test_bounded_solver(question, note, answer):
    from deeptutor.services.cn_study.seminar import unit
    result = unit(question, [(1, {"quote": note})])
    assert result["ok"] == bool(answer)
    if answer:
        assert answer in result["answer"]


def test_forged_intermediate_answer_recomputed(flow, monkeypatch):
    flow.upload(OHM)
    original = team.specialize
    def forged(*args):
        result = original(*args)
        if args[0] == "teacher":
            result["units"][0]["answer"] = "100 A"
        return result
    monkeypatch.setattr(team, "specialize", forged)
    result = run(flow, Q1)
    tutor = result["branches"][0]
    assert tutor["status"] == "recovered"
    assert "100 A" not in str(tutor) and "3 A" in str(tutor)


def test_mixed_implications_bind_global_references_and_do_not_invert(flow):
    flow.upload(OHM+"\n若库存短缺，则需要补货。\n若需要补货，则启动采购。\n若启动采购，则生成订单。")
    result = run(flow, Q1+"？已知库存短缺，能否推出生成订单？已知生成订单，能否推出库存短缺？")
    tutor, practice = result["branches"]
    first, forward, reverse = tutor["units"]
    assert first["ok"] and forward["ok"] and not reverse["ok"]
    assert "库存短缺 → 需要补货 → 启动采购 → 生成订单" in forward["answer"]
    assert set(first["refs"]).isdisjoint(forward["refs"])
    assert [d["number"] for d in practice["drills"]] == [1, 2]
    for step, ref in zip(forward["steps"], forward["refs"]):
        assert f"依据 {ref}，" in step
        assert "欧姆" not in result["sources"][ref-1]["quote"]


@pytest.mark.parametrize("bad", [
    Q3.replace("2x","2*x"), Q3.replace("2x","3/2x"), Q3.replace("=5","=5/2"),
    Q3.replace("=5","=5×2"), Q3.replace("=5","=5%"), Q3.replace("2x","x²+2x"),
])
def test_unsupported_equation_does_not_silently_drop_operators(bad):
    from deeptutor.services.cn_study.seminar import unit
    assert not unit(bad, [(1, {"quote": LINEAR})])["ok"]


def test_mixed_questions_keep_the_uncontested_part(flow):
    flow.upload(OHM+"\n欧姆定律的公式是 U=I/R。\n"+PROB)
    tutor, practice = run(flow, Q1+"？"+Q2+"？")["branches"]
    one, two = tutor["units"]
    assert not one["ok"] and "核对" in one["answer"] and two["ok"]
    assert [d["number"] for d in practice["drills"]] == [2]


def test_numbered_prompts_and_hard_limit(flow):
    flow.upload(OHM+"\n"+PROB)
    numbered = run(flow, "（1）"+Q1+"\n（2）"+Q2)
    assert len(numbered["branches"][0]["units"]) == 2
    assert numbered["branches"][0]["verified"]
    extra = run(flow, "？".join([Q1]*7))
    assert not extra["sources"]
    assert all(b["status"] == "missing" for b in extra["branches"])
    assert "六问" in extra["branches"][0]["text"]


def test_fully_missing_material_does_not_create_drills_or_a_false_goal(flow):
    flow.upload("队列按照先进先出的顺序移除元素。")
    result = run(flow, "什么是地质年代表？什么是冰川沉积？")
    assert not result["branches"][1]["drills"]
    assert all(not u["ok"] for u in result["branches"][0]["units"])
    assert all(not x["goal"] and not x["focus"] for x in result["memory"])
    assert "补充" in result["memory"][0]["action"]


def test_partial_keyword_match_never_becomes_an_unrelated_history_quiz(flow):
    from deeptutor.services.cn_study import team_memory
    flow.upload("二分查找要求数组有序，使用左闭右开区间，每次缩小区间。")
    result = run(flow, "解释二分查找在链表上的复杂度？什么是地质年代表？")
    assert result["sources"] and not result["plan"][0]["evidence"]
    assert not result["branches"][1]["drills"]
    assert not team_memory.history(flow.store, flow.cid)[0]["recall_state"]
