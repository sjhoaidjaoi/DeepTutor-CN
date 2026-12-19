"""One real-clock check against the immutable 06-B synthetic sample. No clock override."""
import json
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / ".pytest_tmp/cn-classes/home3/data/user/cn_study.db"
EXPECTED = "AFDCBAC77E2B4EC560603135A2A437721A323C853070DBAA0F86E5DF01E53E40"
ANCHOR = 1797574292201
DAY = 86_400_000
ZONE = timezone(timedelta(hours=8))


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, ZONE).isoformat(timespec="milliseconds")


def sample():
    check(not SOURCE.is_symlink(), "Unexpected database link")
    raw = SOURCE.read_bytes()
    check(sha256(raw).hexdigest().upper() == EXPECTED, "Source digest mismatch")
    return raw


def verify(home, owner, cid):
    os.environ.update(DEEPTUTOR_HOME=str(home), DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",
                      DEEPTUTOR_REGRESSION_MODE="OFFLINE", LIVE_MODEL_AUTHORIZATION="PENDING",
                      CAMPUS_MODEL_STOP="1", PRODUCTION_AUTO_ROUTING_ALLOWED="False")
    from deeptutor.services.cn_study.store import DoubtStore
    from deeptutor.services.cn_study.training import run

    store = DoubtStore(home / "data/user", *owner)

    def call(action, **opts):
        return run(store, cid, dict(action=action, minutes=4, goal="stack", focus=[],
                                    locked=["full"], exclude=["mixed", "pop"],
                                    request_id=uuid4().hex, **opts))

    preview = call("plan", new_round=True)
    check(preview["plan"] == ["full"] and not preview["active"], "Unexpected plan")
    saved = call("save", new_round=True, preview_id=preview["preview_id"])
    started = call("begin", condition="full", plan_revision=saved["execution"]["revision"])
    active = started["active"]
    elapsed = active["opened"] - ANCHOR
    check(elapsed >= DAY and active["slot"] == "full.transfer", "Wrong interval or slot")
    check(active["item"]["capacity"] == 2 and
          active["item"]["ops"] == "push(0), push(12), push(-1), push(5), top()", "Changed prompt")
    check(active["pending_review"] and not active["eligible"], "Check independent review list")
    # Capacity two. Only 0 and 12 fit, so the top element stays 12.
    end = call("submit", answer="12", attempt_id=active["id"], plan_revision=started["execution"]["revision"])
    row, timer = end["last"], end["execution"]
    check(row["correct"] is True and not row["helped"] and not row["eligible"]
          and row["reason"] == "unreviewed" and end["status"]["full"] == "pending_review"
          and not end["objectives"]["stack"]["support_ids"], "Unexpected C1 judgment")
    check([event["kind"] for event in row["timeline"]] == ["start", "submit"], "Help or retry")
    check(timer["completed"] == ["full"] and not end["saved"] and timer["state"] == "finished",
          "C2 completion missing")
    print(json.dumps(dict(opened=stamp(row["opened"]), closed=stamp(row["closed"]),
                          elapsed_ms=elapsed, slot=row["slot"], correct=row["correct"],
                          helped=row["helped"], eligible=row["eligible"], reason=row["reason"],
                          status=end["status"]["full"], completed=timer["completed"],
                          spent_ms=timer["spent_ms"]), ensure_ascii=False))


def main():
    raw = sample()
    with closing(sqlite3.connect(SOURCE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        (owner, cid, payload), = db.execute("SELECT owner,course_id,payload FROM drills").fetchall()
        origin = json.loads(payload)
        check(origin["status"] == "closed" and origin["closed"] == ANCHOR and
              origin["condition"] == "pop" and origin["helped"], "Unexpected anchor")
    now = time.time_ns() // 1_000_000
    print("anchor", stamp(ANCHOR), "earliest", stamp(ANCHOR + DAY), "now", stamp(now))
    if now < ANCHOR + DAY:
        print("WAITING. No copy created or question opened. SHA256", EXPECTED)
        return 2
    with tempfile.TemporaryDirectory(prefix="real-retest-", dir=ROOT / ".pytest_tmp") as tmp:
        home = Path(tmp)
        folder = home / "data/user"
        folder.mkdir(parents=True)
        (folder / SOURCE.name).write_bytes(raw)
        verify(home, json.loads(owner), cid)
    check(sample() == raw, "Original changed")
    print("PASS. Original unchanged. SHA256", EXPECTED)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

