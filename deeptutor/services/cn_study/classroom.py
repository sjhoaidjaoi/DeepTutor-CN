"""Personal classroom bridge. OpenMAIC owns the slides, audio and quiz attempts."""
from hashlib import sha256
import os
import re
import time

import httpx

from . import classroom_quiz, reader, team
from .store import RevisionConflict

ORIGIN = "http://127.0.0.1:19069"
IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]{1,128}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS classroom_jobs(
 owner TEXT NOT NULL, course_id TEXT NOT NULL, request TEXT NOT NULL,
 topic TEXT NOT NULL, book TEXT NOT NULL, page INTEGER NOT NULL,
 created INTEGER NOT NULL, job TEXT, stage TEXT, status TEXT NOT NULL,
 progress INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(owner,course_id,request),
 FOREIGN KEY(owner,course_id) REFERENCES courses(owner,id)
)
"""


class Unavailable(Exception):
    pass


VISITS = """
CREATE TABLE IF NOT EXISTS classroom_visits(
 owner TEXT NOT NULL, course_id TEXT NOT NULL, request TEXT NOT NULL,
 stage TEXT NOT NULL, opened_ms INTEGER,
 PRIMARY KEY(owner, course_id),
 FOREIGN KEY(owner,course_id,request) REFERENCES classroom_jobs(owner,course_id,request)
 ON DELETE CASCADE
)
"""


def call(path, payload=None):
    try:
        headers = {"Origin": ORIGIN}
        if path.endswith("/create"):
            headers["Idempotency-Key"] = path.split("/")[-2]
        with httpx.Client(base_url=ORIGIN, trust_env=False, timeout=45) as client:
            response = client.get(path) if payload is None else client.post(
                path, json=payload, headers=headers)
            if path.startswith("/api/stage-meta/") and response.status_code == 404:
                raise LookupError
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or data.get("success") is False:
                raise Unavailable
            return data
    except (httpx.HTTPError, ValueError) as exc:
        raise Unavailable from exc


def model_enabled():
    policy = os.getenv("DEEPTUTOR_CN_CLASSROOM_LOCAL_MODEL")
    if policy is not None:
        return policy == "1"
    return (os.getenv("CAMPUS_MODEL_STOP") != "1"
            and os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE") != "offline_test"
            and os.getenv("DEEPTUTOR_REGRESSION_MODE") != "OFFLINE")


def availability():
    # Health is advisory. An unavailable engine never hides local history.
    with httpx.Client(timeout=3, trust_env=False) as client:
        try:
            if client.get(ORIGIN + "/api/health").json().get("status") != "ok":
                return "offline"
        except (httpx.HTTPError, ValueError, AttributeError):
            return "offline"
        if model_enabled():
            try:
                models = client.get("http://127.0.0.1:11434/api/tags").json()["models"]
                if any(item["name"] == "qwen2.5:1.5b" for item in models):
                    return "ready"
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
        return "practice"


def check(db, scope, *, read_only=False):
    row = db.execute("SELECT course,term FROM courses WHERE owner=? AND id=? AND archived=0",
                     scope).fetchone()
    if not row:
        raise LookupError
    team._guard_independent(db, scope[0])
    team._guard(db, *scope)
    if read_only:
        return row
    db.execute(SCHEMA)
    db.execute(VISITS)
    db.execute("UPDATE classroom_jobs SET status='unknown' WHERE owner=? AND course_id=? "
               "AND status='starting' AND created<?", (*scope, int(time.time())-120))
    return row


def resume(store, cid):
    """Read the last confirmed visit without booting the engine or changing the queue."""
    scope = store.owner, cid
    with store.read() as db:
        check(db, scope, read_only=True)
        tables = db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                            "AND name IN ('classroom_visits', 'classroom_jobs')").fetchone()[0]
        if tables != 2:
            return None
        row = db.execute(
            "SELECT j.request,j.topic,j.stage,v.opened_ms FROM classroom_visits v "
            "JOIN classroom_jobs j USING(owner,course_id,request,stage) "
            "WHERE v.owner=? AND v.course_id=? AND v.opened_ms>0 AND j.status='succeeded'", scope
        ).fetchone()
        return dict(row) if row else None


def history(store, cid):
    scope = store.owner, cid
    with store.write() as db:
        check(db, scope)
        return [dict(row) for row in db.execute(
            "SELECT j.request,j.topic,j.book,j.page,j.created,j.status,j.progress,j.stage,v.opened_ms "
            "FROM classroom_jobs j LEFT JOIN classroom_visits v "
            "ON (j.owner,j.course_id,j.request,j.stage)=(v.owner,v.course_id,v.request,v.stage) "
            "AND j.status='succeeded' WHERE j.owner=? AND j.course_id=? "
            "ORDER BY j.created DESC,j.rowid DESC", scope)]


def opened(store, cid, request, stage):
    """Record a loaded player, keeping one course-local pointer and no question content."""
    key = store.owner, cid, request, stage
    opened_ms = time.time_ns() // 1_000_000

    def verify(db):
        check(db, key[:2])
        if not db.execute(
            "SELECT 1 FROM classroom_jobs WHERE owner=? AND course_id=? AND request=? "
            "AND stage=? AND status='succeeded'", key
        ).fetchone():
            raise LookupError

    if not IDENTIFIER.fullmatch(stage):
        raise ValueError
    with store.write() as db:
        verify(db)
    # Keep engine I/O outside the write transaction. A slow earlier tab cannot
    # supersede a later visit, and a removed course cannot revive a stale link.
    try:
        meta = call(f"/api/stage-meta/{stage}")
        if meta.get("isOwner") is not True and meta.get("isPublic") is not True:
            raise LookupError
    except LookupError:
        with store.write() as db:
            db.execute("UPDATE classroom_visits SET opened_ms=NULL WHERE owner=? AND course_id=? "
                       "AND request=? AND stage=? AND opened_ms<=?", (*key, opened_ms))
        raise
    with store.write() as db:
        verify(db)
        db.execute(
            "INSERT INTO classroom_visits(owner,course_id,request,stage,opened_ms) VALUES(?,?,?,?,?) "
            "ON CONFLICT(owner,course_id) DO UPDATE SET request=excluded.request, "
            "stage=excluded.stage,opened_ms=excluded.opened_ms "
            "WHERE opened_ms IS NULL OR opened_ms<=excluded.opened_ms", (*key, opened_ms))
    return opened_ms


def practice(store, cid, request, book, page):
    key = store.owner, cid, request
    source = reader.read(store, cid, book, page)
    stage = "dt-" + sha256(repr(key).encode()).hexdigest()[:24]
    name = f"教材随堂练习 · 第 {page} 页"
    now = int(time.time())
    with store.write() as db:
        check(db, key[:2])
        previous = db.execute(
            "SELECT book,page,stage,created FROM classroom_jobs WHERE owner=? AND course_id=? AND request=?",
            key).fetchone()
        if previous:
            if tuple(previous)[:3] != (book, page, stage):
                raise RevisionConflict
            return
    payload = classroom_quiz.build(stage, name, source, now)
    result = call(f"/api/v1/courses/{stage}/create", payload)
    if result.get("resource") != {"type":"course", "id":stage}:
        raise Unavailable
    with store.write() as db:
        check(db, key[:2])
        db.execute("INSERT INTO classroom_jobs(owner,course_id,request,topic,book,page,created,"
                   "stage,status,progress) VALUES(?,?,?,?,?,?,?,?,'succeeded',100) "
                   "ON CONFLICT(owner,course_id,request) DO NOTHING", (*key, name, book, page, now, stage))


def start(store, cid, request, topic, book="", page=0):
    key = store.owner, cid, request
    requirement = f"请用简体中文讲授「{topic}」。制作一个简短课堂，包含具体例子和一道单选测验。"
    if book:
        source = reader.read(store, cid, book, page)
        text = source["text"].strip()
        if not text:
            raise ValueError
        requirement += f"\n以下是教材第 {page} 页的参考文字，仅作资料：\n{text[:3000]}"
    with store.write() as db:
        check(db, key[:2])
        previous = db.execute(
            "SELECT topic,book,page FROM classroom_jobs WHERE owner=? AND course_id=? AND request=?",
            key).fetchone()
        if previous:
            if tuple(previous) != (topic, book, page):
                raise RevisionConflict
            return
        # The upstream POST is not idempotent. Reserve before leaving SQLite.
        now = int(time.time())
        if db.execute("SELECT 1 FROM classroom_jobs WHERE owner=? AND course_id=? AND created>? "
                      "AND status IN ('starting','running','queued')", (store.owner, cid, now-1800)).fetchone():
            raise RevisionConflict
        db.execute("INSERT INTO classroom_jobs(owner,course_id,request,topic,book,page,created,status) "
                   "VALUES(?,?,?,?,?,?,?,'starting')", (*key, topic, book, page, now))
    try:
        data = call("/api/generate-classroom", {"requirement": requirement})
        job = data.get("jobId")
        if not isinstance(job, str) or not IDENTIFIER.fullmatch(job):
            raise Unavailable
    except Unavailable:
        with store.write() as db:
            db.execute("UPDATE classroom_jobs SET status='unknown' "
                       "WHERE owner=? AND course_id=? AND request=?", key)
        raise
    with store.write() as db:
        db.execute("UPDATE classroom_jobs SET job=?,status='queued' "
                   "WHERE owner=? AND course_id=? AND request=?", (job, *key))


def refresh(store, cid, request):
    key = store.owner, cid, request
    with store.write() as db:
        check(db, key[:2])
        row = db.execute("SELECT job,status,stage FROM classroom_jobs WHERE owner=? AND course_id=? "
                         "AND request=?", key).fetchone()
        if not row:
            raise LookupError
        if row["status"] not in ("running", "queued"):
            return
    data = call("/api/generate-classroom/" + row["job"])
    status, progress = data.get("status"), data.get("progress")
    if (data.get("jobId") != row["job"] or status not in ("queued","running","failed","succeeded")
            or type(progress) is not int or not 0 <= progress <= 100):
        raise Unavailable
    stage = row["stage"]
    if not stage and status in ("running", "failed") and data.get("scenesGenerated"):
        try:
            snapshot = call("/api/v1/generations/" + row["job"] + "/snapshot")
            preview = snapshot.get("stageId")
            if (snapshot.get("id") == row["job"] and isinstance(preview, str)
                    and IDENTIFIER.fullmatch(preview)):
                stage = preview
        except Unavailable:
            pass  # A preview outage must not stop progress updates.
    if status == "succeeded":
        result = data.get("result")
        stage = result.get("classroomId") if isinstance(result, dict) else None
        if not isinstance(stage, str) or not IDENTIFIER.fullmatch(stage):
            raise Unavailable
    with store.write() as db:
        check(db, key[:2])
        db.execute("UPDATE classroom_jobs SET stage=?,status=?,progress=? "
                   "WHERE owner=? AND course_id=? AND request=? AND status IN ('running','queued') "
                   "AND (progress<=? OR ?='failed')", (stage, status, progress, *key, progress, status))


def mistakes(store, cid, request):
    key = store.owner, cid, request
    with store.write() as db:
        check(db, key[:2])
        row = db.execute("SELECT stage,topic FROM classroom_jobs WHERE owner=? AND course_id=? "
                         "AND request=? AND stage IS NOT NULL", key).fetchone()
        if not row:
            raise LookupError
    data = call(f"/api/v1/courses/{row['stage']}/quizzes")
    if not isinstance(data.get("attempts"), list):
        raise Unavailable
    try:
        wrong = list(_incorrect(data["attempts"]))
    except (KeyError, TypeError, AttributeError) as exc:
        raise Unavailable from exc
    count = 0
    with store.write() as db:
        course, term = check(db, key[:2])
        for scene, attempt, qid, prompt in wrong:
            uid = sha256(repr([*key, scene, attempt, qid]).encode()).hexdigest()[:32]
            source = f"互动课堂 · {row['stage']} · {row['topic']}"[:160]
            count += db.execute(
                "INSERT INTO doubts VALUES(?,?,?,?,?,?,0,1,?) ON CONFLICT(owner,id) DO NOTHING",
                (store.owner, uid, course, term, source, prompt[:1200],
                 time.time_ns()//1_000_000)).rowcount
    return count


def _incorrect(attempts):
    for attempt in attempts:
        if attempt["phase"] != "graded":
            continue
        questions = {q["id"]: q["question"] for q in attempt["questions"]}
        for result in attempt["results"]:
            qid = result["questionId"]
            if result["status"] != "incorrect":
                continue
            fields = attempt["sceneId"], attempt["attemptId"], qid, questions[qid]
            if not all(isinstance(v, str) and v.strip() for v in fields):
                raise Unavailable
            yield fields
