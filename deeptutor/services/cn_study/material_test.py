"""Course self-tests. Derive every question again from the authorized book at grading time."""
import json
import re
from time import time_ns
from uuid import uuid4

from . import disciplines, lesson_agents, planner, quiz_items, sources, specialists, team, training
from .store import RevisionConflict

DAY = training.DAY


def _document(db, scope, book):
    row = db.execute(
        "SELECT kb,filename,digest,page FROM citations WHERE owner=? AND course_id=? AND id=?",
        (*scope, book),
    ).fetchone()
    if not row:
        raise LookupError
    try:
        sources.validate_citation(row)
    except (LookupError, OSError, ValueError) as exc:
        raise training.SourceUnavailable from exc
    return row["kb"], row["filename"], row["digest"]


def _unit(fact):
    # Text files and Word use extraction offsets, not the textbook's printed page numbers.
    return "页" if fact["filename"].lower().endswith((".pdf", ".pptx")) else "段"


def _goals(fact):
    return lesson_agents.exposures({"source": fact})


def _skills(fact):
    goals = _goals(fact)
    return [key for key, pat in (specialists.FOCUS | disciplines.PATTERNS).items()
            if training.ALL_TASKS[key][0] in goals and re.search(pat, fact["quote"])]


def _expose(db, owner, facts, now):
    goals = {goal for fact in facts for goal in _goals(fact)}
    db.executemany(
        "INSERT INTO team_exposures VALUES(?,?,?) ON CONFLICT(owner,goal) "
        "DO UPDATE SET exposed_at=max(exposed_at,excluded.exposed_at)",
        [(owner, goal, now) for goal in goals],
    )


def _schedule(state, facts, now, exposure):
    # Use the same bounded C2 optimizer, with a distinct condition for each textbook fact.
    pool, queue = {}, {}
    for order, (key, record) in enumerate(state["memory"].items()):
        fact = facts[key]
        earliest = max([record["at"], *(exposure.get(g) or 0 for g in _goals(fact))]) + DAY
        wrong = not record["correct"]
        fragile = record["confidence"] < 2
        if not wrong and not fragile and record["delayed"]:
            continue
        due = earliest <= now
        high = wrong and record["confidence"] == 2
        if due:
            reason = "已到隔日复测时间"
        elif high:
            reason = "很确定却答错，先核对概念"
        elif wrong:
            reason = "对照原文后重新作答"
        elif fragile:
            reason = "答对但把握不足，再独立回忆"
        else:
            reason = "首次答对，隔日再检验"
        minutes = 3 if wrong and not due else 2
        label = "隔日复测" if due else fact["answer"]
        queue[key] = dict(page=fact["page"], unit=_unit(fact), label=label, reason=reason, minutes=minutes,
                          wrong=wrong, due=due, next_at=earliest)
        if wrong or fragile or due:
            pool[key] = planner.Candidate(key, key, minutes, 5 if high else 3 if wrong else 2,
                                          focus=high, due=due, order=order)
    spent = state.get("spent", 0)
    selection = planner.solve(pool, state["budget"] - spent)
    plan = selection["plan"]
    return dict(minutes=selection["estimated_min"], budget=state["budget"], spent=spent,
                scheduled=[queue[k] for k in plan],
                deferred=[q for k, q in queue.items() if k in pool and k not in plan],
                waiting=[q for k, q in queue.items() if k not in pool]), plan


def _start(state, keys, mode, now, facts):
    if not keys or state.get("active"):
        raise RevisionConflict
    nonce = uuid4().hex
    state["active"] = dict(keys=keys, mode=mode, nonce=nonce, opened=now,
                           # Freeze the selected option set across refreshes.
                           choices=[quiz_items.options(facts, key, nonce)
                                    if mode == "first" and i % 2 == 0 else []
                                    for i, key in enumerate(keys)])


def _grade(state, answers, facts, now):
    active = state.get("active")
    if not active:
        raise RevisionConflict
    keys = active["keys"]
    if len(keys) != len(answers):
        raise ValueError
    results = []
    for key, answer, choices in zip(keys, answers, active["choices"], strict=True):
        value = quiz_items.clean(answer["text"])
        selected = next((k for k in choices if quiz_items.clean(facts[k]["answer"]) == value), None)
        if not value or (choices and selected is None):
            raise ValueError
        fact = facts[key]
        correct = value == quiz_items.clean(fact["answer"])
        old = state["memory"].pop(key, {})
        delayed = active["mode"] == "delayed"
        result = dict(correct=correct, confidence=answer["confidence"], delayed=delayed,
                      at=now, ref=fact["ref"], skills=_skills(fact),
                      mistakes=old.get("mistakes", 0) + int(not correct))
        state["memory"][key] = result
        results.append(dict(key=key, confused=selected if not correct else None, **result))
    state["spent"] = state.get("spent", 0) + active.get("cost", 0)
    state["last"] = results
    state["active"] = None
    state["history"] = [dict(at=now, count=len(results), correct=sum(r["correct"] for r in results),
                             mode=active["mode"]), *state["history"][:11]]
    while len(state["memory"]) > 60:
        del state["memory"][next(iter(state["memory"]))]


