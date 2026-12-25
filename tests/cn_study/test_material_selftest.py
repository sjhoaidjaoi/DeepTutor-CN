"""No vendor or private library required."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from deeptutor.services.cn_study import material_test as mt, training
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict

BOOK = """# 经济学
机会成本是指作出选择时放弃的其他选项中的最高收益。
边际成本是每增加一单位产量所增加的总成本。
固定成本是指在一定范围内不随产量变化而变化的成本。
"""
NOW = 1800000000000


def setup_book(flow, text=BOOK):
    flow.upload(text)
    book = flow.store.catalog()[0]["links"][0]["id"]

    def test(action="view", prev=None, clock=NOW, **kwargs):
        return mt.command(flow.store, flow.cid, action, book, (prev or {}).get("revision", ""),
                          clock=clock, **kwargs)
    return test, book


def fill(text, c=2):
    return dict(text=text, confidence=c)


def test_blind_grading_and_queue(flow):
    call, book = setup_book(flow)
    assert call()["size"] == 3
    exam = call("start", count=5)
    assert len(exam["questions"]) == 3
    assert "feedback" not in exam and "plan" not in exam
    assert exam == call()
    assert all(set(q) == {"page", "unit", "prompt", "choices"} for q in exam["questions"])
    with pytest.raises(ValueError):
        call("submit", exam, answers=[fill("机会成本")])
    with pytest.raises(ValueError):
        call("submit", exam, answers=[fill("捏造的选项")]*3)
    result = call("submit", exam, answers=[fill("边际成本"), fill("边际成本", 0), fill("固定成本")])
    assert [q["correct"] for q in result["feedback"]] == [False, True, True]
    assert result["feedback"][0]["quote"] in BOOK
    assert result["feedback"][0]["comparison"]["answer"] == "边际成本"
    assert result["feedback"][0]["comparison"]["quote"] in BOOK
    assert result["plan"]["scheduled"][0]["label"] == "机会成本"
    short = call("plan", result, minutes=3)
    assert short["plan"]["minutes"] == 3 and len(short["plan"]["deferred"]) == 1
    retry = call("review", short)
    assert retry["mode"] == "correction" and not retry["questions"][0]["choices"]
    corrected = call("submit", retry, answers=[fill(" 机会成本 ")])
    assert corrected["feedback"][0]["mistakes"] == 1
    assert corrected["plan"]["spent"] == 3 and corrected["plan"]["minutes"] == 0
    assert mt.command(flow.store, flow.cid, "view", clock=NOW) == corrected
    with pytest.raises(RevisionConflict):
        call("submit", exam, answers=[fill("固定成本")]*3)
    with flow.store.read() as db:
        assert not db.execute("SELECT * FROM c1_events").fetchall()


@pytest.mark.parametrize("text,answer", [
    ("Entropy is a measure of the number of possible microscopic configurations.", "Entropy"),
    ("牛顿第二定律是物体加速度与所受合外力之间的定量关系。", "牛顿第二定律"),
    ("第一次世界大战爆发于1914年夏季。", "１９１４"),
])
def test_delayed_is_server_timed(flow, text, answer):
    call, _ = setup_book(flow, text)
    exam = call("start")
    result = call("submit", exam, answers=[fill(answer)])
    assert result["feedback"][0]["correct"]
    assert len(result["plan"]["waiting"]) == 1
    with pytest.raises(RevisionConflict):
        call("review", result, NOW+mt.DAY-1)
    blind = call(clock=NOW+mt.DAY)
    assert blind["blind"] and not blind["feedback"] and answer not in str(blind)
    later = call("review", result, NOW+mt.DAY)
    assert later["mode"] == "delayed"
    done = call("submit", later, NOW+mt.DAY+500, answers=[fill(answer)])
    assert not done["plan"]["waiting"] and not done["plan"]["scheduled"]


def test_isolation_and_digest(flow, tmp_path):
    call, book = setup_book(flow)
    flow.upload("氢气是常温常压下一种无色无味的气体。", "化学.txt")
    exam = call("start")
    assert "氢气" not in str(exam)
    for owner in [("other", "v1", "workspace"), ("student", "v1", "other"), ("student", "v2", "workspace")]:
        with pytest.raises(LookupError):
            mt.command(DoubtStore(tmp_path, *owner), flow.cid, "view", book)
    link = next(link for link in flow.store.catalog()[0]["links"] if link["id"] == book)
    (tmp_path/"kb"/"raw"/link["filename"]).write_bytes(b"changed")
    with pytest.raises(training.SourceUnavailable):
        call("submit", exam, answers=[fill("固定成本")]*3)


def test_c1_exposure_and_c2_priority(flow):
    call, _ = setup_book(flow, "链式法则是求复合函数导数时使用的微分法则。")
    exam = call("start")
    with flow.store.read() as db:
        assert training._exposures(db, (flow.store.owner, flow.cid))["calculus"] == NOW
    call("submit", exam, answers=[fill("乘积法则")])
    with flow.store.read() as db:
        execution = SimpleNamespace(db=db, scope=(flow.store.owner, flow.cid), now=NOW+1)
        info = training._corrections(execution, [], training._citation_check(db, execution.scope))
        assert info["chain"] == (1, "material")
        assert not db.execute("SELECT * FROM drills").fetchall()


def test_concurrent_submission_and_cancel(flow):
    call, _ = setup_book(flow, "贴现率是未来收益折算成现值时使用的利率。")
    exam = call("start")
    fresh = call("cancel", exam)
    exam = call("start", fresh)
    def submit(_):
        try:
            call("submit", exam, answers=[fill("贴现率")])
            return 1
        except RevisionConflict:
            return 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(submit, range(2))) == 1
    assert len(call()["history"]) == 1


def test_sparse_source_and_independent_lock(flow, monkeypatch):
    call, _ = setup_book(flow, "# 目录\n你明白这个问题了吗？")
    with pytest.raises(ValueError):
        call("start")
    monkeypatch.setattr(mt.team, "has_active_attempt", lambda *_: True)
    with pytest.raises(RevisionConflict):
        call()
