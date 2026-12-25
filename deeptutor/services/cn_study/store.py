"""Course doubts in a private workspace database, separate from graded evidence."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4


class RevisionConflict(Exception):
    """A request was reused or the underlying record changed."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS doubts (
    owner TEXT NOT NULL,
    id TEXT NOT NULL,
    course TEXT NOT NULL,
    term TEXT NOT NULL,
    source TEXT NOT NULL,
    question TEXT NOT NULL,
    resolved INTEGER NOT NULL CHECK (resolved IN (0,1)),
    revision INTEGER NOT NULL,
    created_ms INTEGER NOT NULL,
    PRIMARY KEY (owner, id)
);
CREATE INDEX IF NOT EXISTS doubts_order ON doubts(owner, created_ms DESC);
CREATE TABLE IF NOT EXISTS courses (
    owner TEXT NOT NULL, id TEXT NOT NULL, course TEXT NOT NULL, term TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1, archived INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(owner,id), UNIQUE(owner,course,term)
);
CREATE TABLE IF NOT EXISTS citations (
    owner TEXT NOT NULL, id TEXT NOT NULL, course_id TEXT NOT NULL,
    kb TEXT NOT NULL, filename TEXT NOT NULL, page INTEGER NOT NULL,
    digest TEXT NOT NULL, doubt_id TEXT NOT NULL,
    PRIMARY KEY(owner,id), FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id),
    UNIQUE(owner,course_id,kb,filename,page,digest,doubt_id)
);
CREATE TABLE IF NOT EXISTS lesson_pages (
    owner TEXT NOT NULL, citation TEXT NOT NULL, digest TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY(owner,citation), FOREIGN KEY(owner,citation) REFERENCES citations(owner,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS material_tests (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, book TEXT NOT NULL, updated INTEGER NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(owner,course_id,book),
    FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id),
    FOREIGN KEY(owner,book) REFERENCES citations(owner,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS drills (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(owner, course_id, id), FOREIGN KEY(owner, course_id) REFERENCES courses(owner,id)
);
CREATE TABLE IF NOT EXISTS c1_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL, course_id TEXT NOT NULL, attempt_id TEXT NOT NULL,
    kind TEXT NOT NULL, request_id TEXT NOT NULL, at_ms INTEGER NOT NULL, payload TEXT NOT NULL,
    FOREIGN KEY(owner,course_id,attempt_id) REFERENCES drills(owner,course_id,id),
    UNIQUE(owner,course_id,attempt_id,kind,request_id)
);
CREATE INDEX IF NOT EXISTS c1_replay ON c1_events(owner,course_id,seq);
CREATE TABLE IF NOT EXISTS review_plans (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(owner, course_id), FOREIGN KEY(owner, course_id) REFERENCES courses(owner,id)
);
CREATE TABLE IF NOT EXISTS review_events (
    seq INTEGER PRIMARY KEY, owner TEXT NOT NULL, course_id TEXT NOT NULL,
    request_id TEXT NOT NULL, digest TEXT NOT NULL, revision TEXT NOT NULL,
    kind TEXT NOT NULL, at_ms INTEGER NOT NULL, attempt_id TEXT NOT NULL,
    condition TEXT NOT NULL, duration_ms INTEGER NOT NULL, spent_ms INTEGER NOT NULL,
    UNIQUE(owner,course_id,request_id),
    FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id)
);
CREATE TABLE IF NOT EXISTS team_runs (
    owner TEXT NOT NULL, id TEXT NOT NULL, course_id TEXT NOT NULL, at INTEGER NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(owner,id),
    FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id)
);
CREATE INDEX IF NOT EXISTS team_runs_course ON team_runs(owner,course_id,at DESC);
CREATE TABLE IF NOT EXISTS team_exposures (
    owner TEXT NOT NULL, goal TEXT NOT NULL, exposed_at INTEGER NOT NULL,
    PRIMARY KEY(owner,goal)
);
CREATE TABLE IF NOT EXISTS study_tasks (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, id TEXT NOT NULL, goal TEXT NOT NULL,
    exposed_at INTEGER, payload TEXT NOT NULL,
    PRIMARY KEY(owner,course_id,id), FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id)
);
CREATE TABLE IF NOT EXISTS study_commands (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, request_id TEXT NOT NULL,
    task_id TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(owner,course_id,request_id),
    FOREIGN KEY(owner,course_id,task_id) REFERENCES study_tasks(owner,course_id,id)
);
CREATE TABLE IF NOT EXISTS course_lessons (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, id TEXT NOT NULL,
    goal TEXT NOT NULL, exposed_at INTEGER, payload TEXT NOT NULL,
    PRIMARY KEY(owner,course_id,id), FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id)
);
CREATE TABLE IF NOT EXISTS lesson_commands (
    owner TEXT NOT NULL, course_id TEXT NOT NULL, request_id TEXT NOT NULL,
    lesson TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(owner,course_id,request_id),
    FOREIGN KEY(owner,course_id,lesson) REFERENCES course_lessons(owner,course_id,id)
);
CREATE TABLE IF NOT EXISTS receipts (
    owner TEXT NOT NULL,
    request_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    record_id TEXT NOT NULL,
    PRIMARY KEY (owner, request_id)
);
"""


class DoubtStore:
    def __init__(self, root: Path, user_id: str, generation: str | None, workspace: str):
        self.path = root / "cn_study.db"
        self.owner = json.dumps([user_id, generation, workspace])

    def _connect(self, mode: str) -> sqlite3.Connection:
        if self.path.is_symlink():
            raise PermissionError("Invalid study database path")
        conn = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=4)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def read(self):
        if not self.path.exists():
            raise LookupError
        with closing(self._connect("ro")) as db:
            db.execute("BEGIN")
            yield db

    @contextmanager
    def write(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect("rwc")) as conn, conn:
            conn.executescript(_SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def catalog(self) -> list[dict]:
        if not self.path.exists():
            return []
        with closing(self._connect("ro")) as db:
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='courses'").fetchone():
                return []
            courses = {r["id"]: dict(r, links=[]) for r in db.execute(
                "SELECT id,course,term,revision,archived FROM courses WHERE owner=? ORDER BY rowid",
                (self.owner,),
            )}
            for row in db.execute(
                "SELECT id,course_id,kb,filename,page,digest,doubt_id FROM citations WHERE owner=?",
                (self.owner,),
            ):
                courses[row["course_id"]]["links"].append(dict(row))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='course_lessons'").fetchone():
                recent = db.execute("SELECT course_id FROM course_lessons WHERE owner=? ORDER BY rowid DESC LIMIT 1",
                                    (self.owner,)).fetchone()
                if recent and recent[0] in courses:
                    courses[recent[0]]["recent"] = True
            # A catalog read never starts a timer or exposes an attempt to other workspaces.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_plans'").fetchone():
                for cid, payload in db.execute(
                    "SELECT course_id,payload FROM review_plans WHERE owner=?", (self.owner,)
                ):
                    if json.loads(payload).get("current"):
                        courses[cid]["timed_attempt"] = True
            return list(courses.values())

    def course_change(self, course_id, revision, action, values):
        with self.write() as db:
            if action == "import_doubts":
                # Older notebooks stored the name and term only. Never mutate on GET.
                missing = db.execute(
                    "SELECT DISTINCT d.course,d.term FROM doubts d WHERE d.owner=? AND NOT EXISTS "
                    "(SELECT 1 FROM courses c WHERE c.owner=d.owner AND c.course=d.course "
                    "AND c.term=d.term) ORDER BY d.course,d.term", (self.owner,)
                ).fetchall()
                created = [(self.owner, uuid4().hex, r["course"], r["term"]) for r in missing]
                db.executemany("INSERT INTO courses(owner,id,course,term) VALUES(?,?,?,?)", created)
                return created[0][1] if created else ""
            if action == "create":
                db.execute(
                    "INSERT INTO courses(owner,id,course,term) VALUES(?,?,?,?) "
                    "ON CONFLICT(owner,course,term) DO NOTHING",
                    (self.owner, uuid4().hex, values["course"], values["term"]),
                )
                return db.execute(
                    "SELECT id FROM courses WHERE owner=? AND course=? AND term=?",
                    (self.owner, values["course"], values["term"]),
                ).fetchone()[0]

            scope = (self.owner, course_id)
            row = db.execute("SELECT * FROM courses WHERE owner=? AND id=?", scope).fetchone()
            if not row:
                raise LookupError
            if row["revision"] != revision:
                raise RevisionConflict("REVISION_CONFLICT")
            old = (self.owner, row["course"], row["term"])
            if row["archived"] and action in ("annotate", "link"):
                raise RevisionConflict("ARCHIVED")
            if action == "rename":
                new = (values["course"], values["term"])
                if new != old[1:] and db.execute(
                    "SELECT 1 FROM doubts WHERE owner=? AND course=? AND term=?", (self.owner, *new)
                ).fetchone():
                    raise RevisionConflict("COURSE_EXISTS")
                db.execute("UPDATE courses SET course=?,term=? WHERE owner=? AND id=?", (*new, *scope))
                db.execute("UPDATE doubts SET course=?,term=?,revision=revision+1 "
                           "WHERE owner=? AND course=? AND term=?", (*new, *old))
            elif action in ("archive", "restore"):
                if action == "archive":
                    # A hidden running task cannot be paused or submitted.
                    saved = db.execute("SELECT payload FROM review_plans WHERE owner=? AND course_id=?",
                                       scope).fetchone()
                    if saved and json.loads(saved[0]).get("current"):
                        raise RevisionConflict("ACTIVE_DRILL")
                db.execute("UPDATE courses SET archived=? WHERE owner=? AND id=?",
                           (action == "archive", *scope))
            elif action in ("link", "annotate"):
                doubt_id = values["doubt_id"]
                if action == "annotate":
                    doubt_id = uuid4().hex
                    db.execute(
                        "INSERT INTO doubts VALUES(?,?,?,?,?,?,0,1,?)",
                        (self.owner, doubt_id, row["course"], row["term"], "",
                         values["question"], time.time_ns() // 1_000_000),
                    )
                elif doubt_id and not db.execute(
                    "SELECT 1 FROM doubts WHERE owner=? AND course=? AND term=? AND id=?",
                    (*old, values["doubt_id"]),
                ).fetchone():
                    raise LookupError
                db.execute("INSERT INTO citations VALUES(?,?,?,?,?,?,?,?)",
                           (self.owner, uuid4().hex, course_id, values["kb"], values["filename"],
                            values["page"], values["digest"], doubt_id))
            elif action == "unlink":
                if not db.execute("DELETE FROM citations WHERE owner=? AND course_id=? AND id=?",
                                  (*scope, values["link_id"])).rowcount:
                    raise LookupError
            else:
                raise ValueError("Unknown course action")
            db.execute("UPDATE courses SET revision=revision+1 WHERE owner=? AND id=?", scope)
            return course_id

    def list_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        with closing(self._connect("ro")) as conn:
            conn.execute("BEGIN")
            rows = [
                dict(row) for row in conn.execute(
                    "SELECT id,course,term,source,question,resolved,revision,created_ms "
                    "FROM doubts WHERE owner=? ORDER BY created_ms DESC, rowid DESC",
                    (self.owner,),
                )
            ]
            if rows and conn.execute("SELECT 1 FROM sqlite_master WHERE name='citations'").fetchone():
                indexed = {row["id"]: row for row in rows}
                for link in conn.execute(
                    "SELECT id,doubt_id,kb,filename,page,digest FROM citations "
                    "WHERE owner=? AND doubt_id<>''", (self.owner,)
                ):
                    if link["doubt_id"] in indexed:
                        indexed[link["doubt_id"]].setdefault("links", []).append(dict(link))
            return rows

    def save(self, request_id: str, fields: dict, record_id: str | None = None) -> str:
        """Initialize on first mutation only. Never store answer text in receipts."""
        digest = sha256(json.dumps([record_id, fields], sort_keys=True).encode()).hexdigest()
        with self.write() as conn:
            old = conn.execute(
                "SELECT digest,record_id FROM receipts WHERE owner=? AND request_id=?",
                (self.owner, request_id),
            ).fetchone()
            if old:
                if digest != old["digest"]:
                    raise RevisionConflict("ID_REUSED")
                return old["record_id"]

            if record_id is None:
                record_id = uuid4().hex
                conn.execute("INSERT OR IGNORE INTO courses(owner,id,course,term) VALUES(?,?,?,?)",
                             (self.owner, uuid4().hex, fields["course"], fields["term"]))
                if conn.execute("SELECT 1 FROM courses WHERE owner=? AND course=? AND term=? AND archived=1",
                                (self.owner, fields["course"], fields["term"])).fetchone():
                    raise RevisionConflict("ARCHIVED")
                conn.execute(
                    "INSERT INTO doubts VALUES(?,?,?,?,?,?,0,1,?)",
                    (self.owner, record_id, fields["course"], fields["term"],
                     fields["source"], fields["question"], time.time_ns() // 1_000_000),
                )
            else:
                args = (self.owner, record_id, fields["base_revision"])
                if fields["action"] == "delete":
                    conn.execute("UPDATE courses SET revision=revision+1 WHERE owner=? AND id IN "
                                 "(SELECT course_id FROM citations WHERE owner=? AND doubt_id=?)",
                                 (self.owner, self.owner, record_id))
                    conn.execute("DELETE FROM citations WHERE owner=? AND doubt_id=?", args[:2])
                    result = conn.execute(
                        "DELETE FROM doubts WHERE owner=? AND id=? AND revision=?", args
                    )
                else:
                    result = conn.execute(
                        "UPDATE doubts SET resolved=?, revision=revision+1 "
                        "WHERE owner=? AND id=? AND revision=?",
                        (fields["action"] == "resolve", *args),
                    )
                if not result.rowcount:
                    if not conn.execute(
                        "SELECT 1 FROM doubts WHERE owner=? AND id=?", args[:2]
                    ).fetchone():
                        raise LookupError
                    raise RevisionConflict("REVISION_CONFLICT")

            conn.execute("INSERT INTO receipts VALUES(?,?,?,?)",
                         (self.owner, request_id, digest, record_id))
            return record_id
