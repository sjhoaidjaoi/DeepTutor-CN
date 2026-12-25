"""Deterministic pilot drills. No inferred grades for notes, views or self-ratings."""

import json
from contextlib import nullcontext
from functools import cache
from time import time_ns
from uuid import uuid4

from . import bank, evidence, disciplines
from .evidence import DAY, WINDOW
from .execution import CONTROLS, MINUTE, Execution, allowance, digest
from .planner import Candidate, solve
from .store import DoubtStore, RevisionConflict

# Only independently reviewed versions may contribute to a transfer result.
REVIEWED_ITEMS: frozenset[tuple[str, int]] = frozenset()
# goal, condition, minutes, prerequisites
TASKS = {
    "duplicates": ("binary", 5, ()),
    "beyond": ("binary", 4, ()),
    "empty": ("binary", 3, ()),
    "pop": ("stack", 3, ()),
    "mixed": ("stack", 6, ("pop",)),
    "full": ("stack", 4, ()),
}


ALL_TASKS = TASKS | disciplines.TASKS

GAPS = {"unseen": 1, "needs_retest": 2, "needs_review": 3, "verified_once": 0, "pending_review": 0}
ADJUSTMENT_BY_GRADE = {"incorrect": "incorrect", "partial": "pending_review", "unknown": "pending_review"}


def _select(status, budget, focus, excluded, locked, ready, costs, *, catalog=TASKS, due=frozenset(), remediate=None):
    dependencies = {p for k, (_, _, deps) in catalog.items() if k not in excluded for p in deps}
    pool = {}
    omissions = dict(excluded)
    for order, (k, (topic, _, deps)) in enumerate(catalog.items()):
        if k in omissions:
            continue
        if status[k] == "pending_review" or (
            not GAPS[status[k]] and k not in focus | locked | dependencies
        ):
            omissions[k] = status[k]
            continue
        pool[k] = Candidate(topic, k, costs[k], max(2 if k in due else 0, GAPS[status[k]]) + ((remediate or {}).get(k,0)),
                            tuple(p for p in deps if p not in ready), k in focus, due=k in due, order=order)
    result = solve(pool, budget, locked)
    result["omissions"].update(omissions)
    result["gains"] = {k: pool[k].gain for k in result["plan"]}
    return result


def plan(status: dict, budget: int, focus: set[str], exclude: set[str], *,
         locked=frozenset(), satisfied=frozenset()) -> list[str]:
    result = _select(status, budget, focus, dict.fromkeys(exclude, "excluded"), locked,
                     satisfied, {k: row[1] for k, row in TASKS.items()})
    if not result["feasible"]:
        raise ValueError("Locked tasks exceed available time or scope")
    return result["plan"]


def _public(row: dict) -> dict:
    keys = ("id", "condition", "goal", "citation_id", "source_invalid", "status", "role",
            "slot", "item_version", "rule_version", "fingerprint", "opened", "closed",
            "reason", "eligible", "pending_review", "reviewed", "helped", "revision",
            "withdrawn", "appealed", "appeal_reason", "timeline", "correct", "grade", "item")
    result = {k: row[k] for k in keys if k in row}
    if row["source_invalid"]:
        result["citation_id"] = ""
    if row["status"] == "closed":
        result["answer"] = row.get("submitted", "")
    return result


def _ready(records):
    latest = {r["condition"]: r for r in records if r["status"] == "closed" and not r["excluded"]}
    return {k for k, r in latest.items() if evidence.usable_correct_answer(r)
            and not (k == "pop" and r.get("item_version") != bank.POP_VERSION)}


class SourceUnavailable(Exception):
    """A course reference is no longer valid for this learner."""


