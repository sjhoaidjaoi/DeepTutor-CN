"""Independent small-set oracle and course-local execution tests."""
import json
from itertools import combinations
from random import Random
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import training
from deeptutor.services.cn_study.planner import Candidate, solve
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict


def oracle(pool, budget, locked):
    best = None
    for length in range(len(pool) + 1):
        for group in combinations(sorted(pool), length):
            if not locked.issubset(group):
                continue
            minutes = sum(pool[k].minutes for k in group)
            if minutes > budget or any(p not in group for k in group for p in pool[k].requires):
                continue
            if len({(pool[k].goal, pool[k].condition) for k in group}) < length:
                continue
            score = sum(3 * pool[k].focus + 2 * pool[k].gap + pool[k].due for k in group)
            rank = -score, -len({pool[k].goal for k in group}), minutes, group
            if best is None or rank < best:
                best = rank
    if best is None:
        return None
    ordered = []
    while len(ordered) < len(best[-1]):
        layer = [k for k in best[-1] if k not in ordered and set(pool[k].requires) <= set(ordered)]
        assert layer
        ordered.extend(sorted(layer, key=lambda k: (k not in locked, -pool[k].gain, k)))
    return ordered, -best[0], best[2]


@pytest.mark.parametrize("budget", [3, 12, 15, 10, 1, 17, 34])
def test_oracle(budget):
    sample = {"A": Candidate("X", "bounds", 4, 3, focus=True, due=True),
              "B": Candidate("X", "dup", 6, 2, ("A",), focus=True),
              "C": Candidate("Y", "stack", 5, 1, due=True),
              "D": Candidate("Z", "stop", 8, 3, due=True)}
    rand = Random(20261218)
    for i in range(20):
        if i:
            sample = {str(k): Candidate(str(k % 2), str(k % 6), rand.randint(1, 7), rand.randint(1, 3),
                                        (str(k-1),) if k and rand.random() < .4 else (),
                                        rand.choice([True, False]), rand.choice([True, False]))
                      for k in range(8)}
        locked = {rand.choice(list(sample))} if i % 2 else set()
        expected = oracle(sample, budget, locked)
        actual = solve(sample, budget, locked)
        assert actual["is_exact"]
        if expected is None:
            assert not actual["feasible"]
        else:
            assert (actual["plan"], actual["score"], actual["estimated_min"]) == expected
            if not i and budget in (3, 12, 15):
                assert expected == {3: ([], 0, 0), 12: (["A", "D"], 17, 12),
                                    15: (["A", "C", "B"], 20, 15)}[budget]


def test_bad_dependencies_and_reduction():
    pool = {k: Candidate("g", k, 2, 1, tuple(req)) for k, req in
            {"a": "b", "b": "a", "c": "x", "d": "", "e": "d"}.items()}
    result = solve(pool, 10)
    assert result["plan"] == ["d", "e"]
    assert result["omissions"] == {"a": "cycle", "b": "cycle", "c": "dependency"}
    assert not solve(pool, 10, {"b"})["feasible"]
    assert solve(pool, 3, {"e"})["minimum"] == 4
    pool["f"] = Candidate("g", "d", 1, 3)
    assert not solve(pool, 8, {"e", "f"})["feasible"]
    large = {str(i): Candidate(str(i % 2), str(i), 1, 1, (str(i - 1),) if i == 99 else ())
             for i in range(100)}
    reduced = solve(large, 10, {"99"})
    assert not reduced["is_exact"] and reduced["retained"] == 15
    assert reduced["plan"].index("98") < reduced["plan"].index("99")
    assert len(reduced["omissions"]) == 90
    assert solve(large, 50, set(list(large)[:16]))["conflict"] == "NEED_NARROW_SCOPE"


@pytest.fixture
def course(tmp_path):
    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})

    def call(action, now=0, **options):
        cmd = dict(minutes=15, focus=[], exclude=[], request_id=uuid4().hex, action=action)
        return training.run(DoubtStore(tmp_path, "u", "g", ""), cid, cmd | options, now=now)

    return call


def save(call, now=0, **prefs):
    preview = call("plan", now, **prefs)
    return call("save", now, preview_id=preview["preview_id"], **prefs)["execution"]