def _public(book, state, facts, schedule, now):
    base = dict(book=book, revision=state["revision"], history=state["history"], now=now,
                size=len({quiz_items.clean(x["answer"]).casefold() for x in facts.values()}))
    active = state.get("active")
    if active:
        items = [dict(prompt=facts[k]["prompt"], page=facts[k]["page"], unit=_unit(facts[k]),
                      choices=[facts[c]["answer"] for c in choices])
                 for k, choices in zip(active["keys"], active["choices"], strict=True)]
        return dict(**base, mode=active["mode"], questions=items)
    feedback = []
    # Do not prime a delayed test by displaying the last answer key or comparison.
    blind = any(t["due"] for t in schedule["scheduled"] + schedule["deferred"])
    for row in state.get("last", []):
        if blind and now >= row["at"] + DAY:
            continue
        fact = facts[row["key"]]
        wrong = None if blind else facts.get(row.get("confused"))
        feedback.append(dict(answer=fact["answer"], quote=fact["quote"], section=fact["section"],
                             comparison=dict(answer=wrong["answer"], page=wrong["page"], quote=wrong["quote"]) if wrong else None,
                             ref=fact["ref"], goals=_goals(fact), unit=_unit(fact),
                             page=fact["page"], correct=row["correct"], confidence=row["confidence"],
                             mistakes=row["mistakes"]))
    return dict(**base, feedback=feedback, blind=blind, plan=schedule)


def command(store, cid, action, book="", revision="", count=3, minutes=10, answers=None, *, clock=None):
    scope = store.owner, cid
    with store.write() as db:
        if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0", scope).fetchone():
            raise LookupError
        team._guard_independent(db, store.owner)
        team._guard(db, store.owner, cid)
        now = time_ns() // 1_000_000 if clock is None else clock
        if not book and action == "view":
            latest = db.execute("SELECT book FROM material_tests WHERE owner=? AND course_id=? "
                                "ORDER BY updated DESC,rowid DESC LIMIT 1", scope).fetchone()
            if not latest:
                return None
            book = latest[0]
        doc = _document(db, scope, book)
        saved = db.execute("SELECT payload FROM material_tests WHERE owner=? AND course_id=? AND book=?",
                           (*scope, book)).fetchone()
        state = json.loads(saved[0]) if saved else dict(history=[], memory={}, budget=10, revision="")
        if action != "view" and state["revision"] != revision:
            raise RevisionConflict
        facts = quiz_items.extract(db, scope, doc)
        if not facts:
            raise ValueError
        active = state.get("active")
        if active and not set(active["keys"] + [k for row in active["choices"] for k in row]).issubset(facts):
            if action != "cancel":
                raise training.SourceUnavailable
        state["memory"] = {k: r for k, r in state["memory"].items() if k in facts}
        state["last"] = [r for r in state.get("last", []) if r["key"] in facts]
        exposure = training._exposures(db, scope)
        if now >= state.get("budget_at", 0) + DAY:
            state["spent"] = 0
        if action == "start":
            state.update(spent=0, budget_at=now)
            recent = {k: r["at"] for k, r in state["memory"].items()}
            _start(state, quiz_items.sample(facts, recent, count), "first", now, facts)
        elif action == "review":
            schedule, keys = _schedule(state, facts, now, exposure)
            if not keys:
                raise RevisionConflict
            due = schedule["scheduled"][0]["due"]
            batch = [k for k, task in zip(keys, schedule["scheduled"], strict=True) if task["due"] == due]
            _start(state, batch[:5], "delayed" if due else "correction", now, facts)
            selected = [t for t in schedule["scheduled"] if t["due"] == due][:5]
            state["active"]["cost"] = sum(t["minutes"] for t in selected)
            state["budget_at"] = now
        elif action == "submit":
            if active and active["mode"] == "delayed":
                for key in active["keys"]:
                    if any((exposure.get(g) or 0) > active["opened"] for g in _goals(facts[key])):
                        raise RevisionConflict
            _grade(state, answers or [], facts, now)
            _expose(db, store.owner, [facts[r["key"]] for r in state["last"]], now)
            exposure = training._exposures(db, scope)
        elif action == "plan" and not active:
            state.update(budget=minutes, spent=0, budget_at=now)
        elif action == "cancel" and active:
            state["active"] = None
        elif action != "view":
            raise ValueError
        if action in ("start", "review"):
            _expose(db, store.owner, [facts[k] for k in state["active"]["keys"]], now)
        if action != "view":
            state["revision"] = uuid4().hex
            db.execute("INSERT INTO material_tests VALUES(?,?,?,?,?) ON CONFLICT(owner,course_id,book) "
                       "DO UPDATE SET payload=excluded.payload,updated=excluded.updated",
                       (*scope, book, now, json.dumps(state, ensure_ascii=False)))
        if state.get("active"):
            return _public(book, state, facts, None, now)
        schedule, _ = _schedule(state, facts, now, exposure)
        return _public(book, state, facts, schedule, now)