def _exposures(db, scope):
    # Old lessons store only the primary goal. New lessons also record the topics
    # from every visible passage. A goal's exposure follows the learner across
    # courses in this workspace without exposing the source course or material.
    times = dict(db.execute(
        "SELECT goal, MAX(exposed_at) FROM (SELECT goal,exposed_at FROM study_tasks WHERE owner=? "
        "UNION ALL SELECT goal,exposed_at FROM course_lessons WHERE owner=? "
        "UNION ALL SELECT j.value,c.exposed_at FROM course_lessons c,json_each(c.payload,'$.objectives') j "
        "WHERE c.owner=?) GROUP BY goal", (scope[0],) * 3))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='c1_events'").fetchone():
        for goal, at in db.execute(
            "SELECT json_extract(d.payload,'$.goal'),MAX(e.at_ms) FROM c1_events e JOIN drills d "
            "ON d.owner=e.owner AND d.course_id=e.course_id AND d.id=e.attempt_id "
            "WHERE e.owner=? AND e.kind IN ('hint','explain') GROUP BY 1", (scope[0],),
        ):
            times[goal] = max(at, times.get(goal) or 0)
    # Cross-course explanations affect the same learner/objective, even when the
    # next transfer opens from another course. Never expose a source course ID.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='team_exposures'").fetchone():
        for goal, at in db.execute("SELECT goal, exposed_at FROM team_exposures WHERE owner=?", (scope[0],)):
            times[goal] = max(at, times.get(goal) or 0)
    return times


def independent_passes(records):
    """Only a later, reviewed and unassisted transfer can clear a gap."""
    latest = {}
    for row in records:
        if row["status"] != "closed" or row["excluded"]:
            continue
        key = row["condition"]
        # Closing a test after seeing feedback does not prove prior recall.
        # A simultaneous unresolved result takes precedence regardless of replay order.
        opened = row.get("opened", row["closed"])
        passed = bool(row["correct"] and row.get("eligible") and not row.get("helped")
                      and not row.get("pending_review") and not row.get("source_invalid")
                      and opened <= row["closed"])
        rank = (row["closed"], not passed, -opened)
        if key not in latest or rank > latest[key]:
            latest[key] = rank
    return {k: -rank[2] for k, rank in latest.items() if not rank[1]}


def _corrections(execution, records, available):
    # A contradiction weighs more than a partial answer for the first 48 hours.
    # Unrecognized wording gives no negative signal. A retry retains the prior
    # outcome until a new, conclusive answer is recorded.
    latest = {}
    streak = {}
    gaps = {}
    cutoff = execution.now - 7 * DAY
    for row in execution.db.execute(
        "SELECT exposed_at,json_extract(payload,'$.focus'),json_extract(payload,'$.correct'),"
        "json_extract(payload,'$.source.ref'),json_extract(payload,'$.feedback.level'),"
        "json_extract(payload,'$.outcomes[0]'),json_extract(payload,'$.helped'),"
        "json_extract(payload,'$.feedback.items'),json_extract(payload,'$.sources'),json_extract(payload,'$.parent_refs'),"
        "json_extract(payload,'$.exercise.subjective') "
        "FROM course_lessons WHERE owner=? AND course_id=? "
        "AND exposed_at BETWEEN ? AND ? AND json_extract(payload,'$.state') IN ('done','answer','cancelled') "
        "ORDER BY exposed_at,rowid",(*execution.scope,cutoff,execution.now)):
        at, skill, correct, ref, level, first, helped, items, sources, parents, subjective = row
        if not all(available(s["ref"]) for raw in (sources,parents) if raw for s in json.loads(raw)):
            continue
        if correct is None and first in ("conflict","partial"):
            level,correct=first,False
        if skill and correct is not None and available(ref):
            if subjective and correct and first in ("partial", "conflict"):
                # A correction is not independent recall. Preserve an earlier unmet priority.
                streak.setdefault(skill, 0)
                if skill not in latest or latest[skill][1]:
                    latest[skill] = (at, False, "corrected")
                else:
                    latest[skill] = (at, *latest[skill][1:])
                continue
            if helped and correct:
                if skill in latest and not latest[skill][1]:
                    continue
                level,correct="helped",False
            streak[skill]=0 if correct else streak.get(skill,0)+int(level!="helped")
            missing={point["label"] for point in json.loads(items or "[]") if not point["met"]} if level=="partial" else set()
            if missing.intersection(gaps.get(skill,set())):
                level="repeat"
            gaps[skill]=missing
            latest[skill] = (at, correct, level)
    # Material mistakes can raise a matching C2 priority, never certify a C1 pass.
    if execution.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_tests'").fetchone():
        for data, in execution.db.execute(
            "SELECT payload FROM material_tests WHERE owner=? AND course_id=? AND updated>=?",
            (*execution.scope, cutoff),
        ):
            for result in json.loads(data)["memory"].values():
                at = result["at"]
                if result["correct"] or not cutoff <= at <= execution.now or not available(result["ref"]):
                    continue
                for skill in result["skills"]:
                    if skill not in latest or latest[skill][0] < at:
                        streak[skill] = result["mistakes"]
                        latest[skill] = (at, False, "material")
    for key, closed in independent_passes(records).items():
        if key in latest and closed >= latest[key][0] and closed <= execution.now:
            latest.pop(key)
    return {key:(4 if level=="repeat" else 3 if streak[key]>=2 else 2 if level=="conflict" and execution.now-at<2*DAY else 1,level)
            for key,(at,correct,level) in latest.items() if not correct}