def test_execution_and_replan(course):
    prefs = dict(goal="stack", locked=["mixed"])
    assert course("plan", **prefs)["execution"] is None
    saved = save(course, **prefs)
    begin = dict(plan_revision=saved["revision"], condition="pop", request_id="r1")
    started = course("begin", 1000, **begin)
    aid = started["active"]["id"]
    assert course("begin", 1200, **begin)["active"]["id"] == aid
    with pytest.raises(RevisionConflict):
        course("begin", 1200, **(begin | dict(condition="full")))
    pause = dict(plan_revision=started["execution"]["revision"], request_id="r2")
    paused = course("pause", 41000, **pause)["execution"]
    assert paused["spent_ms"] == 40000 and paused["state"] == "paused"
    # The C1 wall clock keeps running even when the C2 budget is paused.
    replay = course("pause", 61000, **pause)
    assert replay["execution"] == paused | {"window_ms": paused["window_ms"] - 20000}
    assert "item" not in replay["active"]
    with pytest.raises(RevisionConflict):
        course("submit", 62000, attempt_id=aid, answer="8,EMPTY", plan_revision=paused["revision"])
    with pytest.raises(RevisionConflict):
        course("submit", 62000, attempt_id=aid, answer="8,EMPTY")
    with pytest.raises(RevisionConflict):
        course("continue", 62000, plan_revision=pause["plan_revision"])
    live = course("continue", 100000, plan_revision=paused["revision"])["execution"]
    submit = dict(plan_revision=live["revision"], request_id="r3", attempt_id=aid, answer="8,EMPTY")
    result = course("submit", 130000, **submit)
    assert result["execution"]["spent_ms"] == 70000
    assert result["execution"]["completed"] == ["pop"]
    assert result["status"]["pop"] == "needs_retest" and "mixed" not in result["blocked"]
    assert course("submit", 135000, **submit)["execution"] == result["execution"]
    opts = dict(minutes=12, **prefs)
    preview = course("plan", 140000, **opts)
    assert preview["budget"] == 10 and "pop" not in preview["plan"]
    assert course("resume", 150000)["prefs"]["minutes"] == 15
    applied = course("save", 150000, preview_id=preview["preview_id"], **opts)["execution"]
    assert applied["spent_ms"] == 70000 and applied["completed"] == ["pop"]
    with pytest.raises(RevisionConflict):
        course("omit", 160000, condition="full", plan_revision=preview["execution"]["revision"])
    omitted = course("omit", 160000, condition="full", plan_revision=applied["revision"])
    assert omitted["execution"]["skipped"] == ["full"] and omitted["plan"] == ["mixed"]
    withdrawn = course("withdraw", 165000, attempt_id=aid, base_revision=result["last"]["revision"])
    assert not withdrawn["feasible"] and "mixed" in withdrawn["execution"]["blocked"]
    with pytest.raises(RevisionConflict):
        course("begin", 166000, plan_revision=withdrawn["execution"]["revision"], condition="mixed")


def test_budget_comparison_preserves_completed_and_explains_deferral(course):
    prefs = dict(goal="stack", minutes=20, locked=["mixed"])
    execution = save(course, **prefs)
    started = course("begin", 0, condition="pop", plan_revision=execution["revision"])
    course("submit", 60_000, answer="8,EMPTY", attempt_id=started["active"]["id"],
           plan_revision=started["execution"]["revision"])
    shorter = prefs | {"minutes": 10}
    proposed = course("plan", 60_000, **shorter)
    comparison = proposed["comparison"]
    assert (comparison["before_total"], comparison["after_total"], comparison["budget"]) == (20, 10, 9)
    assert comparison["trigger"] == "budget" and comparison["remaining"] == 6
    assert proposed["saved"] == ["full", "mixed"] and proposed["plan"] == ["mixed"]
    tasks = {row["condition"]: row for row in comparison["tasks"]}
    assert (tasks["mixed"]["before"], tasks["mixed"]["after"]) == (2, 1)
    assert tasks["full"]["after"] is None and tasks["full"]["reason"] == "deferred"
    assert "pop" not in tasks and proposed["execution"]["completed"] == ["pop"]
    applied = course("save", 60_000, preview_id=proposed["preview_id"], **shorter)
    assert applied["comparison"] == dict(comparison, applied=True)
    assert course("resume", 60_000)["comparison"] == applied["comparison"]


