"""Owner-scoped learning receipts. Never persist student code or native transcripts."""
import json
import os
import re
from time import time_ns
from uuid import uuid4

from . import team, training, live_study, lesson_agents

TITLES = dict(solve="解题", code="编程", teacher="讲解", practice="自测", research="研究")


def save(db, owner, courses, data, now):
    receipt = uuid4().hex
    data["receipt"] = receipt
    refs = [{k: s[k] for k in ("course_id", "filename", "page", "digest", "ref")}
            for s in data["sources"]]
    plans = {r["course_id"]: r for r in data["plan"]}
    goals = team.exposed_goals(data)
    summary = {}
    for b in data["branches"]:
        role = b["role"]
        if b["status"] == "missing":
            summary[role] = "待补充条件"
        elif role == "solve":
            values = re.findall(r" = (-?\d+(?:\.\d+)?)(?=。| 焦耳)", b["text"])
            summary[role] = "复算结果 " + "、".join(values) if values else "需复查"
        elif role == "code":
            summary[role] = "核对异或与乘方" if "异或" in b["text"] else "静态检查建议待核对"
        else:
            summary[role] = f"{len(refs)} 段课程依据"
    native = {}
    for b in data["branches"]:
        if b.get("verified") and b.get("native") and b["status"] == "done":
            role = b["role"]
            native[role] = {"solve": "数值已交叉核对", "research": "引用编号与课程依据匹配，论证待核对",
                            "code": "问题类型与代码行号一致，未执行代码"}[role]
    payload = dict(revisions={c["id"]: c["revision"] for c in courses}, refs=refs,
                   summary=summary, native=native, goals=goals, mode=data["coordination"]["mode"],
                   actions={r["course_id"]: dict(focus=r["focus"], goal=r["goal"],
                            title=r["action"], minutes=plans.get(r["course_id"], {}).get("minutes", 0))
                            for r in data["memory"]})
    from .recall import attach
    attach(payload,courses,data)
    db.execute("DELETE FROM team_runs WHERE owner=? AND at<?", (owner, now - 90*training.DAY))
    db.execute("INSERT INTO team_runs VALUES(?,?,?,?,?)",
               (owner, receipt, courses[0]["id"], now, json.dumps(payload)))


def _valid(db, owner, row, checked=None):
    # Share successful file checks only inside one history read. Each citation
    # still has its owner, course, page, file name and digest checked in SQL.
    if checked is None:
        checked = {}
    for cid, revision in row["revisions"].items():
        found = db.execute("SELECT revision FROM courses WHERE owner=? AND id=? AND archived=0",
                           (owner, cid)).fetchone()
        if not found or found[0] != revision:
            return False
        refs = [s for s in row["refs"] if s["course_id"] == cid]
        verified = checked.setdefault((owner, cid), set())
        if any(not live_study._valid_ref(db, (owner, cid), ref, verified) for ref in refs):
            return False
    return True


def recent(db, owner, cid, now, limit=6):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='team_runs'").fetchone():
        return []
    result = []
    checked = {}
    from .recall import brief
    for receipt, at, raw in db.execute(
        "SELECT id,at,payload FROM team_runs WHERE owner=? AND at BETWEEN ? AND ? "
        "AND EXISTS (SELECT 1 FROM json_each(payload,'$.actions') WHERE key=?) "
        "ORDER BY at DESC,rowid DESC LIMIT 24", (owner, now - 90*training.DAY, now, cid)
    ):
        row = json.loads(raw)
        if not _valid(db, owner, row, checked):
            continue
        entry=row.get("recall",{}).get(cid,{})
        result.append(dict(at=at, receipt=receipt, cards=brief(row),
                           recall_at=entry.get("at",0), recall_state=entry.get("state"), recall_ref=entry.get("ref"),
                           mode=row["mode"], summary=row["summary"], native=row["native"],
                           **row["actions"][cid]))
        if len(result) == limit:
            break
    return result


def history(store, cid):
    with store.read() as db:
        team._guard_independent(db, store.owner)
        team._guard(db, store.owner, cid)
        return recent(db, store.owner, cid, time_ns()//1000000)


def complete(store, token, capability, content):
    uid, _, role = token.partition(".")
    if (role not in team.ROUTES or (team.ROUTES[role] or "chat") != capability
            or not isinstance(content, str) or not content.strip()):
        return False
    now = time_ns()//1000000
    with store.write() as db:
        record = db.execute("SELECT at,payload FROM team_runs WHERE owner=? AND id=?",
                            (store.owner, uid)).fetchone()
        if not record or not 0 <= now - record[0] <= training.DAY:
            return False
        row = json.loads(record[1])
        if role not in row["summary"] or role in row["native"] or not _valid(db, store.owner, row):
            return False
        team._guard_independent(db, store.owner)
        for cid in row["revisions"]:
            team._guard(db, store.owner, cid)
        note = "已返回，待核对"
        # Save only the comparison, never copy arbitrary assistant prose or code.
        if role == "solve":
            values = re.findall(r"(?:结果为|答案为|=)\s*(-?\d+(?:\.\d+)?)(?![\d.])", content[:8000])
            expected = row["summary"][role]
            if values and len(content) <= 8000 and expected == "复算结果 " + "、".join(values):
                note = "数值与本地复算一致 " + "、".join(values)
        elif role == "code" and "异或" in content and "异或" in row["summary"][role]:
            note = "已返回异或检查建议"
        elif role == "research":
            count = len(set(re.findall(r"\[\[CIT-\d+-\d+\]\]", content[:8000])))
            note = f"已返回，含 {count} 个引用标记，待核对原文"
        row["native"][role] = note
        db.execute("UPDATE team_runs SET payload=? WHERE owner=? AND id=?",
                   (json.dumps(row), store.owner, uid))
        db.executemany("INSERT INTO team_exposures VALUES(?,?,?) ON CONFLICT(owner,goal) "
                       "DO UPDATE SET exposed_at=max(exposed_at,excluded.exposed_at)",
                       [(store.owner, goal, now) for goal in row["goals"]])
        return True


def file_completed_turn(token, capability, content):
    from deeptutor.multi_user.campus import campus
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.workspace.context import current_workspace_id
    from .store import DoubtStore

    if campus() or os.getenv("DEEPTUTOR_CN_STUDY") != "1":
        return False
    user = get_current_user()
    user.check_session()
    store = DoubtStore(get_path_service().get_user_root(), user.id, user.generation, current_workspace_id())
    return complete(store, token, capability, content)