def _recommend(execution, records, command, available):
    status, objectives = evidence.summarize(records, ALL_TASKS)
    for topic, exposure in _exposures(execution.db,execution.scope).items():
        if topic in objectives and exposure is not None and objectives[topic]["next_ms"] is not None:
            objectives[topic]["next_ms"] = max(objectives[topic]["next_ms"], exposure + DAY)
    action = command["action"]
    row = execution.row
    new_round = action in {"plan", "save"} and command.get("new_round", False)
    prefs = {k: command[k] for k in ("minutes", "focus", "exclude")}
    prefs.update(locked=command.get("locked", []), deadline_ms=command.get("deadline_ms"))
    prefs.update(goal=command.get("goal", ""), citation_id=command.get("citation_id", ""))
    if execution.revision and action not in {"plan", "save", "start"}:
        prefs = row["prefs"]
    goal = prefs["goal"]
    # Keep the existing algorithms syllabus and its blind-review cohort separate.
    catalog = ALL_TASKS if goal in {"calculus", "linear", "physics"} else TASKS
    if prefs["citation_id"] and not goal:
        raise ValueError
    invalid = not available(prefs["citation_id"])
    if invalid and action in {"plan", "save", "start", "begin", "continue"}:
        raise SourceUnavailable
    focus, exclude, locked = (set(prefs[k]) for k in ("focus", "exclude", "locked"))
    if not (focus | exclude | locked).issubset(catalog) or (focus | locked) & exclude:
        raise ValueError
    costs, personal = execution.estimates(records, ALL_TASKS)
    ready = _ready(records)
    live = execution.public(ALL_TASKS, ready, costs, available, status)
    fresh = new_round or action == "start"
    spent = live["spent_ms"] if live and not fresh else 0
    budget = allowance(prefs, execution.now, spent) // MINUTE
    omitted = dict.fromkeys(exclude, "excluded")
    omitted.update({k: "outside" for k, (topic, _, _) in catalog.items() if goal and topic != goal})
    if not fresh:
        for kind in ("completed", "skipped"):
            omitted.update(dict.fromkeys(row[kind], kind))
            locked.difference_update(row[kind])
    due = [k for topic, info in objectives.items()
           if (not goal or topic == goal) and info["next_ms"] is not None and execution.now >= info["next_ms"]
           for k in info["unseen"] if k in catalog and k not in omitted and not set(catalog[k][2])-ready]
    signals=_corrections(execution,records,available)
    remediation = sorted(signals.keys() & (catalog.keys()-omitted.keys()))
    reasons = {k:("连续遗漏同一要点，优先补练" if signals[k][1]=="repeat" else
                  "近期连续失误，优先重练" if signals[k][0]==3 else
                  "已订正，安排无提示变式复练" if signals[k][1]=="corrected" else
                  "使用过提示，安排无提示练习" if signals[k][1]=="helped" else
                  "开放题出现矛盾，优先订正" if signals[k][0]==2 else
                  "补全开放题遗漏的步骤" if signals[k][1]=="partial" else
                  "近期自测有误，优先复习") for k in remediation}
    selection = _select(status, budget, focus, omitted, locked, ready, costs,
                        catalog=catalog, due=set(due), remediate={k:signals[k][0] for k in remediation})
    if prefs["deadline_ms"] is not None and prefs["deadline_ms"] <= execution.now:
        selection.update(conflict="EXAM_ENDED", feasible=False)
    if invalid:
        selection.update(plan=[], feasible=False, omissions={}, coverage=[], gains={}, estimated_min=0, score=0)
    tasks = selection["plan"]
    preview_id = digest([execution.scope, prefs, new_round, budget, selection, costs, records,
                         ALL_TASKS, bank.VERSION, bank.POP_VERSION, evidence.RULE, sorted(REVIEWED_ITEMS),
                         execution.revision, "web", "c2.4", reasons, objectives])
    saved = row["tasks"]
    return dict(**selection, due=due, remediation=remediation, reasons=reasons, status=status, objectives=objectives, minutes=costs,
                personal=personal, source_invalid=invalid, goals={k: v[0] for k, v in ALL_TASKS.items()},
                preview_id=preview_id, prefs=prefs, budget=budget, execution=live,
                blocked=[k for k in tasks if set(ALL_TASKS[k][2]) - ready], saved=saved,
                diff=dict(added=[k for k in tasks if k not in saved],
                          removed=[k for k in saved if k not in tasks],
                          reordered=[k for k in tasks if k in saved] != [k for k in saved if k in tasks]))


