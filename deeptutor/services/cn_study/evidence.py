"""Course-scoped append-only evidence. Projections are rebuilt inside the write transaction."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import bank
from .store import RevisionConflict

DAY = 86_400_000
WINDOW = 1_800_000
COURSE_ZONE = timezone(timedelta(hours=8))
CHANGES = {"appeal", "cancel_appeal", "withdraw"}
RULE = "c1.1"


def _apply(row, kind, at, data):
    row["revision"] += 1
    row["timeline"].append({"kind": kind, "at": at})
    if kind == "submit":
        grade = data["grade"]
        row.update(status="closed", closed=at, submitted=data["answer"], grade=grade,
                   correct=None if grade in ("unknown", "partial") else grade == "correct")
    elif kind in {"hint", "report", "related_solution"}:
        row["helped"] = True
        if kind != "report":
            row["hint_ms"] = at
    elif kind in {"skip", "expired"}:
        row.update(status="skipped" if kind == "skip" else "expired", ended=at)
    elif kind == "explain":
        row["explained_ms"] = at
    elif kind in {"appeal", "cancel_appeal"}:
        row.update(appealed=kind == "appeal", appeal_reason=data.get("reason", ""))
    elif kind == "withdraw":
        row.update(withdrawn=True, appealed=False)


class Journal:
    def __init__(self, db, scope):
        self.db = db
        self.scope = scope
        self.index = {}
        self.receipts = {}
        self._other_items = None
        for source in db.execute(
            "SELECT rowid,payload FROM drills WHERE owner=? AND course_id=? ORDER BY rowid", scope
        ):
            row = json.loads(source[1])
            if row.get("role") == "transfer":
                row["seen_elsewhere"] = self.seen_elsewhere(row.get("fingerprint"), before=source[0])
            self._add(row)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='c1_events'").fetchone():
            return  # Read-only summaries of pre-C1 courses must not migrate the database.
        for event in db.execute(
            "SELECT attempt_id,kind,request_id,at_ms,payload FROM c1_events "
            "WHERE owner=? AND course_id=? ORDER BY seq", scope
        ):
            key, kind, request, at, payload = event
            data = json.loads(payload)
            self.receipts[key, kind, request] = data
            _apply(self.index[key], kind, at, data)

    def seen_elsewhere(self, fingerprint, *, before=None):
        if self._other_items is None:
            self._other_items = dict(self.db.execute(
                "SELECT json_extract(payload,'$.fingerprint'),MIN(rowid) FROM drills "
                "WHERE owner=? AND course_id<>? GROUP BY 1", self.scope,
            ))
        earlier = self._other_items.get(fingerprint) if fingerprint else None
        return earlier is not None and (before is None or earlier < before)

    def _add(self, row):
        row.update(revision=0, timeline=[], appealed=False, withdrawn=False)
        if "slot" not in row:
            row.update(role="legacy", grade="correct" if row.get("correct") else "incorrect")
        self.index[row["id"]] = row

    def start(self, row):
        self.db.execute("INSERT INTO drills VALUES(?,?,?,?)",
                        (*self.scope, row["id"], json.dumps(row)))
        self._add(row)
        self.append(row, "start", row["start_id"], row["opened"], {})

    def replay(self, row, kind, request, data):
        receipt = self.receipts.get((row["id"], kind, request))
        if receipt is None:
            return False
        if receipt != data:
            raise RevisionConflict("ID_REUSED")
        return True

    def append(self, row, kind, request, at, data):
        self.db.execute(
            "INSERT INTO c1_events(owner,course_id,attempt_id,kind,request_id,at_ms,payload) "
            "VALUES(?,?,?,?,?,?,?)", (*self.scope, row["id"], kind, request, at, json.dumps(data))
        )
        self.receipts[row["id"], kind, request] = data
        _apply(row, kind, at, data)


def anchor(history):
    """Withdrawal does not erase exposure or make a waiting period shorter."""
    latest = None
    for row in history:
        times = [row[field] for field in ("hint_ms", "explained_ms") if field in row]
        if row["status"] == "closed" and not (row["eligible"] and row["correct"]):
            times.append(row["closed"])
        if times and (latest is None or max(times) >= latest[0]):
            latest = (max(times), row)
    # Do not fall back to an older clock or consume a delayed item on a lost origin.
    if latest is None or latest[1]["excluded"] or latest[1]["appealed"]:
        return None, None
    return latest[0], latest[1]["id"]


def choose(history, condition, now):
    start, reference = anchor(history)
    seen = any(r["condition"] == condition for r in history)
    if seen:
        return "practice", "seen", reference
    if start is None:
        return "lesson", "no_anchor", None
    if now - start < DAY:
        return "lesson", "too_soon", reference
    return "transfer", "independent", reference


def project(records, tasks, approved, available):
    """Replay in exposure order. Revoke dependent support without deleting its facts."""
    by_id = {}
    fingerprints = set()
    seen = set()
    last_training = {}
    for row in records:
        key = row["condition"]
        row["goal"] = tasks[key][0]
        row["source_invalid"] = not available(row.get("citation_id"))
        ref = by_id.get(row.get("anchor_id"))
        role = row["role"]
        legacy = role == "legacy"
        invalid_version = not legacy and (
            row["item_version"] not in {1, bank.version(key)} or row.get("rule_version") != RULE
            or row["fingerprint"] != bank.fingerprint(bank.item_for(key, role, item_version=row["item_version"]))
            or row["fingerprint"] != bank.fingerprint(row["item"])
        )
        reviewed = not legacy and not invalid_version and row["item_version"] == bank.version(key) and (key, row["item_version"]) in approved
        row["reviewed"] = reviewed
        row["excluded"] = row["withdrawn"] or row["source_invalid"] or invalid_version
        reason = row.get("initial_reason", "legacy")
        if row["withdrawn"]:
            reason = "withdrawn"
        elif row["source_invalid"]:
            reason = "source_invalid"
        elif invalid_version:
            reason = "version"
        elif row["appealed"]:
            reason = "appealed"
        elif row["status"] in {"expired", "skipped"}:
            reason = row["status"]
        elif row.get("grade") in {"partial", "unknown"}:
            reason = row["grade"]
        elif row["helped"]:
            reason = "assisted"
        elif role == "transfer":
            if key in seen or row["fingerprint"] in fingerprints or row.get("seen_elsewhere"):
                reason = "seen"
            elif not ref or ref["excluded"] or ref["appealed"]:
                reason = "anchor_invalid"
            elif (row["goal"] in last_training and
                  row["opened"] - last_training[row["goal"]] < DAY):
                # A late help report converts an earlier independent answer into
                # training, which may invalidate a subsequent attempt's interval.
                reason = "too_soon"
            elif row["item_version"] != bank.version(key):
                reason = "version"
            elif row.get("approved_at_open") and not reviewed:
                reason = "review_revoked"
            elif not row.get("approved_at_open"):
                reason = "reviewed_later" if reviewed else "unreviewed"
            elif row["status"] == "closed" and not row["correct"]:
                reason = "incorrect"
        row["reason"] = reason
        row["pending_review"] = reason in {
            "appealed", "partial", "unknown", "unreviewed", "version", "review_revoked",
        }
        row["eligible"] = reason in {"independent", "incorrect"} and role == "transfer"
        if row["status"] == "closed" and not (row["eligible"] and row["correct"]):
            last_training[row["goal"]] = row["closed"]
        seen.add(key)
        fingerprints.add(row.get("fingerprint"))
        by_id[row["id"]] = row


def usable_correct_answer(row):
    """Accept practice evidence without using an attempt retroactively approved."""
    return (row["correct"] and not row["excluded"] and not row["helped"]
            and not row["pending_review"] and row["reason"] != "reviewed_later")


def counts(records):
    """Count course-local outcomes without returning attempt IDs or item contents."""
    totals = {"passed": 0, "pending": 0, "practice": 0, "unavailable": 0}
    for row in records:
        if row["status"] != "closed":
            continue
        if row["pending_review"]:
            totals["pending"] += 1
        elif row["excluded"]:
            totals["unavailable"] += 1
        elif row["eligible"] and row["correct"]:
            totals["passed"] += 1
        else:
            totals["practice"] += 1
    return totals


def summarize(records, tasks):
    status = dict.fromkeys(tasks, "unseen")
    support = {}
    for row in records:
        if row["status"] != "closed":
            continue
        key = row["condition"]
        if row["excluded"]:
            continue
        if row["eligible"]:
            status[key] = "verified_once" if row["correct"] else "needs_review"
            support[key] = row
        elif row["pending_review"]:
            if key not in support:
                status[key] = "pending_review"
        elif status[key] == "unseen":
            status[key] = "needs_retest"
    goals = {}
    for goal in dict.fromkeys(v[0] for v in tasks.values()):
        history = [r for r in records if r["goal"] == goal]
        passed = [r for r in support.values() if r["goal"] == goal and r["correct"]]
        dates = {datetime.fromtimestamp(r["closed"] / 1000, COURSE_ZONE).date() for r in passed}
        counterexample = any(r["goal"] == goal and not r["correct"] for r in support.values())
        last, _ = anchor(history)
        goals[goal] = {
            "support_ids": [r["id"] for r in passed],
            "conditions": [r["condition"] for r in passed],
            "days": len(dates), "multi_condition": len(dates) >= 2 and not counterexample,
            "counterexample": counterexample,
            "next_ms": None if last is None else last + DAY,
            "unseen": [k for k, (g, _, _) in tasks.items() if g == goal
                       and not any(r["condition"] == k for r in history)],
        }
    return status, goals

