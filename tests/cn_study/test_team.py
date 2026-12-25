"""06-O. Real local registry, protected course snapshots and adaptive planning."""
import json
from threading import Barrier

import pytest

from deeptutor.services.cn_study import course_files, training

MATH = "链式法则要求复合函数求导时将外层导数乘以内层导数。"
CS = "二分查找要求数组有序，使用左闭右开区间，每次缩小区间。"
Q = "求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。对比二分查找和链式法则的课程资料，检查 Python 代码。"


def run(flow, question=Q, others=(), minutes=18, code=""):
    from deeptutor.services.cn_study import team
    return team.run(flow.store, flow.cid, question, list(others), minutes, code)


def pair(flow):
    flow.upload(MATH)
    cid = flow.store.course_change("", 0, "create", dict(course="程序设计", term="冬季"))
    course_files.upload(flow.store, cid, 1, "编程.md", CS.encode())
    return cid


def test_selective_and_concurrent(flow, monkeypatch):
    cid = pair(flow)
    single = run(flow, "求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。")
    assert [s["role"] for s in single["branches"]] == ["solve"]
    assert CS not in str(single) and "20" in single["branches"][0]["text"]
    from deeptutor.services.cn_study import team
    barrier = Barrier(3, timeout=5)
    original = team.specialize

    def overlap(*args):
        barrier.wait()
        return original(*args)

    monkeypatch.setattr(team, "specialize", overlap)
    data = run(flow, others=[cid], code="def f(x):\n    return x ^ 2")
    solve, research, code = data["branches"]
    assert [r["role"] for r in data["branches"]] == ["solve","research","code"]
    assert all(r["status"] == "done" for r in data["branches"])
    assert "20" in solve["text"] and solve["steps"]
    assert "CIT-" in research["text"] and "**" in code["text"]
    assert {r["course_id"] for r in data["sources"]} == {cid,flow.cid}
    assert sum(r["minutes"] for r in data["plan"]) == 18
    assert data["parallel"] and data["memory"][1]["attempts"] == 0
    assert {t["role"] for t in data["trace"]} >= {"knowledge","validator","planner"}
    with flow.store.read() as db:
        assert training._exposures(db,(flow.store.owner,flow.cid))["calculus"] > 0
        assert not db.execute("SELECT 1 FROM review_plans").fetchone()


def test_code_never_executes(flow, tmp_path):
    file = tmp_path/"unexpected"
    out = run(flow, "检查 Python 代码", code=f"open({str(file)!r},'w')\nprint(3/0)")
    assert "零" in out["branches"][0]["text"] and not file.exists()
    assert str(file) not in str(out)
    assert "语法" in run(flow, "编程", code="if :")["branches"][0]["text"]


def test_missing_is_not_evidence(flow):
    out = run(flow,"对比海洋温盐的研究文献")
    assert not out["sources"] and out["branches"][0]["status"]=="missing"


def test_failing_branch_isolated(flow, monkeypatch):
    from deeptutor.services.cn_study import team
    cid = pair(flow)
    original = team.specialize

    def fail(role, *args):
        if role == "research":
            raise RuntimeError("private error")
        return original(role,*args)

    monkeypatch.setattr(team,"specialize",fail)
    out = run(flow,others=[cid])
    assert "private error" not in str(out)
    assert out["branches"][1]["status"]=="recovered"
    assert out["branches"][0]["status"]=="done"


def test_tampered_calculation_is_repaired(flow, monkeypatch):
    from deeptutor.services.cn_study import team
    flow.upload(MATH)
    original = team.specialize

    def wrong(*args):
        result = original(*args)
        result["text"]="结果为999"
        return result

    monkeypatch.setattr(team,"specialize",wrong)
    out=run(flow, "求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。")
    assert out["branches"][0]["status"] == "recovered"
    assert "结果为999" not in str(out) and "999" not in str(out["branches"])
    assert "20" in out["branches"][0]["text"]


