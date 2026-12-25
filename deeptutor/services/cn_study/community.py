"""Shared, login-only study group. Never join private workspaces or expose account keys."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Literal


def local_origin() -> str:
    origin = os.getenv("DEEPTUTOR_CN_COMMUNITY_ORIGIN", "")
    if os.getenv("DEEPTUTOR_CN_STUDY") == "1" and re.fullmatch(r"http://127[.]0[.]0[.]1:[0-9]{4,5}", origin):
        return origin
    return ""


class CommunityError(Exception):
    def __init__(self, status: int):
        self.status = status
        super().__init__(str(status))


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    op: Literal["profile", "publish", "edit", "remove", "reply", "accept", "helpful",
                "save", "follow", "block", "seen", "report", "moderate"]
    target: str = Field(default="", max_length=32)
    parent: str = Field(default="", max_length=32)
    kind: Literal["question", "note", "experience"] = "question"
    title: str = Field(default="", max_length=90)
    body: str = Field(default="", max_length=24000)
    course: str = Field(default="", max_length=40)
    tags: str = Field(default="", max_length=60)
    nickname: str = Field(default="", max_length=24)
    major: str = Field(default="", max_length=40)
    bio: str = Field(default="", max_length=180)
    interests: str = Field(default="", max_length=70)
    revision: int = Field(default=0, ge=0, strict=True)
    enabled: bool = Field(default=False, strict=True)
    confirm: bool = Field(default=False, strict=True)
    nonce: str = Field(default="", max_length=36)

    @model_validator(mode="after")
    def validate_action(self):
        if self.op == "profile" and (not self.nickname or "@" in self.nickname):
            raise ValueError("nickname")
        if self.op in ("publish", "edit") and not (self.title and self.body and self.confirm):
            raise ValueError("public preview")
        if self.op in ("publish", "reply") and not re.fullmatch("[0-9a-f-]{32,36}", self.nonce):
            raise ValueError("missing submission identifier")
        if self.op == "reply" and not 1 <= len(self.body) <= 3000:
            raise ValueError("reply")
        if self.op == "report" and not 1 <= len(self.body) <= 300:
            raise ValueError("reason")
        if re.search(r"data:(?:image|application)/|asset://|file://|!\[[^\n]*?\]\(", self.body, re.I):
            raise ValueError("attachments are not public")
        return self


SCHEMA = """
CREATE TABLE IF NOT EXISTS members(
 id TEXT PRIMARY KEY, account TEXT UNIQUE NOT NULL, nickname TEXT UNIQUE COLLATE NOCASE,
 major TEXT DEFAULT '', bio TEXT DEFAULT '', interests TEXT DEFAULT '', revision INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS entries(
 id TEXT PRIMARY KEY, author TEXT NOT NULL, kind TEXT NOT NULL, title TEXT, body TEXT,
 course TEXT, tags TEXT, thread TEXT, parent TEXT, accepted TEXT, created INTEGER,
 revision INTEGER DEFAULT 1, nonce TEXT, removed INTEGER DEFAULT 0, UNIQUE(author,nonce));
CREATE INDEX IF NOT EXISTS timeline ON entries(thread,removed,created DESC);
CREATE INDEX IF NOT EXISTS author_posts ON entries(author,removed,created DESC);
CREATE TABLE IF NOT EXISTS marks(
 actor TEXT, what TEXT, target TEXT, PRIMARY KEY(actor, what, target));
CREATE INDEX IF NOT EXISTS popularity ON marks(target,what);
CREATE TABLE IF NOT EXISTS notices(
 id INTEGER PRIMARY KEY, recipient TEXT, actor TEXT, event TEXT, thread TEXT, item TEXT,
 created INTEGER, seen INTEGER DEFAULT 0, UNIQUE(recipient,actor,event,item));
CREATE INDEX IF NOT EXISTS inbox ON notices(recipient,seen,created);
CREATE TABLE IF NOT EXISTS flags(
 id TEXT PRIMARY KEY, actor TEXT, target TEXT, reason TEXT, created INTEGER,
 resolved INTEGER DEFAULT 0, UNIQUE(actor,target));
"""
PAGE = 12


def check(ok, status=404):
    if not ok:
        raise CommunityError(status)


class Community:
    """One shared service, private bookmarks, bidirectional blocks. All writes are serialized."""

    def __init__(self, root: Path, account: str, admin=False):
        self.path = root / "cn-community.sqlite3"
        self.account = account
        self.admin = admin

    @contextmanager
    def transaction(self, write=False):
        check(not self.path.is_symlink(), 503)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=6)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            member = db.execute("SELECT id FROM members WHERE account=?", (self.account,)).fetchone()
            if not member:
                uid = uuid4().hex
                db.execute("INSERT OR IGNORE INTO members(id,account,nickname) VALUES(?,?,?)",
                           (uid, self.account, "同学" + uid[:10]))
                db.commit()
                member = db.execute("SELECT id FROM members WHERE account=?", (self.account,)).fetchone()
            check(member, 409)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield Session(db, member[0], self.admin)


class Session:
    def __init__(self, db, me, admin):
        self.db, self.me, self.admin = db, me, admin
        self.now = int(time.time() * 1000)
        self.blocked = {r[0] for r in db.execute(
            """SELECT CASE WHEN actor=? THEN target ELSE actor END FROM marks
               WHERE what='block' AND (actor=? OR target=?)""", (me, me, me))}
        db.create_function("visible", 1, lambda author: int(author not in self.blocked))
        self.people = {}

    def one(self, sql, *params):
        return self.db.execute(sql, params).fetchone()

    def marked(self, what, target):
        return bool(self.one("SELECT 1 FROM marks WHERE actor=? AND what=? AND target=?",
                             self.me, what, target))

    def person(self, uid):
        check(uid not in self.blocked)
        if uid not in self.people:
            row = self.one("SELECT id,nickname,major,bio,interests,revision FROM members WHERE id=?", uid)
            check(row)
            self.people[uid] = dict(row, following=self.marked("follow", uid))
        return self.people[uid]

    def entry(self, key, review=False):
        row = self.one("SELECT * FROM entries WHERE id=? AND removed=0", key)
        check(row and (review or row["author"] not in self.blocked))
        if row["thread"]:
            check(self.one("SELECT 1 FROM entries WHERE id=? AND removed=0 AND (visible(author) OR ?)",
                           row["thread"], review))
        return row

    def present(self, row, full=False):
        key = row["id"]
        result = {k: row[k] for k in ("id","kind","title","course","tags","created","revision")}
        result.update(author=self.person(row["author"]), body=row["body"] if full else row["body"][:145],
                      helpful=self.marked("helpful",key), saved=self.marked("save",key),
                      votes=self.one("SELECT count(*) FROM marks WHERE target=? AND what='helpful' AND visible(actor)", key)[0])
        if row["thread"]:
            parent = self.one("SELECT id,author FROM entries WHERE id=? AND removed=0 AND visible(author)", row["parent"])
            return dict(result, parent=row["parent"], reply_to=self.person(parent["author"])["nickname"] if parent else "")
        picked = self.one("SELECT id FROM entries WHERE id=? AND removed=0 AND visible(author)", row["accepted"])
        return dict(result, accepted=picked["id"] if picked else "",
                    replies=self.one("SELECT count(*) FROM entries WHERE thread=? AND removed=0 AND visible(author)", key)[0])

    def read(self, view="all", target="", kind="", q="", page=0):
        me = self.me
        notice_filter = """ FROM notices n LEFT JOIN entries p ON p.id=n.thread
           LEFT JOIN entries i ON i.id=n.item WHERE recipient=? AND visible(actor)
           AND (n.thread='' OR (p.removed=0 AND visible(p.author) AND i.removed=0 AND visible(i.author)))"""
        result = dict(me=self.person(me), admin=self.admin, page=page,
                      unread=self.one("SELECT count(*)" + notice_filter + " AND seen=0",me)[0],
                      posts=[], more=False)
        def rows(sql, *params, size=PAGE):
            items = self.db.execute(sql+" LIMIT ? OFFSET ?", (*params,size+1,page*size)).fetchall()
            result["more"] = len(items)>size
            return items[:size]

        if view == "notifications":
            events = rows("SELECT n.*,p.title" + notice_filter + " ORDER BY n.id DESC",me)
            result["events"] = [dict(id=r["id"], event=r["event"], author=self.person(r["actor"]),
                                     thread=r["thread"], title=r["title"], seen=bool(r["seen"]),created=r["created"]) for r in events]
        elif view == "moderation":
            check(self.admin,403)
            flags = rows("""SELECT f.id,f.target,f.reason,e.title,e.body,e.kind FROM flags f
                        JOIN entries e ON e.id=f.target WHERE f.resolved=0 AND e.removed=0 ORDER BY f.created""")
            result["flags"] = [dict(r) for r in flags]
        elif view == "blocks":
            result["blocks"]=[dict(r) for r in rows("""SELECT id,nickname FROM members JOIN marks
                ON members.id=marks.target WHERE actor=? AND what='block' ORDER BY nickname""",me)]
        elif view == "thread":
            post = self.entry(target)
            check(not post["thread"])
            result["post"] = self.present(post,True)
            result["posts"] = [self.present(r,True) for r in rows("""SELECT * FROM entries
                WHERE thread=? AND removed=0 AND visible(author) ORDER BY (id=?) DESC,created,id""",
                target,post["accepted"],size=30)]
        else:
            clauses = ["thread=''","removed=0","visible(author)"]
            values = []
            if view in ("profile","answers"):
                uid = target or me
                result["profile"] = self.person(uid)
                result["stats"] = dict(
                    posts=self.one("SELECT count(*) FROM entries WHERE author=? AND thread='' AND removed=0",uid)[0],
                    answers=self.one("""SELECT count(*) FROM entries e JOIN entries p ON e.thread=p.id
                        WHERE e.author=? AND e.kind='answer' AND e.removed=0 AND p.removed=0 AND visible(p.author)""",uid)[0],
                    followers=self.one("SELECT count(*) FROM marks WHERE target=? AND what='follow' AND visible(actor)",uid)[0])
                if view == "profile":
                    clauses.append("author=?")
                else:
                    clauses.append("id IN (SELECT thread FROM entries WHERE author=? AND kind='answer' AND removed=0)")
                values.append(uid)
            elif view in ("saved","following"):
                field = "id" if view=="saved" else "author"
                clauses.append(field+" IN (SELECT target FROM marks WHERE actor=? AND what=?)")
                values.extend([me,"save" if view=="saved" else "follow"])
            elif view == "waiting":
                clauses.extend(["kind='question'","NOT EXISTS (SELECT 1 FROM entries r WHERE r.thread=entries.id AND r.kind='answer' AND r.removed=0 AND visible(r.author))"])
            else:
                check(view=="all",422)
            if kind:
                clauses.append("kind=?")
                values.append(kind)
            if q.strip():
                clauses.append("instr(lower(title || ' ' || body || ' ' || course || ' ' || tags),lower(?))>0")
                values.append(q.strip())
            items = rows("SELECT * FROM entries WHERE "+" AND ".join(clauses)+" ORDER BY created DESC,id DESC",*values)
            result["posts"]=[self.present(r) for r in items]
        return result

    def notify(self, recipient, event, thread="", item=""):
        if recipient == self.me or recipient in self.blocked:
            return
        self.db.execute("""INSERT OR IGNORE INTO notices(recipient,actor,event,thread,item,created)
                          VALUES(?,?,?,?,?,?)""", (recipient,self.me,event,thread,item,self.now))

    def hide(self, row):
        key = row["id"]
        self.db.execute("UPDATE entries SET accepted='', revision=revision+1 WHERE accepted=?", (key,))
        # Retain only tombstones so a delayed retry never re-publishes withdrawn text.
        self.db.execute("""UPDATE entries SET removed=1,title='',body='',tags='',course='',accepted=''
                           WHERE id=? OR thread=?""",(key,key))
        for table, field in (("flags","target"),("notices","item"),("marks","target")):
            self.db.execute(f"DELETE FROM {table} WHERE {field} IN (SELECT id FROM entries WHERE id=? OR thread=?)",
                            (key,key))

    def write(self, a: Action):
        key, me, run = a.target, self.me, self.db.execute
        if a.op == "profile":
            check(run("""UPDATE members SET nickname=?,major=?,bio=?,interests=?,revision=revision+1
                          WHERE id=? AND revision=?""",
                      (a.nickname,a.major,a.bio,a.interests,me,a.revision)).rowcount,409)
            return {"id":me}
        if a.op == "seen":
            run("UPDATE notices SET seen=1 WHERE recipient=?", (me,))
            return {}
        if a.op == "moderate":
            check(self.admin,403)
            flag = self.one("SELECT target FROM flags WHERE id=? AND resolved=0", key)
            check(flag)
            if a.enabled:
                self.hide(self.entry(flag["target"], review=True))
            else:
                run("DELETE FROM flags WHERE id=?", (key,))
            return {}
        if a.op in ("publish","reply"):
            previous = self.one("SELECT id FROM entries WHERE author=? AND nonce=?",me,a.nonce)
            if previous:
                return dict(previous)
            check(self.one("SELECT count(*) FROM entries WHERE author=? AND created>?",me,self.now-60000)[0]<25,429)
            uid = uuid4().hex
            if a.op=="publish":
                run("""INSERT INTO entries(id,author,kind,title,body,course,tags,thread,parent,accepted,created,nonce)
                       VALUES(?,?,?,?,?,?,?,'','','',?,?)""",
                    (uid,me,a.kind,a.title,a.body,a.course,a.tags,self.now,a.nonce))
            else:
                post = self.entry(key)
                check(not post["thread"],422)
                kind = "comment"
                if a.parent:
                    parent = self.entry(a.parent)
                    check(parent["thread"]==key,422)
                    self.notify(parent["author"],"reply",key,uid)
                elif post["kind"]=="question" and post["author"]!=me:
                    kind = "answer"
                self.notify(post["author"],"reply",key,uid)
                run("""INSERT INTO entries(id,author,kind,title,body,course,tags,thread,parent,accepted,created,nonce)
                       VALUES(?,?,?,'',?,'','',?,?,'',?,?)""",
                    (uid,me,kind,a.body,key,a.parent,self.now,a.nonce))
            return {"id":uid}
        if a.op in ("block","follow"):
            check(key!=me,403)
            if a.op=="block":
                check(self.one("SELECT 1 FROM members WHERE id=?",key))
                if a.enabled:
                    run("""DELETE FROM marks WHERE what='follow'
                        AND ((actor=? AND target=?) OR (actor=? AND target=?))""",(me,key,key,me))
                    run("DELETE FROM notices WHERE (actor=? AND recipient=?) OR (actor=? AND recipient=?)",(me,key,key,me))
            else:
                self.person(key)
                if a.enabled:
                    self.notify(key,"follow",item=me)
        else:
            row = self.entry(key)
            if a.op in ("edit","remove","accept"):
                check(row["author"]==me,403)
                check(row["revision"]==a.revision,409)
                if a.op=="remove":
                    self.hide(row)
                elif a.op=="edit":
                    check(not row["thread"],422)
                    run("""UPDATE entries SET title=?,body=?,course=?,tags=?,revision=revision+1 WHERE id=?""",
                        (a.title,a.body,a.course,a.tags,key))
                else:
                    check(row["kind"]=="question",422)
                    answer=self.entry(a.parent)
                    check(answer["thread"]==key and answer["kind"]=="answer" and answer["author"]!=me,422)
                    if row["accepted"] != a.parent or not a.enabled:
                        run("DELETE FROM notices WHERE event='accept' AND thread=?", (key,))
                    if a.enabled:
                        self.notify(answer["author"],"accept",key,a.parent)
                    else:
                        check(row["accepted"]==a.parent,409)
                    run("UPDATE entries SET accepted=?,revision=revision+1 WHERE id=?",(a.parent if a.enabled else "",key))
                return {"id":key}
            if a.op=="save":
                check(not row["thread"],422)
            else:
                check(row["author"]!=me,403)
                if a.op=="report":
                    run("INSERT OR IGNORE INTO flags(id,actor,target,reason,created) VALUES(?,?,?,?,?)",
                        (uuid4().hex,me,key,a.body,self.now))
                    return {}
                check(a.op=="helpful",422)
                if a.enabled:
                    self.notify(row["author"],"helpful",row["thread"] or key,key)
        if a.enabled:
            run("INSERT OR IGNORE INTO marks(actor,what,target) VALUES(?,?,?)",(me,a.op,key))
        else:
            run("DELETE FROM marks WHERE actor=? AND what=? AND target=?",(me,a.op,key))
            if a.op == "follow":
                run("DELETE FROM notices WHERE actor=? AND recipient=? AND event='follow'",(me,key))
            if a.op == "helpful":
                run("DELETE FROM notices WHERE actor=? AND item=? AND event='helpful'",(me,key))
        return {"id":key}
