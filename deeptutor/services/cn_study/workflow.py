"""Course-scoped finite task graph. Commands advance at most one allowlisted node."""
from copy import deepcopy
import json
import re
from time import perf_counter_ns, time_ns
import unicodedata
from uuid import uuid4

from . import pilot, training
from .agent_runtime import dispatch
from .execution import Execution, digest
from .specialists import Blocked, FOCUS, ROLES, TOPICS, Team, checked_source
from .store import RevisionConflict

MAX_STEPS = 12
TERMINAL = {"cancelled", "done", "budget"}


def _duration(text):
    # A bare “二分” names the topic. Require the time unit before interpreting Chinese digits.
    amounts = re.findall(r"(-?\d+(?:\.\d+)?|半|[零一二两三四五六七八九十百]+)\s*(分钟|小时|min)", text)
    if not amounts:
        return 15
    if len(amounts) != 1:
        raise ValueError("Ambiguous study duration")
    value, unit = amounts[0]
    if value == "半" and unit == "小时":
        return 30
    if value.isdecimal():
        count = int(value)
    else:
        value = value.replace("两", "二")
        digits = "零一二三四五六七八九"
        if not re.fullmatch(r"(?:一百零?)?(?:[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])|一百", value):
            raise ValueError("Invalid study duration")
        count = 100 if "百" in value else 0
        low = value.split("百")[-1].lstrip("零")
        tens, sep, ones = low.partition("十")
        count += ((digits.index(tens or "一") * 10 + digits.index(ones))
                  if sep else digits.index(low))
    minutes = count * (60 if unit == "小时" else 1)
    if not 1 <= minutes <= 180:
        raise ValueError("Invalid study duration")
    return minutes


def parse(text):
    sample_request = re.fullmatch(r"用(\d{1,3})分钟讲解并练习[：:](.+)", text.strip())
    question = sample_request[2] if sample_request else text.strip()
    material = pilot.sample(question)
    if material:
        focus = material["focus"]
        goal = training.TASKS[focus][0]
        minutes = _duration(sample_request[0]) if sample_request else 15
        steps = ["retrieve", "teach", "verify"]
        if sample_request:
            steps = ["retrieve", "teach", "select", "plan", "verify", "begin", "assess", "adjust"]
        return dict(goal=goal, minutes=minutes, steps=steps, focus=[focus],
                    case=material["case"], card_pin=digest(material))
    text = unicodedata.normalize("NFKC", text).lower().strip()
    topics = {k for k, pat in TOPICS.items() if re.search(pat, text)}
    if len(topics) != 1:
        raise ValueError("Choose one topic")
    goal, = topics
    focus = [k for k, pattern in FOCUS.items()
             if training.TASKS[k][0] == goal and re.search(pattern, text)]
    minutes = _duration(text)
    practice = bool(re.search(r"练|出题|做题|测验|复测|刷题|测试", text))
    plan = bool(re.search("安排|规划|计划|复习", text))
    lookup = bool(re.search(r"讲义|课件|资料|原文|查一下|找出|检索|课本|出处|笔记", text))
    teach = bool(re.search(r"讲(?!义)|解释|原理|理解|学|为什么|怎么|什么是|不会|教|弄懂", text))
    if re.search(r"不(?:要|用|想)?(?:出题|做题|练习|刷题)|只讲", text):
        practice = False
        teach = True
    if re.search(r"不(?:要|用)?讲|只练|只查|只规划", text):
        teach = False
    if not (practice or plan or lookup or teach):
        teach = True
    steps = []
    if lookup or teach or practice:
        steps.append("retrieve")
    if teach:
        steps.append("teach")
    if practice:
        steps.append("select")
    if plan or practice:
        steps.append("plan")
    steps.append("verify")
    if practice:
        steps.extend(["begin", "assess", "adjust"])
    return dict(goal=goal, focus=focus, minutes=minutes, steps=steps)


def _load(db, scope):
    if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0", scope).fetchone():
        raise LookupError
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='study_tasks'").fetchone():
        return None
    row = db.execute("SELECT payload FROM study_tasks WHERE owner=? AND course_id=? "
                     "ORDER BY rowid DESC LIMIT 1", scope).fetchone()
    return json.loads(row[0]) if row else None


