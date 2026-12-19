"""06-R course checks. All transports are offline."""
import asyncio
import pytest

from deeptutor.services.cn_study import team, team_ai, native_team
from scripts.cn_study_collaboration import FIRST, CODE, BINARY, tutor

QUOTES=[tutor.PAGES[141],tutor.PAGES[2],BINARY]


class Parallel:
    parallel_report=True

    def __init__(self):
        self.arrived=set()
        self.gate=asyncio.Event()
        self.completed=[]
        self.packets=[]

    async def generate(self, stage, packet, publish):
        self.packets.append((stage,packet["previous"]))
        if stage=="FINISH":
            result="复合函数求导与折半检索\n链式法则要求乘以内层导数。二分查找要求数组有序。"
        else:
            assert set(packet["previous"])=={"FINISH","OUTLINE"}
            self.arrived.add(stage)
            if len(self.arrived)==3:
                self.gate.set()
            await asyncio.wait_for(self.gate.wait(),2)
            result="链式法则要求乘以内层导数 [[CIT-1-01]]。二分查找要求数组有序 [[CIT-1-03]]。"
            result+="前者是复合函数中内层变化与外层变化的关系，后者是从数据的有序性推出下一步缩小范围的依据。"
        for part in [result[:4],result[4:]]:
            publish(part)
        self.completed.append(stage)
        return result


def test_parallel_report_barrier_and_actual_tokens():
    model=Parallel()
    events=[]
    r=asyncio.run(native_team.execute("research",model,FIRST,CODE,QUOTES,events.append,course_ids=[1,1,2]))
    assert model.arrived=={"INTRO","SECTION","CONCLUSION"}
    assert len(model.completed)==4
    assert r["blocks"]==1 and r["citations"]==3
    assert len([e for e in events if e.get("kind")=="native_delta"])==8
    assert "## 3." in r["text"]


def test_wrong_citation_content():
    with pytest.raises(native_team.Mismatch):
        native_team.check_links("二分查找要求数组有序 [[CIT-1-01]]。链式法则需要乘以内层导数 [[CIT-1-03]]。",QUOTES)


def test_mixed_code_claims():
    with pytest.raises(native_team.Mismatch):
        native_team._verify_code("第2行的 ^ 是异或，请换为 **。错误在第9行。",CODE)


@pytest.mark.parametrize("text",["最终结果为20/3","最终结果为20e5","答案为18。最终结果为20。"])
def test_false_numeric_suffix(text):
    with pytest.raises(native_team.Mismatch):
        native_team.check_values(text,[20])


def test_invalid_teaching_evidence():
    sources=[dict(quote="潮汐的周期与月球运动有关。"),dict(quote=BINARY)]
    assert not team_ai.checked("teacher",dict(source=1),dict(status="done"),sources,"讲解二分查找为何必须有序")


def test_conditions_have_an_answer():
    sources=[dict(quote="若财政支出保持不变且税收减少，则财政赤字扩大。")]
    teacher=team.specialize("teacher","讲解税收减少的影响","",sources)
    practice=team.specialize("practice","出练习","",sources)
    assert "前提" in teacher["text"] and "反过来" in str(teacher["steps"])
    assert "财政赤字扩大" not in practice["text"] and practice["answer"]=="财政赤字扩大"


def test_c2_due_debt_and_current_subject():
    mem=dict(weak={},due=[],attempts=0,recent=0,pending=0,ready=[])
    cs=[dict(course=k,id=k,memory=dict(mem)) for k in ("A","B")]
    cs[0]["memory"]["weak"]={"energy":3}
    rows=[dict(quote=BINARY,course_id="B")]
    for n in range(3,181):
        out=team._schedule(cs,n,rows,repair_courses={"B"})
        plan=out["plan"]
        assert sum(r["minutes"] for r in plan)==n
        assert plan[0]["course_id"]=="B" and "核对" in plan[0]["title"]


