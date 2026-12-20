"""Confirmed course queues. All transitions share the C1 SQLite transaction."""
import json
from hashlib import sha256
from math import ceil
from statistics import median
from uuid import uuid4

from .evidence import WINDOW, usable_correct_answer
from .store import RevisionConflict

MINUTE = 60_000
CONTROLS = {"begin", "pause", "continue", "omit"}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def allowance(prefs, now, spent):
    remaining = prefs["minutes"] * MINUTE - spent
    if prefs["deadline_ms"] is not None:
        remaining = min(remaining, prefs["deadline_ms"] - now)
    return max(0, remaining)


def has_active_attempt(db, owner, now, course_id=None):
    """Read attempt timing only. A later training request records the expiry."""
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('review_plans','c1_events')",
    )}
    query = ("SELECT d.course_id,d.id,json_extract(d.payload,'$.opened') FROM drills d "
             "WHERE d.owner=? AND json_extract(d.payload,'$.status')='open'")
    params = (owner,)
    if course_id is not None:
        query += " AND d.course_id=?"
        params += (course_id,)
    if "c1_events" in tables:
        query += (" AND NOT EXISTS (SELECT 1 FROM c1_events e WHERE e.owner=d.owner "
                  "AND e.course_id=d.course_id AND e.attempt_id=d.id "
                  "AND e.kind IN ('submit','skip','expired'))")
    for cid, attempt_id, opened in db.execute(query, params):
        if opened is not None and now >= opened + WINDOW:
            continue
        if "review_plans" in tables:
            run = Execution(db, (owner, cid), now)
            if run.current and run.current["id"] == attempt_id and now >= run.stop_at():
                continue
        return True
    return False