def test_scope_and_pretest(flow):
    cid=pair(flow)
    with pytest.raises(ValueError):
        run(flow, others=[flow.cid])
    with pytest.raises(LookupError):
        run(flow, others=["f"*32])
    flow.store.course_change(cid,2,"archive",{})
    with pytest.raises(LookupError):
        run(flow, others=[cid])
    flow.ask("先测后讲，链式法则怎么用？")
    from deeptutor.services.cn_study.store import RevisionConflict
    with pytest.raises(RevisionConflict):
        run(flow)


def test_long_memory_and_time(flow):
    cid = pair(flow)
    flow.ask("链式法则怎么用？")
    flow("subjective")
    flow("submit", answer="内层导数和外层导数相加")
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?",(45*training.DAY,))
    out = run(flow,"复习链式法则和二分查找",others=[cid],minutes=4)
    m=out["memory"][0]
    assert m["attempts"]==1 and m["recent"]==0 and m["weak"]
    assert out["plan"][0]["course_id"]==flow.cid
    assert sum(r["minutes"] for r in out["plan"])==4
    assert "内层导数和外层导数相加" not in json.dumps(out, ensure_ascii=False)
    assert len(out["deferred"])==1
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?",(60*training.DAY,))
    assert run(flow)["memory"][0]["attempts"]==0



def test_cross_course_disagreement(flow):
    flow.upload("二分查找要求数组有序，查找时可折半缩小区间。")
    cid=flow.store.course_change("",0,"create",dict(course="实验课",term="秋"))
    course_files.upload(flow.store,cid,1,"异议.md","二分查找不需要数组有序，也可以直接查找。".encode())
    out=run(flow,"对比二分查找是否要求数组有序",others=[cid])
    assert "冲突" in out["branches"][0]["text"]
    assert out["branches"][0]["status"] == "missing"


def test_new_same_subject_course_protects_transfer(flow):
    cid=pair(flow)
    run(flow, "讲解链式法则")
    with flow.store.read() as db:
        assert "calculus" in training._exposures(db,(flow.store.owner,cid))


def test_team_cannot_reveal_other_course_during_independent_attempt(flow):
    cid=pair(flow)
    with flow.store.write() as db:
        db.execute("INSERT INTO drills VALUES(?,?,?,?)",(flow.store.owner,cid,"test",
                   json.dumps(dict(id="test",status="open",condition="full",goal="stack"))))
    from deeptutor.services.cn_study.store import RevisionConflict
    with pytest.raises(RevisionConflict):
        run(flow, "讲解链式法则")


def test_schedule_weights_current_error_above_old_error(flow):
    cid=pair(flow)
    flow.ask("链式法则怎么用？")
    flow("subjective")
    flow("submit",answer="外层导数和内层导数相加")
    recent = run(flow,others=[cid])["plan"][0]["minutes"]
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?",(45*training.DAY,))
    old = run(flow,others=[cid])["plan"][0]["minutes"]
    assert recent > old


def test_bad_source_changed_while_working(flow,monkeypatch):
    from deeptutor.services.cn_study import team
    from deeptutor.services.cn_study.store import RevisionConflict
    flow.upload(MATH)
    original=team.specialize
    def stale(*args):
        with flow.store.write() as db:
            db.execute("UPDATE courses SET revision=revision+1 WHERE id=?",(flow.cid,))
        return original(*args)
    monkeypatch.setattr(team,"specialize",stale)
    with pytest.raises(RevisionConflict):
        run(flow,"复习链式法则")
    with flow.store.read() as db:
        assert not db.execute("SELECT 1 FROM team_exposures").fetchone()


def test_ambiguous_equations_never_merge(flow):
    flow.upload(MATH)
    data = run(flow,"求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。求复合函数 f(x)=(3x+1)² 在 x=2 处的导数。")
    assert data["branches"][0]["status"]=="missing" or "42" in data["branches"][0]["text"]


def test_no_topic_leak_from_other_course(flow):
    cid = pair(flow)
    result=run(flow, "讲解链式法则", others=[cid])
    assert result["memory"][1]["goal"] == ""