def _citation_check(db, scope):
    # Each pinned digest needs one visibility/hash check per read transaction,
    # even if a long textbook contributes hundreds of page citations.
    @cache
    def validate(kb,filename,digest):
        from .sources import validate_citation
        try:
            validate_citation(dict(kb=kb,filename=filename,digest=digest,page=1))
        except (ValueError, LookupError, OSError):
            return False
        return True

    @cache
    def available(citation_id):
        if not citation_id:
            return True
        row = db.execute("SELECT kb,filename,page,digest FROM citations "
                         "WHERE owner=? AND course_id=? AND id=?", (*scope, citation_id)).fetchone()
        if not row:
            return False
        return row["page"]>=1 and validate(row["kb"],row["filename"],row["digest"])

    return available


def progress(store: DoubtStore, course_id: str):
    """Course counters from one read-only snapshot. Never return item or document contents."""
    scope = (store.owner, course_id)
    with store.read() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "courses" not in tables:
            raise LookupError
        course = db.execute("SELECT course,term FROM courses WHERE owner=? AND id=? AND archived=0",
                            scope).fetchone()
        if course is None:
            raise LookupError
        count = db.execute("SELECT COUNT(*) FROM doubts WHERE owner=? AND course=? AND term=? AND resolved=0",
                           (store.owner, *course)).fetchone()[0]
        available = _citation_check(db, scope)
        refs = [available(r[0]) for r in db.execute(
            "SELECT id FROM citations WHERE owner=? AND course_id=?", scope
        )] if "citations" in tables else []
        records = list(evidence.Journal(db, scope).index.values()) if "drills" in tables else []
        evidence.project(records, ALL_TASKS, REVIEWED_ITEMS, available)
        status, _ = evidence.summarize(records, ALL_TASKS)
        queue = None
        if "review_plans" in tables:
            now = time_ns() // 1_000_000
            execution = Execution(db, scope, now)
            if execution.revision:
                live = execution.public(ALL_TASKS, _ready(records), {k: t[1] for k, t in ALL_TASKS.items()},
                                        available, status)
                expired = execution.current and execution.stop_at() <= now
                queue = dict(state="ended" if expired else live["state"],
                             remaining=len(execution.row["tasks"]) - int(bool(expired)),
                             completed=len(live["completed"]), skipped=len(live["skipped"]) + int(bool(expired)))
        states = list(status.values())
        return dict(open_questions=count, references=sum(refs), invalid=refs.count(False),
                    answered=sum(r["status"] == "closed" and not r["excluded"] for r in records),
                    verified=states.count("verified_once"), pending=states.count("pending_review"),
                    needs_retest=states.count("needs_retest"), needs_review=states.count("needs_review"),
                    queue=queue)


