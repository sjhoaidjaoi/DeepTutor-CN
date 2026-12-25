import pytest

from deeptutor.services.cn_study import team, training, course_files
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict


def test_trend_only_uses_current_valid_evidence_and_never_shares_answers(flow):
    flow.upload("链式法则要求复合函数求导时将外层导数乘以内层导数。")
    flow.ask("链式法则怎么用？")
    flow("subjective")
    flow("submit", answer="内层导数和外层导数相加")
    other = flow.store.course_change("", 0, "create", dict(course="编程", term="春"))
    course_files.upload(flow.store, other, 1, "新课.md", "队列按先进先出的次序出队。".encode())
    team.run(flow.store, other, "解释队列", [], 15, "")
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?", (9*training.DAY,))
    out = team.trends(flow.store, [other, flow.cid], 5)
    first, second = out["courses"]
    assert first["id"] == flow.cid and first["prior"] == 1 and first["recent"] == 0
    assert first["weak"] and first["minutes"] == 5 and not second["minutes"]
    assert second["sessions"] == 1 and "相加" not in str(out) and "先进先出" not in str(out)
    assert team.trends(flow.store, [other, flow.cid], 5) == out
    assert sum(c["minutes"] for c in team.trends(flow.store, [other, flow.cid], 21)["courses"]) == 21
    with flow.store.write() as db:
        db.execute("UPDATE course_lessons SET exposed_at=exposed_at-?", (90*training.DAY,))
    assert team.trends(flow.store, [flow.cid], 10)["courses"] == []
    foreign = DoubtStore(flow.store.path.parent, "someone", "v1", "workspace")
    with pytest.raises(LookupError):
        team.trends(foreign, [flow.cid], 10)


def test_trend_scope_guards(flow):
    assert team.trends(flow.store, [flow.cid], 15)["courses"] == []
    for ids, budget in (([], 20), ([flow.cid]*2, 20), ([flow.cid], 1), ([flow.cid], 181)):
        with pytest.raises(ValueError):
            team.trends(flow.store, ids, budget)
    flow.upload("链式法则要求复合函数求导时将外层导数乘以内层导数。")
    flow.ask("链式法则怎么用？")
    flow("subjective")
    with pytest.raises(RevisionConflict):
        team.trends(flow.store, [flow.cid], 15)