def test_checker_not_fooled_by_invalid_formula_engine(flow,monkeypatch):
    from deeptutor.services.cn_study import formula_check
    flow.upload(MATH)
    original=formula_check.compute

    def regression(*args):
        valid = original(*args)
        return dict(valid, value=98,text="结果为98。") if valid else None

    monkeypatch.setattr(formula_check,"compute",regression)
    out=run(flow,"求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。")
    assert "98" not in out["branches"][0]["text"]
    assert out["branches"][0]["status"]!="done"


def test_partial_timeout_isolated(flow,monkeypatch):
    import time
    from deeptutor.services.cn_study import team
    cid=pair(flow)
    monkeypatch.setattr(team,"BRANCH_TIMEOUT",0.15,raising=False)
    original=team.specialize

    def slow(role,*args):
        if role=="code":
            time.sleep(1)
        return original(role,*args)
    monkeypatch.setattr(team,"specialize",slow)
    out=run(flow,others=[cid])
    assert out["branches"][2]["status"]=="recovered"
    assert out["branches"][0]["status"]=="done"
    assert any(row.get("failed") for row in out["trace"])


@pytest.mark.parametrize("minutes", [3,5,6,7,13,179,180])
def test_total_minutes_distributed_once(flow,minutes):
    cid=pair(flow)
    result=run(flow,others=[cid],minutes=minutes)
    assert sum(item["minutes"] for item in result["plan"])==minutes
    assert all(x["minutes"]>=3 for x in result["plan"])
    assert len(result["plan"]) == min(2,minutes//3)


def test_multi_role_teach_then_practice(flow):
    flow.upload(MATH)
    result=run(flow,"讲解链式法则，再出一道练习题")
    assert [b["role"] for b in result["branches"]]==["teacher","practice"]
    assert "____" in result["branches"][1]["text"]
    assert "链式法则" in result["branches"][0]["text"] or "内层" in result["branches"][0]["text"]


def test_research_distinguishes_course_and_evidence(flow):
    cid = pair(flow)
    research = run(flow,"对比二分查找和链式法则",others=[cid])["branches"][0]
    assert "有序" in research["text"] and "内层" in research["text"]


def test_verified_matrix_and_energy(flow):
    flow.upload("矩阵乘法规则是左矩阵对应行与右矩阵对应列进行点积，即对应元素乘积求和。\n动能等于质量乘以速度的平方再除以二，因此动能非负。")
    q="矩阵乘积第一行是 (1,2)，第二列是 (3,4)，结果是多少？质量为二千克，速度为负三米每秒，动能是多少焦耳？"
    row=run(flow,q)["branches"][0]
    assert row["status"]=="done" and "11" in row["text"] and "9 焦耳" in row["text"]


def test_unsupported_calculation_replans_once_to_teaching(flow):
    flow.upload(MATH)
    result = run(flow, "求复合函数的导数，链式法则怎么用？")
    assert [r["role"] for r in result["branches"]] == ["solve", "teacher"]
    assert result["branches"][0]["status"] == "missing"
    assert result["branches"][1]["status"] == "done"
    assert not result["parallel"]
    assert [r["role"] for r in result["trace"]] == [
        "knowledge", "solve", "validator", "teacher", "validator", "planner"
    ]


def test_last_explanation_blocks_stale_due_priority(flow, monkeypatch):
    from deeptutor.services.cn_study import team

    now = 1000 * training.DAY
    monkeypatch.setattr(team.evidence, "summarize", lambda *_: (
        {"chain": "needs_retest"}, {"calculus": {"next_ms": now - training.DAY}}
    ))
    with flow.store.write() as db:
        scope = flow.store.owner, flow.cid
        db.execute("INSERT INTO team_exposures VALUES(?,?,?)", (scope[0],"calculus", now-1))
        assert team._memory(db, scope, now)["due"] == []
        assert team._memory(db, scope, now + training.DAY)["due"] == ["chain"]


def test_unsupported_citation_falls_back_to_local_source(flow, monkeypatch):
    from deeptutor.services.cn_study import team

    flow.upload(MATH)
    monkeypatch.setattr(team, "_research", lambda *_: "[[CIT-1-27]] 错误引用")
    result = run(flow, "研究链式法则")
    branch = result["branches"][0]
    assert branch["status"] == "recovered"
    assert "错误引用" not in branch["text"] and MATH in branch["text"]
