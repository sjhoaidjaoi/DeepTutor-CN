"""Offline handoff and recovery using synthetic courses and exam results."""
from time import time_ns
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import bank, course_files, team, training
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict
from deeptutor.services.cn_study.student import StudentStore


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