def test_neighbor_context_respects_page_and_section():
    row=dict(ref="a",section="1",filename="notes.pdf",page=1,digest="h",formula=False)
    rows=[dict(row,quote="上文描述了定义。"),dict(row,quote="相变温度是一个重要的物理量。"),
          dict(row,quote="它会随环境压强的变化而变化。"),
          dict(row,quote="禁止合并其他章节。",section="2"),
          dict(row,quote="禁止合并其他页面。",ref="b",page=2)]
    hits=team.textbook_hits("相变温度是什么？",rows)
    assert "环境压强" in hits[0]["quote"] and "禁止" not in hits[0]["quote"]


def test_only_grounded_explanation_after_review():
    material="若访问的页面不在内存，则系统需要调入页面。"
    check=lambda why:team_ai.checked("teacher",dict(source=1,why=why),dict(status="done"),
                                    [dict(quote=material)],"讲解内存页面")
    assert "why" in check("由于页面不在内存，无法直接读取，必须先调入页面。")
    assert not check("可查阅 https://invalid.example 解决问题。")
    assert not check("英镑汇率持续升高，因此影响商品价格。")


def test_c1_generated_content_counts_without_credit():
    from deeptutor.services.cn_study import lesson_agents
    original=dict(quote="对照需要核实前提。")
    added=dict(quote="复合函数求导使用链式法则，外层导数乘以内层导数。")
    expected=lesson_agents.exposures(dict(source=added))
    assert expected
    assert set(expected)<=set(team.exposed_goals(dict(sources=[original],branches=[dict(native=dict(text=added["quote"]))])))


def test_shared_budget_and_stop(tmp_path):
    from scripts.cn_study_cooperative import Round,pilot
    b=Round(tmp_path)
    active=[b.reserve("llm") for _ in range(5)]
    with pytest.raises(pilot.Stop):
        b.reserve("llm")
    with pytest.raises(pilot.Stop):
        Round(tmp_path).reserve("llm")
    for t in active:
        b.finish(t,4000,1000)
    for _ in range(15):
        b.finish(b.reserve("llm"),4000,1000)
    assert b.summary()["settled_list_price_micro"]==320000
    with pytest.raises(pilot.Stop):
        b.reserve("llm")
    other=Round(tmp_path/"other")
    (other.root/"STOP").touch()
    with pytest.raises(pilot.Stop):
        other.reserve("llm")


def test_reject_negated_sufficiency_and_strengthening():
    from scripts.cn_study_cooperative import EXTRA
    question=next(iter(EXTRA))
    quote=EXTRA[question][1]
    for unsupported in ("缺失的页面必须从后备存储调入，故非充分条件。",
                        "只要后备存储里没有页面，就一定无法恢复访问。",
                        "页面必须在后备存储中，这是恢复访问的必要条件。"):
        result=team_ai.checked("teacher",dict(source=1,why=unsupported),dict(status="done"),
                               [dict(quote=quote)],question)
        assert not result or not result.get("why")
    text=team.specialize("teacher",question,"",[dict(quote=quote)])
    assert "不能" in text["text"] and "后备存储" in text["text"]


def test_binary_interval_is_convention():
    text="二分查找严格依赖数组有序性及左闭右开区间逻辑。数组无序时算法将失效。"
    actual=native_team.qualify(text)
    assert "严格依赖" not in actual and "双闭" in actual and "可能" in actual


def test_concurrent_report_failure_cancels_siblings():
    cancelled=[]
    class Failing:
        async def generate(self,stage,packet,publish):
            if stage=="SECTION":
                await asyncio.sleep(0)
                raise ValueError("bad")
            try:
                await asyncio.sleep(4)
            except asyncio.CancelledError:
                cancelled.append(stage)
                raise
    client=native_team.ConcurrentReport(Failing(),lambda _:None)
    with pytest.raises(ExceptionGroup):
        asyncio.run(client.generate("INTRO",dict(previous=dict(FINISH="f",OUTLINE="o"),sources=QUOTES),lambda _:None))
    assert set(cancelled)=={"INTRO","CONCLUSION"} and client.parts=={}


def test_do_not_reject_qualified_economic_claim():
    from scripts.cn_study_cooperative import EXTRA
    question=list(EXTRA)[1]
    claim="价格上限高于均衡价格时没有限制原均衡交易，故不一定造成商品短缺。"
    result=team_ai.checked("teacher",dict(source=1,why=claim),dict(status="done"),
                           [dict(quote=EXTRA[question][1])],question)
    assert result.get("why")==claim