def _public(db, scope, task):
    if task is None:
        return None
    keys = ("id", "revision", "state", "goal", "minutes", "focus", "steps", "log", "usage",
            "issue", "step_limit", "attempt")
    view = {k: task[k] for k in keys if k in task}
    if task.get("verified") and task["state"] in {"ready", "done"}:
        active = Execution(db, scope, time_ns() // 1_000_000)
        if task.get("final_revision") and active.revision != task["final_revision"]:
            return dict(view, issue="changed")
        # Never reveal a prior lesson during a different independent or paused attempt.
        if any(r["status"] == "open" for r in training.evidence.Journal(db, scope).index.values()):
            return dict(view, issue="active")
        if task.get("ref"):
            try:
                source = checked_source(db, scope, task)
                if "case" in task:
                    material = Team.material(task)
                    view["pilot"] = material
                    view["lesson"] = material["lesson"]
                view["source"] = source
            except Blocked:
                return dict(view, issue="source")
        for k in ("lesson", "plan", "replaces", "estimate", "grade", "status", "remaining",
                  "budget", "applied", "next_ms", "coaching", "first_reason"):
            if k in task:
                view[k] = task[k]
    return view


def latest(store, course, *, include_samples=False):
    scope = (store.owner, course)
    with store.read() as db:
        result = _public(db, scope, _load(db, scope))
    if include_samples:
        suggestions = [q for q, _ in pilot.QUESTIONS if pilot.sample(q)]
        if suggestions:
            return dict(result or {}, suggestions=suggestions)
    return result


def _progress(team, action):
    task = team.t
    state = task["state"]
    if state in TERMINAL:
        raise RevisionConflict("CLOSED")
    if action == "cancel":
        if task.get("attempt") and state == "answer" and team.study()["active"]:
            raise RevisionConflict("ACTIVE_DRILL")
        task.update(state="cancelled", issue="")
        return
    expected = {"running": "advance", "answer": "advance", "blocked": "retry", "ready": "confirm"}
    if action != expected[state]:
        raise RevisionConflict("NOT_READY")
    if state == "blocked" and not task.get("attempt"):
        # Retry revalidates all dependencies and never starts a timer by itself.
        if task["issue"] == "stale" and "plan" in task["steps"]:
            # Keep the verified page pin, but recompute the preview before any new confirmation.
            task.update(cursor=task["steps"].index("plan"), verified=False)
        else:
            task.update(cursor=0, verified=False)
            for field in ("ref", "pin", "lesson", "candidates", "preview"):
                task.pop(field, None)
    step = task["steps"][task["cursor"]]
    usage = task["usage"]
    # Reserve enough remaining steps to assess and replan before opening a timer.
    if usage["steps"] + len(task["steps"]) - task["cursor"] > task["step_limit"]:
        task.update(state="budget", issue="budget")
        return
    before = deepcopy(task)
    started = perf_counter_ns()
    team.db.execute("SAVEPOINT agent_work")
    try:
        if task.get("ref"):
            checked_source(team.db, team.scope, task)
        summary = dispatch(task, ROLES[step], step, getattr(team, step))
    except (Blocked, training.SourceUnavailable) as exc:
        team.db.execute("ROLLBACK TO agent_work")
        task.clear()
        task.update(before)
        task.update(state="blocked", issue=str(exc) if isinstance(exc, Blocked) else "source")
        summary = "本步未完成，已回滚"
    else:
        task["cursor"] += 1
        remaining = task["steps"][task["cursor"]:]
        state = "running" if remaining else "done"
        if remaining and remaining[0] in {"begin", "assess"}:
            state = "ready" if remaining[0] == "begin" else "answer"
        task.update(state=state, issue="")
    finally:
        team.db.execute("RELEASE agent_work")
    usage = task["usage"]
    usage["steps"] += 1
    last = next((s["id"] for s in reversed(task["log"]) if s["ok"]), None)
    task["log"].append(dict(id=usage["steps"], step=step, agent=ROLES[step],
                            depends_on=last if step != task["steps"][0] else None,
                            source=task.get("ref", ""), summary=summary,
                            ok=task["state"] != "blocked", at=team.now,
                            ms=(perf_counter_ns()-started)//1_000_000, calls=0, tokens=0, cost_fen=0))


def run(store, course, cmd):
    scope = (store.owner, course)
    action = cmd["action"]
    with store.write() as db:
        task = _load(db, scope)
        request = (*scope, cmd["request_id"])
        receipt = db.execute("SELECT task_id,digest FROM study_commands WHERE owner=? AND course_id=? "
                             "AND request_id=?", request).fetchone()
        if receipt:
            if receipt[1] != digest(cmd) or task["id"] != receipt[0]:
                raise RevisionConflict("ID_REUSED")
            return _public(db, scope, task)
        now = time_ns() // 1_000_000
        if action == "create":
            if task and task["state"] not in TERMINAL:
                raise RevisionConflict("TASK_EXISTS")
            limit = cmd.get("step_limit", MAX_STEPS)
            if not 1 <= limit <= MAX_STEPS:
                raise ValueError
            task = dict(**parse(cmd["text"]), id=uuid4().hex, revision=0, cursor=0,
                        selected=cmd.get("citation_id", ""), log=[], state="running", issue="",
                        step_limit=limit, usage=dict(steps=0, calls=0, tokens=0, cost_fen=0))
            if limit < len(task["steps"]):
                task.update(state="budget", issue="budget")
        else:
            if not task or task["id"] != cmd["id"] or task["revision"] != cmd["revision"]:
                raise RevisionConflict("STALE_TASK")
            _progress(Team(store, db, course, task, now), action)
        task["revision"] += 1
        db.execute(
            "INSERT INTO study_tasks VALUES(?,?,?,?,?,?) ON CONFLICT(owner,course_id,id) "
            "DO UPDATE SET payload=excluded.payload, exposed_at=excluded.exposed_at",
            (*scope, task["id"], task["goal"], task.get("exposed"), json.dumps(task, ensure_ascii=False)),
        )
        db.execute("INSERT INTO study_commands VALUES(?,?,?,?,?)", (*request, task["id"], digest(cmd)))
        return _public(db, scope, task)