def test_earlier_deadline_reduces_available_budget_without_changing_total(course):
    prefs = dict(goal="stack", minutes=20, locked=["pop"])
    save(course, **prefs)
    shorter = prefs | {"deadline_ms": 600_000}
    preview = course("plan", **shorter)
    comparison = preview["comparison"]
    assert comparison["trigger"] == "budget"
    assert (comparison["before_total"], comparison["after_total"]) == (20, 20)
    assert (comparison["before_budget"], comparison["budget"]) == (20, 10)
    assert comparison["remaining"] <= 10
    applied = course("save", preview_id=preview["preview_id"], **shorter)
    assert applied["comparison"] == dict(comparison, applied=True)


@pytest.mark.parametrize("action", ["submit", "skip", "omit"])
def test_comparison_after_incorrect_answer_or_skip_respects_prerequisites(course, action):
    execution = save(course, goal="stack", minutes=20)
    command = dict(condition="pop", plan_revision=execution["revision"], request_id="adjustment")
    if action != "omit":
        started = course("begin", 0, **(command | {"request_id": "begin"}))
        command.update(attempt_id=started["active"]["id"], answer="19,EMPTY",
                       plan_revision=started["execution"]["revision"])
    result = course(action, 60_000, **command)
    comparison = result["comparison"]
    assert comparison["trigger"] == ("incorrect" if action == "submit" else "skipped")
    assert comparison["condition"] == "pop" and comparison["remaining"] <= comparison["budget"]
    tasks = {row["condition"]: row for row in comparison["tasks"]}
    assert tasks["pop"]["reason"] == ("completed" if action == "submit" else "skipped")
    assert tasks["mixed"]["after"] is None and tasks["mixed"]["reason"] == "dependency"
    assert "mixed" not in result["execution"]["startable"]
    assert course(action, 60_001, **command)["comparison"] == comparison


@pytest.mark.parametrize("answer,grade", [("8", "partial"), ("unknown", "unknown")])
def test_pending_answer_explains_why_dependent_tasks_remain_blocked(course, answer, grade):
    execution = save(course, goal="stack", minutes=20)
    started = course("begin", 0, condition="pop", plan_revision=execution["revision"])
    result = course("submit", 1000, attempt_id=started["active"]["id"], answer=answer,
                    plan_revision=started["execution"]["revision"])
    assert result["last"]["grade"] == grade and result["last"]["pending_review"]
    comparison = result["comparison"]
    assert comparison["trigger"] == "pending_review" and comparison["condition"] == "pop"
    assert next(row for row in comparison["tasks"] if row["condition"] == "mixed")["reason"] == "dependency"
    assert "mixed" not in result["execution"]["startable"]
    assert course("resume", 1000)["comparison"] == comparison


@pytest.mark.parametrize("action", ["report", "withdraw"])
def test_prerequisite_evidence_change_invalidates_the_stored_comparison(course, action):
    execution = save(course, goal="stack", minutes=20)
    started = course("begin", 0, condition="pop", plan_revision=execution["revision"])
    submitted = course("submit", 1000, answer="8,EMPTY", attempt_id=started["active"]["id"],
                       plan_revision=started["execution"]["revision"])
    skipped = course("omit", 2000, condition="full", plan_revision=submitted["execution"]["revision"])
    assert skipped["comparison"] and skipped["plan"] == ["mixed"]
    old = submitted["last"]
    revised = course(action, 3000, attempt_id=old["id"], base_revision=old["revision"])
    assert revised["plan"] == [] and revised["execution"]["blocked"] == ["mixed"]
    assert revised["comparison"] is None
    assert course("resume", 4000)["comparison"] is None


