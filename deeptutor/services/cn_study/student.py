"""Private student workspace documents, opt-in team board and account-wide allowance."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

CN = timezone(timedelta(hours=8))
SECTIONS = ("notes", "exams", "contests", "schedule", "growth", "resources", "tools", "sheets", "research", "cards")
LIMIT = 12 * 1024**2
SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
 owner TEXT, area TEXT, revision INTEGER, data TEXT, PRIMARY KEY(owner,area));
CREATE TABLE IF NOT EXISTS requests(
 account TEXT, id TEXT, day TEXT, task TEXT, status TEXT, PRIMARY KEY(account,id));
CREATE INDEX IF NOT EXISTS daily ON requests(account,day);
CREATE TABLE IF NOT EXISTS board(
 id TEXT PRIMARY KEY, owner TEXT, scope TEXT, contest TEXT, title TEXT, contact TEXT, created TEXT);
"""


class Conflict(Exception):
    pass


class Exhausted(Exception):
    pass


def now():
    return datetime.now(CN)


def policy(user):
    """An operator can assign tiers, daily counts and optional model names server-side."""
    off = {"enabled": False, "daily": 0, "tier": "未开通", "models": {}}
    if (os.getenv("CAMPUS_MODEL_STOP") != "0"
            or os.getenv("DEEPTUTOR_CN_ASSISTANT") != "1"
            or os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE") == "offline_test"
            or os.getenv("DEEPTUTOR_MODEL_BUDGET_ENABLED") != "1"
            or os.getenv("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED") != "1"):
        return off
    try:
        config = json.loads(os.environ["DEEPTUTOR_CN_ALLOWANCES"])
        tier = config["accounts"].get(user, config.get("default", ""))
        rule = config["tiers"][tier]
        daily = int(rule["daily"])
        if 1 <= daily <= 500 and isinstance(rule["models"], dict):
            return dict(enabled=True, daily=daily, tier=tier, models=rule["models"])
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return off


class StudentStore:
    def __init__(self, root: Path, user: str, generation, workspace):
        self.path = root / "student.db"
        self.account = sha256(json.dumps([user, generation]).encode()).hexdigest()
        self.scope = workspace or ""
        self.owner = json.dumps([self.account, self.scope])
        self.identity = sha256(self.owner.encode()).hexdigest()

    @contextmanager
    def connect(self, write=False):
        if self.path.is_symlink():
            raise OSError("invalid store")
        if not write and not self.path.exists():
            yield None
            return
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        mode = "rwc" if write else "ro"
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True)) as con:
            con.row_factory = sqlite3.Row
            with con:
                if write:
                    con.executescript(SCHEMA)
                    con.execute("BEGIN IMMEDIATE")
                yield con

    def read(self):
        with self.connect() as con:
            if not con:
                return {}
            return {r["area"]: dict(revision=r["revision"], data=json.loads(r["data"]))
                    for r in con.execute("SELECT * FROM documents WHERE owner=?", (self.owner,))}

    def next_steps(self):
        """Only expose counts and the nearest active contest deadline to chat."""
        summary = dict(drafts=0, revisions=0, deadline=None)
        with self.connect() as con:
            if not con:
                return summary
            # Extract only the lengths/flags, never the content of a student's answer.
            exam = con.execute("""
                SELECT CASE WHEN json_type(data, '$.drafts')='array'
                            THEN json_array_length(data, '$.drafts') ELSE 0 END +
                       CASE WHEN json_type(data, '$.run')='object'
                             AND json_extract(data, '$.run.finished') IS NULL
                             AND json_extract(data, '$.run.folio') IS NOT NULL THEN 1 ELSE 0 END,
                       (SELECT count(*) FROM json_each(documents.data, '$.revisions')
                        WHERE CASE WHEN type='object' THEN json_type(value, '$.done')='false' END)
                FROM documents WHERE owner=? AND area='exams'""", (self.owner,)).fetchone()
            if exam:
                summary.update(drafts=exam[0], revisions=exam[1])
            agenda = con.execute("SELECT data FROM documents WHERE owner=? AND area='schedule'",
                                 (self.owner,)).fetchone()
        if not agenda:
            return summary
        doc = json.loads(agenda[0])
        rows = doc.get("rows") if isinstance(doc, dict) else None
        current = now()
        limit = current + timedelta(days=7)
        closest = None
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("done") or row.get("kind") != "报名截止":
                continue
            name, at = row.get("name"), row.get("at")
            if not isinstance(name, str) or not name.strip() or not isinstance(at, str):
                continue
            try:
                date = datetime.fromisoformat(at)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=CN)
                if len(at) == 10:
                    date = date.replace(hour=23, minute=59, second=59)
                    if date.date() > limit.date():
                        continue
                elif date > limit or "T" not in at:
                    continue
                if date < current or (closest and closest <= date):
                    continue
            except (ValueError, OverflowError):
                continue
            closest = date
            summary["deadline"] = {"name": name.strip()[:120], "at": at}
        return summary

    def save(self, area, revision, data):
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if area not in SECTIONS or len(raw.encode()) > LIMIT:
            raise ValueError
        with self.connect(True) as con:
            row = con.execute("SELECT revision FROM documents WHERE owner=? AND area=?",
                              (self.owner, area)).fetchone()
            if (row[0] if row else 0) != revision:
                raise Conflict
            con.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?)",
                        (self.owner, area, revision + 1, raw))
        return revision + 1

    def teams(self, change=None):
        cutoff = (now() - timedelta(days=60)).isoformat()
        with self.connect(change is not None) as con:
            if not con:
                return []
            if change:
                con.execute("DELETE FROM board WHERE created<?", (cutoff,))
                if change.id:
                    count = con.execute("DELETE FROM board WHERE owner=? AND id=?",
                                        (self.owner, change.id)).rowcount
                    if not count:
                        raise LookupError
                else:
                    if con.execute("SELECT COUNT(*) FROM board WHERE owner=?",
                                   (self.owner,)).fetchone()[0] >= 15:
                        raise Exhausted
                    con.execute("INSERT INTO board VALUES(?,?,?,?,?,?,?)",
                                (uuid4().hex, self.owner, self.scope, change.contest,
                                 change.title, change.contact, now().isoformat()))
            rows = con.execute("SELECT * FROM board WHERE scope=? AND created>=? "
                               "ORDER BY owner=? DESC, created DESC LIMIT 250",
                               (self.scope, cutoff, self.owner))
            return [dict(id=r["id"], contest=r["contest"], title=r["title"], contact=r["contact"],
                         mine=r["owner"] == self.owner, created=r["created"]) for r in rows]

    def count(self, reserve=None):
        """Reserve before provider I/O. Charge ambiguous failures to prevent duplicate sends."""
        day = now().date().isoformat()
        with self.connect(reserve is not None) as con:
            if not con:
                return 0
            used = con.execute("SELECT count(*) FROM requests WHERE account=? AND day=?",
                               (self.account, day)).fetchone()[0]
            if reserve:
                key, task, cap = reserve
                if used >= cap:
                    raise Exhausted
                try:
                    con.execute("INSERT INTO requests VALUES(?,?,?,?,?)",
                                (self.account, key, day, task, "pending"))
                except sqlite3.IntegrityError as exc:
                    raise Conflict from exc
                used += 1
            return used

    def finish(self, key, status):
        with self.connect(True) as con:
            con.execute("UPDATE requests SET status=? WHERE account=? AND id=?",
                        (status, self.account, key))
