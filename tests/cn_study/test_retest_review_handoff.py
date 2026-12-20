"""Offline handoff and recovery using synthetic courses and exam results."""
from time import time_ns
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import bank, course_files, evidence, live_study, team, training
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict
from deeptutor.services.cn_study.student import StudentStore


@pytest.mark.parametrize("opening,lesson_goal,reason", [
    ("before", "stack", "too_soon"),
    ("during", "stack", "assisted"),
    ("during", "binary", "independent"),
    ("after", "stack", "independent"),
    ("isolated", "stack", "independent"),
])
def test_cross_course_lesson_respects_independent_attempt_window(flow, monkeypatch, opening, lesson_goal, reason):
    teaching_store = (DoubtStore(flow.store.path.parent, "student", "v1", "other-workspace")
                      if opening == "isolated" else flow.store)
    other = teaching_store.course_change("", 0, "create", {"course": "程序设计", "term": "冬季"})
    if lesson_goal == "stack":
        note = "栈满时入栈操作无法再添加元素，保持原栈顶不变。"
        question = "栈满时可以继续入栈吗？"
    else:
        note = "二分查找要求数组有序，使用左闭右开区间，每次缩小区间。"
        question = "为什么二分查找要求数组有序？"
    course_files.upload(teaching_store, other, 1, "编程.md", note.encode())
    monkeypatch.setattr(training, "REVIEWED_ITEMS", {("full", bank.version("full"))})

    def teach(now):
        monkeypatch.setattr(live_study, "time_ns", lambda: now * 1_000_000)
        view = live_study.command(teaching_store, other, dict(
            action="ask", request_id=uuid4().hex, question=question, minutes=12,
        ))
        for _ in range(6):
            if view["state"] != "running":
                break
            view = live_study.command(teaching_store, other, dict(
                action="advance", id=view["id"], revision=view["revision"], request_id=uuid4().hex,
            ))
        assert view["state"] == "ready" and view["goal"] == lesson_goal

    def call(action, now, **options):
        cmd = dict(action=action, request_id=uuid4().hex, goal="stack", minutes=15, focus=[], exclude=[])
        return training.run(flow.store, flow.cid, cmd | options, now=now)

    intro = call("start", 0, condition="pop")["active"]
    call("submit", 1, attempt_id=intro["id"], answer=bank.solve(intro["item"])[0])
    now = training.DAY + 1000
    if opening in {"before", "isolated"}:
        teach(now - 1)
    item = call("start", now, condition="full")["active"]
    if opening == "during":
        teach(now + 1)
    call("submit", now + 2, attempt_id=item["id"], answer=bank.solve(item["item"])[0])
    if opening == "after":
        teach(now + 3)
    restored = call("resume", now + 4)
    assert restored["last"]["reason"] == reason
    assert restored["evidence_counts"]["passed"] == (reason == "independent")


def test_solution_shown_in_another_course_cannot_count_as_independent_recall(flow, monkeypatch):
    other = flow.store.course_change("", 0, "create", {"course": "程序设计", "term": "冬季"})
    monkeypatch.setattr(training, "REVIEWED_ITEMS", {("full", bank.version("full"))})

    def call(course, action, now, **options):
        cmd = dict(action=action, request_id=uuid4().hex, goal="stack", minutes=15, focus=[], exclude=[])
        return training.run(flow.store, course, cmd | options, now=now)

    for course in (flow.cid, other):
        intro = call(course, "start", 0, condition="pop")["active"]
        call(course, "submit", 1, attempt_id=intro["id"], answer=bank.solve(intro["item"])[0])

    now = training.DAY + 1000
    transfer = call(flow.cid, "start", now, condition="full")["active"]
    assert transfer["eligible"]
    explanation = call(other, "explain", now + 1, attempt_id=intro["id"])["explanation"]
    assert explanation["solution"] == "8,EMPTY"
    result = call(flow.cid, "submit", now + 2, attempt_id=transfer["id"], answer=bank.solve(transfer["item"])[0])
    assert result["last"]["reason"] == "assisted"
    assert result["evidence_counts"]["passed"] == 0


@pytest.mark.parametrize("isolated,legacy", [(False, False), (True, False), (False, True)])
def test_retest_variant_already_seen_in_another_course(flow, monkeypatch, isolated, legacy):
    second_store = (DoubtStore(flow.store.path.parent, "student", "v1", "other-workspace")
                    if isolated else flow.store)
    second = second_store.course_change("", 0, "create", {"course": "程序设计", "term": "冬季"})
    monkeypatch.setattr(training, "REVIEWED_ITEMS", {("full", bank.version("full"))})

    def call(store, course, action, now, **options):
        cmd = dict(action=action, request_id=uuid4().hex, goal="stack", minutes=15, focus=[], exclude=[])
        return training.run(store, course, cmd | options, now=now)

    def answer(store, course, condition, now):
        item = call(store, course, "start", now, condition=condition)["active"]
        return call(store, course, "submit", now + 1, attempt_id=item["id"], answer=bank.solve(item["item"])[0])

    answer(flow.store, flow.cid, "pop", 0)
    first = answer(flow.store, flow.cid, "full", training.DAY + 1)
    assert first["evidence_counts"]["passed"] == 1
    answer(second_store, second, "pop", 2 * training.DAY)
    if legacy:
        with monkeypatch.context() as earlier_rules:
            earlier_rules.setattr(evidence.Journal, "seen_elsewhere", lambda *args, **kwargs: False)
            previous = answer(second_store, second, "full", 3 * training.DAY + 1)
        assert previous["evidence_counts"]["passed"] == 1
        later = call(second_store, second, "resume", 3 * training.DAY + 3)
        assert later["last"]["timeline"] == previous["last"]["timeline"]
    else:
        later = answer(second_store, second, "full", 3 * training.DAY + 1)
    assert later["last"]["reason"] == ("independent" if isolated else "seen")
    assert later["evidence_counts"]["passed"] == int(isolated)
    assert call(flow.store, flow.cid, "resume", 3 * training.DAY + 3)["evidence_counts"]["passed"] == 1