@pytest.mark.parametrize("deadline,limit", [(None, 181000), (180100, 180100)])
def test_expiry_caps_clock_and_never_awards_credit(course, deadline, limit):
    plan = save(course, minutes=3, focus=["pop"], deadline_ms=deadline)
    course("begin", 1000 if not deadline else 0, plan_revision=plan["revision"], condition="pop")
    result = course("resume", limit + 50000)
    assert not result["active"] and result["execution"]["remaining_ms"] == 0
    assert result["history"][0]["status"] == "expired"
    assert result["execution"]["spent_ms"] == 180000
    assert not result["execution"]["completed"] and result["budget"] == 0


def test_early_skip_does_not_forge_attempt(course):
    saved = save(course, minutes=9, locked=["mixed"])
    skipped = course("omit", condition="pop", plan_revision=saved["revision"])
    assert not skipped["history"] and not skipped["plan"]
    assert skipped["execution"]["blocked"] == ["mixed"]
    assert not skipped["feasible"]
    assert next(row for row in skipped["comparison"]["tasks"] if row["condition"] == "mixed")["reason"] == "dependency"
    with pytest.raises(RevisionConflict):
        course("begin", condition="mixed", plan_revision=skipped["execution"]["revision"])
    restarted = save(course, new_round=True)
    assert not restarted["skipped"]


def test_stale_preview_and_live_dependency_loss(course):
    intro = course("start", condition="pop")["active"]
    old = course("submit", attempt_id=intro["id"], answer="8,EMPTY")["last"]
    preview = course("plan", locked=["mixed"])
    save_cmd = dict(preview_id=preview["preview_id"], locked=["mixed"], request_id="s")
    saved = course("save", **save_cmd)["execution"]
    active = course("begin", condition="mixed", plan_revision=saved["revision"])
    assert course("save", **save_cmd)["active"]["id"] == active["active"]["id"]
    with pytest.raises(RevisionConflict):
        course("save", **(save_cmd | dict(request_id="another")))
    paused = course("pause", 500, plan_revision=active["execution"]["revision"])
    revoked = course("withdraw", 600, attempt_id=intro["id"], base_revision=old["revision"])
    assert "mixed" in revoked["execution"]["blocked"]
    with pytest.raises(RevisionConflict):
        course("continue", 700, plan_revision=revoked["execution"]["revision"])
    assert paused["execution"]["revision"] != revoked["execution"]["revision"]
    skipped = course("skip", 800, attempt_id=active["active"]["id"],
                     plan_revision=revoked["execution"]["revision"])
    assert skipped["execution"]["spent_ms"] == 500 and skipped["execution"]["skipped"] == ["mixed"]


def test_pending_no_longer_startable(course):
    save(course, minutes=3, locked=["pop"])
    attempt = course("start", condition="pop")["active"]
    result = course("submit", attempt_id=attempt["id"], answer="??")
    assert result["status"]["pop"] == "pending_review"
    assert result["execution"]["startable"] == []


def test_custom_estimate_and_correction(course):
    now = 0
    for duration in (61000, 55000, 121000):
        saved = save(course, now, minutes=6, locked=["pop"], new_round=True)
        active = course("begin", now, condition="pop", plan_revision=saved["revision"])
        now += duration
        result = course("submit", now, attempt_id=active["active"]["id"],
                        answer="8,EMPTY" if active["active"]["role"] == "lesson" else "0,EMPTY,EMPTY",
                        plan_revision=active["execution"]["revision"])
    assert result["minutes"]["pop"] == 2 and result["personal"] == ["pop"]
    revoked = course("report", now, attempt_id=result["last"]["id"])
    assert revoked["minutes"]["pop"] == 3 and not revoked["personal"]


def test_deadline_during_pause_and_exam_end(course):
    saved = save(course, deadline_ms=210000)
    assert saved["window_ms"] is None and saved["deadline_remaining_ms"] == 210000
    key = saved["startable"][0]
    active = course("begin", 100, condition=key, plan_revision=saved["revision"])
    paused = course("pause", 5100, plan_revision=active["execution"]["revision"])
    assert paused["execution"]["deadline_remaining_ms"] == 204900
    expired = course("resume", 210000)
    assert expired["execution"]["spent_ms"] == 5000 and expired["conflict"] == "EXAM_ENDED"
    assert expired["execution"]["deadline_remaining_ms"] == 0
    assert not expired["active"] and expired["budget"] == 0