def run(store: DoubtStore, course_id: str, command: dict, *, now=None, transaction=None):
    """One atomic course-local transition. Caller supplies time only in tests."""
    scope = (store.owner, course_id)
    action = command["action"]
    with (store.write() if transaction is None else nullcontext(transaction)) as db:
        available = _citation_check(db, scope)
        now = time_ns() // 1_000_000 if now is None else now
        if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0", scope).fetchone():
            raise LookupError
        journal = evidence.Journal(db, scope)
        records = list(journal.index.values())
        evidence.project(records, ALL_TASKS, REVIEWED_ITEMS, available)
        active = next((r for r in reversed(records) if r["status"] == "open"), None)
        execution = Execution(db, scope, now)
        before = execution.row["tasks"].copy()
        adjustment = None
        if execution.current and now >= execution.stop_at():
            journal.append(active, "expired", active["id"], execution.stop_at(), {})
            execution.finish({"action": "expired", "request_id": "expire-" + active["id"]})
            active = None
        if active and now - active["opened"] >= WINDOW:
            journal.append(active, "expired", active["id"], now, {})
            active = None
        explanation = None
        if execution.replay(command):
            command = dict(command, action="resume")
            action = "resume"
        if execution.current and action in {"continue", "submit", "hint"}:
            if set(ALL_TASKS[active["condition"]][2]) - _ready(records):
                raise RevisionConflict("PREREQUISITE_REQUIRED")
        if action in CONTROLS:
            execution.check(command)
            if action == "continue" and not available(execution.row["prefs"]["citation_id"]):
                raise SourceUnavailable
            if action != "begin":
                execution.control(command, active)
                if action == "omit":
                    adjustment = ("skipped", command["condition"])
        if action in {"begin", "start"}:
            if action == "begin":
                if active:
                    raise RevisionConflict("ACTIVE_DRILL")
                preferences = execution.row["prefs"]
            else:
                preferences = command
            condition = command["condition"]
            if condition not in ALL_TASKS or (condition in disciplines.TASKS and not preferences.get("goal")):
                raise ValueError
            citation_id = preferences.get("citation_id", "")
            goal = ALL_TASKS[condition][0]
            if preferences.get("goal") and preferences["goal"] != goal:
                raise RevisionConflict("OUT_OF_SCOPE")
            if not available(citation_id):
                raise SourceUnavailable
            if set(ALL_TASKS[condition][2]) - _ready(records):
                raise RevisionConflict("PREREQUISITE_REQUIRED")
            if active:
                if active["condition"] != condition or active.get("citation_id", "") != citation_id:
                    raise RevisionConflict("ACTIVE_DRILL")
            else:
                if any(r.get("start_id") == command["request_id"] for r in records):
                    raise RevisionConflict("CLOSED")
                proposed = _recommend(execution, records, command, available)
                if action == "begin":
                    if condition not in proposed["execution"]["startable"]:
                        raise RevisionConflict("NOT_STARTABLE")
                elif (condition in command["exclude"] or proposed["minutes"][condition] > proposed["budget"]
                      or (command.get("goal") and condition not in proposed["plan"])):
                    raise RevisionConflict("OUT_OF_SCOPE")
                rid = uuid4().hex
                history = [r for r in records if r["goal"] == goal]
                role, reason, anchor_id = evidence.choose(history, condition, now)
                # A lesson shown in another tab must also postpone a delayed item.
                exposure = _exposures(db,scope).get(goal)
                if role == "transfer" and exposure is not None and now - exposure < DAY:
                    role, reason = "lesson", "too_soon"
                item = bank.item_for(condition, role)
                if role == "transfer" and journal.seen_elsewhere(bank.fingerprint(item)):
                    role, reason = "practice", "seen"
                    item = bank.item_for(condition, role)
                active = dict(id=rid, start_id=command["request_id"], condition=condition,
                              goal=goal, citation_id=citation_id, opened=now, status="open",
                              slot=f"{condition}.{role}", role=role, item=item, helped=False,
                              initial_reason=reason, anchor_id=anchor_id,
                              fingerprint=bank.fingerprint(item), item_version=bank.version(condition),
                              rule_version=evidence.RULE,
                              approved_at_open=(condition, bank.version(condition)) in REVIEWED_ITEMS)
                journal.start(active)
                records.append(active)
                if action == "begin":
                    execution.control(command, active)
        elif action in {"hint", "submit", "report", "skip", "explain"} | evidence.CHANGES:
            r = journal.index.get(command["attempt_id"])
            if not r:
                raise LookupError
            # Older internal callers could report help once without a receipt ID.
            request = command.get("request_id") or ("legacy-report" if action == "report" else "")
            if not request:
                raise ValueError
            data = {}
            if action == "submit":
                answer = command["answer"].strip()
                if not answer:
                    raise ValueError
                key = r["key"] if r["role"] == "legacy" else bank.solve(r["item"])[0]
                data = {"answer": answer, "grade": bank.grade(answer, key)}
            if action in evidence.CHANGES:
                data = {"base": command.get("base_revision")}
                if action == "appeal":
                    if command.get("reason") not in {"grading", "ambiguous", "other"}:
                        raise ValueError
                    data["reason"] = command["reason"]
            repeated = journal.replay(r, action, request, data)
            if not repeated:
                if action in {"hint", "submit", "skip"}:
                    if execution.current:
                        execution.check(command)
                        if execution.current["since"] is None and action != "skip":
                            raise RevisionConflict("PAUSED")
                    if r is not active or now < r["opened"]:
                        raise RevisionConflict("CLOSED")
                elif r["status"] != "closed":
                    raise RevisionConflict("NOT_SUBMITTED")
                if action in evidence.CHANGES:
                    if r["withdrawn"] or data["base"] != r["revision"]:
                        raise RevisionConflict("STALE_EVIDENCE")
                    if (action == "appeal" and r["appealed"]) or (
                        action == "cancel_appeal" and not r["appealed"]
                    ):
                        raise RevisionConflict("APPEAL_STATE")
                if action == "submit" and r["role"] == "transfer" and not r["helped"]:
                    exposure = _exposures(db, scope).get(r["goal"])
                    if exposure is not None and r["opened"] - DAY < exposure <= now:
                        journal.append(r, "related_solution", "lesson-exposure/" + request,
                                       max(r["opened"], exposure), {})
                journal.append(r, action, request, now, data)
                if action in {"submit", "skip"}:
                    if execution.current:
                        execution.finish(command)
                        trigger = "skipped" if action == "skip" else ADJUSTMENT_BY_GRADE.get(data["grade"])
                        if trigger:
                            adjustment = (trigger, r["condition"])
                    active = None
                elif action == "hint" and execution.current:
                    execution.record(command, attempt=r["id"], condition=r["condition"])
                elif execution.revision:
                    # Keep the queue intact, but invalidate stale tabs after C1 changes.
                    execution.record(command, attempt=r["id"], condition=r["condition"])
            # A duplicate receipt acknowledges the event but must not re-expose
            # the answer without a new timestamp.
            if action == "explain" and not repeated:
                if active and active["goal"] == r["goal"]:
                    related = r["id"] + "/" + request
                    journal.append(active, "related_solution", related, now, {})
                if r["role"] == "legacy":
                    solution, steps = r["key"], []
                else:
                    solution, steps = bank.solve(r["item"])
                explanation = {"id": r["id"], "solution": solution, "steps": steps}
        elif action not in {"plan", "resume", "save"} | CONTROLS:
            raise ValueError
        evidence.project(records, ALL_TASKS, REVIEWED_ITEMS, available)
        result = _recommend(execution, records, command, available)
        comparison = None
        if execution.revision and action in {"plan", "save"} and not command.get("new_round"):
            comparison = execution.comparison(before, result)
        if action == "save":
            same = (not command.get("request_id") and execution.revision
                    and execution.row["preview_id"] == command.get("preview_id")
                    and execution.row["prefs"] == result["prefs"])
            if not same:
                if active or command.get("preview_id") != result["preview_id"]:
                    raise RevisionConflict("STALE_PLAN")
                if not result["feasible"] or not result["plan"]:
                    raise ValueError
                execution.row["comparison"] = dict(comparison, applied=True) if comparison else None
                execution.confirm(command, result)
            result = _recommend(execution, records, dict(command, action="resume"), available)
        if adjustment:
            execution.row["comparison"] = execution.comparison(before, result, *adjustment)
            execution.persist()
        completed = [r for r in records if r["status"] == "closed"]
        visible = _public(active) if active else None
        if execution.current and execution.current["since"] is None:
            visible.pop("item", None)
        return {
            **result,
            "active": visible,
            "last": _public(completed[-1]) if completed and not active else None,
            "history": [_public(r) for r in reversed(records) if r["status"] != "open"] if not active else [],
            "evidence_counts": evidence.counts(records),
            "comparison": comparison if action == "plan" else execution.current_comparison(result),
            "explanation": explanation,
        }