@pytest.mark.parametrize("same_course,timed", [(True, True), (False, True), (False, False)])
def test_expired_attempt_does_not_block_a_new_lesson(flow, monkeypatch, same_course, timed):
    target = flow.cid if same_course else flow.store.course_change(
        "", 0, "create", {"course": "程序设计", "term": "冬季"},
    )
    note = "栈满时入栈操作无法再添加元素，保持原栈顶不变。"
    course_files.upload(flow.store, target, 1, "课堂.md", note.encode())
    now = 1000
    monkeypatch.setattr(team, "time_ns", lambda: now * 1_000_000)
    monkeypatch.setattr(live_study, "time_ns", lambda: now * 1_000_000)

    def train(action, **kwargs):
        cmd = dict(action=action, request_id=uuid4().hex, goal="stack", minutes=3,
                   focus=[], exclude=[], locked=["pop"])
        return training.run(flow.store, flow.cid, cmd | kwargs, now=now)

    if timed:
        preview = train("plan")
        saved = train("save", preview_id=preview["preview_id"])
        train("begin", condition="pop", plan_revision=saved["execution"]["revision"])
    else:
        train("start", condition="pop")

    question = "栈满时可以继续入栈吗？"
    now += (180_000 if timed else evidence.WINDOW) - 1
    with pytest.raises(RevisionConflict):
        team.run(flow.store, target, question, [], 12, "")
    now += 1
    assert team.run(flow.store, target, question, [], 12, "")["sources"]
    restored = train("resume")
    assert restored["active"] is None and restored["history"][0]["status"] == "expired"


def test_team_handoff_keeps_review_and_exam_records_in_their_own_scope(flow, tmp_path):
    flow.upload("链式法则要求复合函数求导时将外层导数乘以内层导数。")
    other = flow.store.course_change("", 0, "create", {"course": "程序设计", "term": "冬季"})
    course_files.upload(flow.store, other, 1, "编程.md", "二分查找要求数组有序，每次缩小区间。".encode())
    result = team.run(flow.store, flow.cid, "复习链式法则和二分查找", [other], 20, "")
    goals = {row["course_id"]: row["goal"] for row in result["memory"]}
    allocation = {row["course_id"]: row["minutes"] for row in result["plan"]}
    assert goals == {flow.cid: "calculus", other: "binary"}
    assert set(allocation) == set(goals) and sum(allocation.values()) == 20
    origin = time_ns() // 1_000_000

    def call(course, action, elapsed=0, **options):
        store = DoubtStore(tmp_path, "student", "v1", "workspace")
        prefs = dict(goal=goals[course], minutes=allocation[course], focus=[], exclude=[])
        command = dict(action=action, request_id=uuid4().hex) | prefs | options
        return training.run(store, course, command, now=origin + elapsed)

    course = flow.cid
    preview = call(course, "plan")
    assert preview["plan"] and all(preview["goals"][k] == goals[course] for k in preview["plan"])
    saved = call(course, "save", preview_id=preview["preview_id"])
    task = saved["execution"]["startable"][0]
    started = call(course, "begin", 1000, condition=task, plan_revision=saved["execution"]["revision"])
    active = started["active"]
    paused = call(course, "pause", 2000, plan_revision=started["execution"]["revision"])
    restored = call(course, "resume", 3000)
    assert restored["execution"]["state"] == "paused"
    assert restored["execution"]["spent_ms"] == paused["execution"]["spent_ms"] == 1000
    assert restored["active"]["id"] == active["id"] and "item" not in restored["active"]
    independent = call(other, "resume", 3000)
    assert independent["active"] is None and independent["execution"] is None
    assert independent["history"] == [] and sum(independent["evidence_counts"].values()) == 0
    with pytest.raises(LookupError):
        call(other, "submit", 3000, attempt_id=active["id"], answer="0")

    live = call(course, "continue", 4000, plan_revision=restored["execution"]["revision"])
    options = dict(request_id="synthetic-submit", attempt_id=active["id"], answer=bank.solve(active["item"])[0],
                   plan_revision=live["execution"]["revision"])
    submitted = call(course, "submit", 5000, **options)
    repeated = call(course, "submit", 6000, **options)
    assert repeated["history"] == submitted["history"]
    assert repeated["execution"]["completed"] == [task]
    assert repeated["execution"]["spent_ms"] == 2000
    with pytest.raises(RevisionConflict):
        call(course, "submit", 6000, **(options | {"answer": "different"}))

    exams = StudentStore(tmp_path, "student", 1, "workspace")
    exams.save("exams", 0, {"synthetic": {"qid": "Q1", "state": "pending_review"}})
    refreshed = call(course, "resume", 7000)
    assert refreshed["evidence_counts"] == repeated["evidence_counts"]
    assert refreshed["evidence_counts"]["passed"] == 0
    assert refreshed["objectives"][goals[course]]["support_ids"] == []