def test_resume_marker_and_owner_boundary(tmp_path):
    store = DoubtStore(tmp_path, "u", "g", "")
    cid = store.course_change("", 0, "create", {"course": "a", "term": ""})
    def call(action, now=1000, **options):
        cmd = dict(minutes=3, focus=["pop"], exclude=[], request_id=uuid4().hex, action=action)
        return training.run(store, cid, cmd | options, now=now)
    rev = save(call)["revision"]
    assert not store.catalog()[0].get("timed_attempt")
    opened = call("begin", condition="pop", plan_revision=rev)
    assert store.catalog()[0]["timed_attempt"] is True
    for other in [("u", "g", "other"), ("u", "new", ""), ("other", "g", "")]:
        stranger = DoubtStore(tmp_path, *other)
        assert not stranger.catalog()
        with pytest.raises(LookupError):
            training.run(stranger, cid, dict(action="resume"))
    call("skip", attempt_id=opened["active"]["id"], plan_revision=opened["execution"]["revision"])
    assert not store.catalog()[0].get("timed_attempt")


def test_synthetic_legacy_upgrade_and_timed_transfer(tmp_path):
    # Construct an independent synthetic v0 fixture. Never open the real-clock sample here.
    store = DoubtStore(tmp_path, "fixture", None, "")
    cid = store.course_change("", 0, "create", {"course": "synthetic", "term": ""})
    intro = dict(id="p", start_id="legacy", condition="pop", item={"ops": "pop()"},
                 key="EMPTY", opened=0, eligible=False, status="closed", helped=True,
                 correct=True, closed=500, request="legacy", submitted="EMPTY")
    prefs = dict(minutes=3, exclude=[], focus=["pop"], locked=[], deadline_ms=None)
    previous = dict(tasks=["pop"], prefs=prefs, revision="old", preview_id="old")
    with store.write() as db:
        db.execute("INSERT INTO drills VALUES(?,?,?,?)", (store.owner, cid, "p", json.dumps(intro)))
        db.execute("INSERT INTO review_plans VALUES(?,?,?)", (store.owner, cid, json.dumps(previous)))

    def call(action, **kwargs):
        cmd = dict(action=action, goal="stack", minutes=4, focus=[], locked=["full"],
                   exclude=["pop", "mixed"], request_id=uuid4().hex)
        return training.run(store, cid, cmd | kwargs, now=training.DAY + 500)

    assert call("resume")["saved"] == ["pop"]
    preview = call("plan", new_round=True)
    saved = call("save", new_round=True, preview_id=preview["preview_id"])
    started = call("begin", condition="full", plan_revision=saved["execution"]["revision"])
    assert started["active"]["slot"] == "full.transfer" and started["active"]["pending_review"]
    end = call("submit", attempt_id=started["active"]["id"], answer="12",
               plan_revision=started["execution"]["revision"])
    assert end["last"]["correct"] and not end["last"]["eligible"]
    assert end["status"]["full"] == "pending_review"
    assert end["execution"]["completed"] == ["full"] and not end["saved"]


def test_timeout_rejects_stale_submit_and_pause_does_not_extend_c1(course):
    saved = save(course, minutes=60)
    q = course("begin", condition="pop", plan_revision=saved["revision"])
    paused = course("pause", 7000, plan_revision=q["execution"]["revision"])
    with pytest.raises(RevisionConflict):
        course("submit", training.WINDOW, attempt_id=q["active"]["id"], answer="8,EMPTY",
               plan_revision=paused["execution"]["revision"])
    restored = course("resume", training.WINDOW + 1)
    assert restored["execution"]["spent_ms"] == 7000 and "pop" in restored["execution"]["skipped"]
    assert restored["history"][0]["status"] == "expired" and not restored["last"]


def test_empty_excluded_and_too_long(course):
    result = course("plan", exclude=list(training.TASKS))
    assert not result["plan"] and set(result["omissions"].values()) == {"excluded"}
    result = course("plan", minutes=2)
    assert not result["plan"] and set(result["omissions"].values()) == {"tooLong"}