class Execution:
    def __init__(self, db, scope, now):
        self.db, self.scope, self.now = db, scope, now
        saved = db.execute("SELECT payload FROM review_plans WHERE owner=? AND course_id=?", scope).fetchone()
        self.row = dict(tasks=[], completed=[], skipped=[], spent=0, current=None, revision="")
        if saved:
            self.row.update(json.loads(saved[0]))
            self.row["prefs"] = {"goal": "", "citation_id": "", **self.row["prefs"]}

    @property
    def current(self):
        return self.row["current"]

    @property
    def revision(self):
        return self.row["revision"]

    def replay(self, cmd):
        if not cmd.get("request_id") or cmd["action"] in {"plan", "resume"}:
            return False
        existing = self.db.execute(
            "SELECT digest FROM review_events WHERE owner=? AND course_id=? AND request_id=?",
            (*self.scope, cmd["request_id"]),
        ).fetchone()
        if not existing:
            return False
        if existing[0] != digest(cmd):
            raise RevisionConflict("ID_REUSED")
        return True

    def record(self, cmd, *, condition="", attempt="", duration=0):
        self.row["revision"] = uuid4().hex
        self.persist()
        self.db.execute(
            "INSERT INTO review_events(owner,course_id,request_id,digest,revision,kind,at_ms,"
            "attempt_id,condition,duration_ms,spent_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (*self.scope, cmd.get("request_id") or uuid4().hex, digest(cmd), self.revision,
             cmd["action"], self.now, attempt, condition, duration, self.row["spent"]),
        )

    def persist(self):
        self.db.execute("INSERT OR REPLACE INTO review_plans VALUES(?,?,?)",
                        (*self.scope, json.dumps(self.row)))

    def comparison(self, before, proposal, trigger="preview", condition=""):
        costs = proposal["minutes"]
        after = proposal["plan"]
        omissions = proposal["omissions"]
        previous = self.row["prefs"]
        before_budget = allowance(previous, self.now, proposal["execution"]["spent_ms"]) // MINUTE
        after_total = proposal["prefs"]["minutes"]
        if trigger == "preview" and (after_total < previous["minutes"] or proposal["budget"] < before_budget):
            trigger = "budget"
        rows = []
        for key in dict.fromkeys([*before, *after]):
            prior = before.index(key) + 1 if key in before else None
            following = after.index(key) + 1 if key in after else None
            if following is None:
                reason = omissions.get(key, "unavailable")
            elif key in proposal["remediation"]:
                reason = "remediation"
            elif key in proposal["due"]:
                reason = "due"
            else:
                reason = "selected"
            rows.append(dict(condition=key, minutes=costs[key], before=prior,
                             after=following, reason=reason))
        return dict(trigger=trigger, condition=condition, tasks=rows,
                    before_total=previous["minutes"], after_total=after_total, before_budget=before_budget,
                    budget=proposal["budget"], remaining=sum(costs[key] for key in after))

    def current_comparison(self, proposal):
        saved = self.row.get("comparison")
        if not saved:
            return None
        # The saved adjustment is historical. Show it only while its tasks and
        # reasons still agree with the current proposal.
        before = [row["condition"] for row in saved["tasks"] if row["before"] is not None]
        current = self.comparison(before, proposal, saved["trigger"], saved["condition"])
        if current["tasks"] == saved["tasks"]:
            return saved
        return None

    def confirm(self, cmd, preview):
        if self.current:
            raise RevisionConflict("ACTIVE_DRILL")
        if cmd.get("new_round"):
            self.row.update(completed=[], skipped=[], spent=0)
        self.row.update(tasks=preview["plan"], prefs=preview["prefs"], preview_id=preview["preview_id"])
        self.record(cmd)

    def check(self, cmd):
        if not self.revision or cmd.get("plan_revision") != self.revision:
            raise RevisionConflict("STALE_PLAN")
        if self.current and self.now < self.current["changed"]:
            raise RevisionConflict("CLOCK_REVERSED")

    def stop_at(self):
        """Wall-clock C1 window and exam deadline continue even during a pause."""
        c = self.current
        end = c["opened"] + WINDOW
        prefs = self.row["prefs"]
        if prefs["deadline_ms"] is not None:
            end = min(end, prefs["deadline_ms"])
        if c["since"] is not None:
            end = min(end, c["since"] + prefs["minutes"] * MINUTE - self.row["spent"])
        return end

    def elapsed(self):
        if not self.current or self.current["since"] is None:
            return 0
        return max(0, min(self.now, self.stop_at()) - self.current["since"])

    def settle(self):
        delta = self.elapsed()
        self.row["spent"] += delta
        self.current["duration"] += delta
        self.current.update(since=None, changed=self.now)

    def finish(self, cmd):
        self.settle()
        c = self.current
        self.row["tasks"].remove(c["condition"])
        self.row["completed" if cmd["action"] == "submit" else "skipped"].append(c["condition"])
        self.row["current"] = None
        self.row.pop("comparison", None)
        self.record(cmd, attempt=c["id"], condition=c["condition"], duration=c["duration"])

    def control(self, cmd, active):
        self.check(cmd)
        action = cmd["action"]
        if action == "omit":
            key = cmd["condition"]
            if active or key not in self.row["tasks"]:
                raise RevisionConflict("NOT_PENDING")
            self.row["tasks"].remove(key)
            self.row["skipped"].append(key)
            self.record(cmd, condition=key)
            return
        if action == "begin":
            self.row["current"] = dict(id=active["id"], condition=active["condition"],
                                       since=self.now, opened=self.now, changed=self.now, duration=0)
        elif not self.current or (action == "pause") != (self.current["since"] is not None):
            raise RevisionConflict("TIMER_STATE")
        elif action == "pause":
            self.settle()
        else:
            self.current.update(since=self.now, changed=self.now)
        c = self.current
        self.record(cmd, condition=c["condition"], attempt=c["id"], duration=c["duration"])

    def estimates(self, records, tasks):
        usable = {r["id"] for r in records if r["status"] == "closed" and usable_correct_answer(r)}
        samples = {k: [] for k in tasks}
        for attempt, key, duration in self.db.execute(
            "SELECT attempt_id,condition,duration_ms FROM review_events "
            "WHERE owner=? AND course_id=? AND kind='submit' ORDER BY seq", self.scope
        ):
            if attempt in usable and duration > 0:
                samples[key].append(duration)
        personal = {k: ceil(median(t[-5:]) / MINUTE) for k, t in samples.items() if len(t) >= 3}
        return {k: personal.get(k, row[1]) for k, row in tasks.items()}, sorted(personal)

    def public(self, tasks, ready, costs, available, status):
        if not self.revision:
            return None
        row, c = self.row, self.current
        prefs = row["prefs"]
        spent = row["spent"] + self.elapsed()
        remaining = allowance(prefs, self.now, spent)
        blocked = [k for k in row["tasks"] if set(tasks[k][2]) - ready or status[k] == "pending_review"]
        invalid = not available(prefs["citation_id"])
        if c:
            state = "paused" if c["since"] is None else "running"
        elif not row["tasks"]:
            state = "finished"
        elif not remaining:
            state = "ended"
        else:
            state = "ready"
        return dict(state=state, revision=self.revision, spent_ms=spent, remaining_ms=remaining,
                    condition=c["condition"] if c else "", source_invalid=invalid,
                    window_ms=self.stop_at() - self.now if c else None,
                    deadline_ms=prefs["deadline_ms"],
                    deadline_remaining_ms=None if prefs["deadline_ms"] is None else max(0, prefs["deadline_ms"] - self.now),
                    total=prefs["minutes"],
                    blocked=blocked, completed=row["completed"], skipped=row["skipped"],
                    startable=[k for k in row["tasks"] if k not in blocked and not invalid
                               and costs[k] * MINUTE <= remaining and not c])

