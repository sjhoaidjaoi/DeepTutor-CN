"""Course-owned checkpoints. Never hold a SQLite writer while waiting on a model."""
import asyncio
import json
from time import time_ns
from uuid import uuid4

from . import course_files, evidence, lesson_agents as agents, sources
from .execution import digest
from . import coach, open_practice, progressive
from .agent_runtime import collaborate
from .store import RevisionConflict

CLOSED = {"done", "cancelled", "missing", "clarify"}
TTL = 150000


def _current(db, scope):
    if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0",scope).fetchone():
        raise LookupError
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='course_lessons'").fetchone():
        return None
    row = db.execute("SELECT payload FROM course_lessons WHERE owner=? AND course_id=? ORDER BY rowid DESC LIMIT 1",
                     scope).fetchone()
    return json.loads(row[0]) if row else None


def _active(db,scope):
    return any(r["status"]=="open" for r in evidence.Journal(db,scope).index.values())


def _valid(db,scope,task):
    refs = task.get("sources", [task["source"]] if "source" in task else [])
    checked = set()
    return all(_valid_ref(db,scope,src,checked) for src in [*refs,*task.get("parent_refs",[])])


def _valid_ref(db,scope,src,checked):
    row = db.execute("SELECT * FROM citations WHERE owner=? AND course_id=? AND id=? AND digest=?",
                     (*scope,src["ref"],src["digest"])).fetchone()
    if not row or row["page"] != src["page"] or row["filename"] != src["filename"]:
        return False
    try:
        key = row["kb"], row["filename"], row["digest"]
        if key not in checked:
            sources.validate_citation(row)
            checked.add(key)
    except (LookupError,ValueError,OSError):
        return False
    return True


def _view(db,scope,t):
    if not t:
        return None
    view = {key:t[key] for key in ("id","revision","state","log","minutes")}
    if t["state"] == "cancelled":
        return view
    if _active(db,scope):
        return dict(view,state="masked")
    if not _valid(db,scope,t):
        return dict(view,state="revoked")
    view.update(question=t["question"], fallback=t.get("fallback",False))
    view.update(mission=t.get("mission"))
    if t["state"]!="running":
        view["profile"]=coach.profile(db,scope,time_ns()//1000000)
        if t["state"]=="answer":
            view["profile"]["weak"]=[]
    if t["state"]=="clarify":
        view["conflicts"]=[{k:s[k] for k in ("ref","filename","page","quote")} for s in t["sources"]]
    if t["state"] == "running":
        view["busy"] = t.get("until",0) > time_ns()//1000000
    if t["state"] in ("ready","done"):
        src = t["source"]
        view.update({k:src[k] for k in ("ref","filename","page","quote","score")})
        view.update(route=t.get("route"),reason=t.get("reason"),model=t.get("model",False),vector=t.get("vector",False),
                    lesson=t.get("lesson"), goal=t.get("goal"),focus=t.get("focus"),
                    plan=t["plan"], intent=t["intent"], steps=t.get("steps",[]),
                    pitfall=t.get("pitfall"), previous_question=t.get("previous_question"),
                    mode=t.get("mode","概念辨析"), turns=t.get("turns",[]),
                    sources=[{k:s[k] for k in ("ref","filename","page","quote","score","section") if k in s}
                             for s in t.get("sources",[src])])
    if t["state"] in ("answer","done") and t.get("exercise"):
        view["prompt"]=t["exercise"]["prompt"]
        if t["exercise"].get("subjective"):
            view.update(subjective=True,helped=t.get("helped",False),busy=t.get("until",0)>time_ns()//1000000)
            if t.get("helped"):
                view["hint"]=t["exercise"]["labels"][0]
        if t["state"]=="done":
            view.update(feedback=t["feedback"],correct=t["correct"])
        return view
    if t["state"] in ("answer","done"):
        view["blank"] = t["blank"]
    if t["state"] == "done":
        view.update(answer=t["term"],correct=t["correct"])
    return view


def latest(store,course):
    scope = store.owner,course
    with store.read() as db:
        return _view(db,scope,_current(db,scope))


def _save(db,scope,t):
    db.execute("INSERT INTO course_lessons VALUES(?,?,?,?,?,?) ON CONFLICT(owner,course_id,id) "
               "DO UPDATE SET payload=excluded.payload,goal=excluded.goal,exposed_at=excluded.exposed_at",
               (*scope,t["id"],t.get("goal",""),t.get("exposed"),json.dumps(t,ensure_ascii=False)))


def _finish(db,scope,t,cmd,verified=None):
    t["revision"] += 1
    t.pop("until",None)
    t.pop("claim",None)
    early=(verified is not None and t["state"]=="running" and t.get("model") and
           not t["mission"]["first"] and t["log"][-1]["role"]=="validator")
    if early or t["state"] in ("ready","done") or (t["state"]=="answer" and t.get("exercise")):
        t["exposed"] = time_ns()//1000000
        # Starting a delayed open exercise and showing recent conclusions are
        # both fresh exposures, never independent attempts.
        t["objectives"] = sorted(set(agents.exposures(t)) | set(t.get("visible_topics",[])))
    _save(db,scope,t)
    db.execute("INSERT INTO lesson_commands VALUES(?,?,?,?,?)",
               (*scope,cmd["request_id"],t["id"],digest(cmd)))
    view=_view(db,scope,t)
    # Release only an accepted model answer with an exposure recorded in the same commit.
    if early and view["state"]=="running":
        verified.extend([t["lesson"],*[s["text"] for s in t.get("steps",[])]])
    return view


def _local(t,role,work):
    # No network or model calls in this short, atomic feedback transition.
    async def run():
        return work()
    return asyncio.run(collaborate(role,"short_answer_"+role,run,task_id=t["id"]))


def _complete(t,feedback):
    level=feedback["level"]
    t.pop("grading_digest",None)
    t.update(state="done",feedback=feedback,correct=None if level=="review" else level=="pass",
             plan=_local(t,"planner",lambda:open_practice.plan(t,feedback)))
    t.setdefault("outcomes",[]).append(level)


def command(store,course,cmd,*,verified=None,emit=None):
    scope = store.owner,course
    action = cmd["action"]
    grading = False
    if cmd.get("cloud") and action not in ("submit","ask"):
        raise RevisionConflict("UNEXPECTED_CLOUD")
    with store.write() as db:
        t = _current(db,scope)
        previous = db.execute("SELECT lesson,digest FROM lesson_commands WHERE owner=? AND course_id=? AND request_id=?",
                              (*scope,cmd["request_id"])).fetchone()
        if previous:
            if not t or previous[0]!=t["id"] or previous[1]!=digest(cmd):
                raise RevisionConflict("ID_REUSED")
            return _view(db,scope,t)
        if action == "ask":
            matched = bool(t and cmd.get("id")==t["id"] and cmd.get("revision")==t["revision"])
            if _active(db,scope) or (t and t["state"] not in CLOSED and not (t["state"]=="ready" and matched)):
                raise RevisionConflict("ACTIVE")
            if not cmd["question"].strip() or not 3 <= cmd["minutes"] <= 180:
                raise ValueError
            extra = {}
            if cmd.get("cloud") and not getattr(agents.provider,"personal",False):
                raise RevisionConflict("CLOUD_DISABLED")
            if cmd.get("follow_up"):
                if not matched or t["state"] not in ("ready","done") or not _valid(db,scope,t):
                    raise RevisionConflict("NO_CONTEXT")
                card = dict(question=t["question"],lesson=t["lesson"],correct=t.get("correct"),
                            page=t["source"]["page"],filename=t["source"]["filename"])
                # A summary can depend on an older turn even when it has scrolled out.
                refs = {s["ref"]:{k:s[k] for k in ("ref","digest","page","filename")}
                        for s in [*t.get("parent_refs",[]),*t.get("sources",[t["source"]])]}
                topics=[*t.get("topic_turns",[]),agents.exposures(t)][-3:]
                extra.update(topic_turns=topics,visible_topics=sorted({k for row in topics for k in row}),
                             previous_question=t["question"],parent_refs=list(refs.values()),
                             turns=[*t.get("turns",[]),card][-3:])
            t = dict(id=uuid4().hex,revision=0,question=cmd["question"].strip(),minutes=cmd["minutes"],
                     selected=cmd.get("citation_id",""), cloud=bool(cmd.get("cloud")), log=[],state="running",**extra)
            t.update(mission=coach.mission(t["question"],t["minutes"]),
                     weak=coach.profile(db,scope,time_ns()//1000000)["weak"])
            return _finish(db,scope,t,cmd)
        if not t or cmd["id"]!=t["id"] or cmd["revision"]!=t["revision"]:
            raise RevisionConflict("STALE_LESSON")
        if action=="revise" and t["state"]=="done":
            if (_active(db,scope) or not _valid(db,scope,t) or not t.get("feedback")
                    or t["feedback"]["level"]=="pass" or t["round"]>=2):
                raise RevisionConflict("CANNOT_REVISE")
            t.update(state="answer",round=t["round"]+1)
            return _finish(db,scope,t,cmd)
        if t["state"] in CLOSED:
            # A completed quiz can outlive its citation. Let the student dismiss
            # that redacted view, preserving the earlier C1 exposure timestamp.
            if action != "cancel" or t["state"] not in ("done","clarify") or _valid(db,scope,t):
                raise RevisionConflict("STALE_LESSON")
        if action == "cancel":
            t["state"]="cancelled"
            return _finish(db,scope,t,cmd)
        if _active(db,scope) or not _valid(db,scope,t):
            raise RevisionConflict("UNAVAILABLE")
        if action=="hint" and t["state"]=="answer" and t.get("exercise",{}).get("subjective"):
            if t.get("claim") or t.get("helped"):
                raise RevisionConflict("BUSY")
            t["helped"]=True
            return _finish(db,scope,t,cmd)
        if action=="subjective" and t["state"]=="ready":
            t.update(state="answer",exercise=_local(t,"practice",lambda:coach.subjective(t)),round=1)
            return _finish(db,scope,t,cmd)
        if action=="open_practice" and t["state"]=="ready":
            exercise=_local(t,"practice",lambda:open_practice.prepare(t))
            t.update(state="answer",exercise=exercise,round=1)
            return _finish(db,scope,t,cmd)
        if action=="practice" and t["state"]=="ready":
            t["state"]="answer"
            return _finish(db,scope,t,cmd)
        if action=="submit" and t["state"]=="answer" and cmd.get("answer","").strip():
            if len(cmd["answer"])>1200:
                raise ValueError
            if t.get("claim"):
                if t["until"]>time_ns()//1000000 or t.get("grading_digest")!=digest(cmd):
                    raise RevisionConflict("BUSY")
                # Lost worker. Settle the original receipt locally without another send.
                feedback=dict(level="review",method="review",items=[],reference=t["source"]["quote"],
                              round=t["round"],next="上次批改中断，请人工复核。")
                _complete(t,feedback)
                return _finish(db,scope,t,cmd)
            if cmd.get("cloud"):
                if not t.get("exercise",{}).get("subjective") or not getattr(agents.provider,"assessment",False):
                    raise RevisionConflict("CLOUD_DISABLED")
                grading=True
                t["grading_digest"]=digest(cmd)
            elif t.get("exercise"):
                _complete(t,_local(t,"validator",lambda:open_practice.grade(t,cmd["answer"])))
                return _finish(db,scope,t,cmd)
            else:
                if len(cmd["answer"])>120:
                    raise ValueError
                correct=agents.normalize(cmd["answer"])==agents.normalize(t["term"])
                t.update(state="done",correct=correct,plan=agents.schedule(
                    t["minutes"],correct,intent=t["intent"],term=t["term"]))
                return _finish(db,scope,t,cmd)
        if not grading and (action!="advance" or t["state"]!="running"):
            raise RevisionConflict("INVALID_TRANSITION")
        now = time_ns()//1000000
        if t.get("until",0)>now:
            raise RevisionConflict("BUSY")
        if (verified is not None and not grading and not t.get("claim") and t["log"]
                and t["mission"]["roles"][len(t["log"])]=="planner"):
            # This last stage is pure local scheduling, no lease or second write needed.
            asyncio.run(agents.work(t,[t["source"]]))
            return _finish(db,scope,t,cmd)
        if t.get("claim"):
            # A crashed worker may already have sent a request. Resume locally.
            t.update(fallback=True,log=[])
            for k in ("source","sources","calculation","outline","steps","pitfall","term","draft","lesson","model","blank","vector","goal","focus"):
                t.pop(k,None)
        claim = uuid4().hex
        t.update(claim=claim,until=now+TTL)
        teaching=(not grading and t.get("mission",{}).get("progressive") and
                  len(t["log"])==1 and not t.get("fallback"))
        if teaching and emit and not t["mission"]["first"]:
            # Reserve the exposure in the same transaction as the lease, before the first visible delta.
            t["exposed"]=now
            t["objectives"]=sorted(set(agents.exposures(t)) | set(t.get("visible_topics",[])))
        _save(db,scope,t)
    try:
        if grading:
            async def grade():
                return await coach.assess(agents.provider,t,cmd["answer"])
            _complete(t,asyncio.run(collaborate("validator","subjective_assessment",grade,task_id=t["id"])))
        elif teaching:
            asyncio.run(progressive.work(t,agents,emit))
        else:
            with store.read() as db:
                rows=list(course_files.passages(db,scope,t["selected"])) if not t["log"] else [t["source"]]
            asyncio.run(agents.work(t,rows))
    except Exception:
        with store.write() as db:
            saved=_current(db,scope)
            if saved and saved.get("claim")==claim:
                saved.update(until=0)
                _save(db,scope,saved)
        raise
    with store.write() as db:
        saved = _current(db,scope)
        if not saved or saved.get("claim")!=claim:
            raise RevisionConflict("STALE_LESSON")
        if not _valid(db,scope,t) or _active(db,scope):
            t["state"]="cancelled"
        return _finish(db,scope,t,cmd,None if teaching else verified)


def _transmit(store,course,t,advance):
    scope=store.owner,course
    def visible():
        with store.read() as db:
            current=_current(db,scope)
            return (current and current["id"]==t["id"] and current["state"]=="running"
                    and not _active(db,scope) and _valid(db,scope,current))
    return (yield from progressive.transmit(lambda publish: command(store,course,advance,emit=publish),visible))


def stream(store,course,cmd):
    """One HTTP request, independent committed stages. No writer across a yield."""
    if cmd["action"]!="ask":
        raise ValueError
    t=command(store,course,cmd)
    yield dict(type="start",task=t)
    released=False
    for _ in range(5):
        if t["state"]!="running" or t.get("busy"):
            break
        verified=[]
        advance=dict(action="advance",id=t["id"],revision=t["revision"],request_id=uuid4().hex)
        if (t.get("mission") or {}).get("progressive") and len(t["log"])==1 and not t["fallback"]:
            t=yield from _transmit(store,course,t,advance)
            if t.get("fallback") or t["state"]!="running":
                yield dict(type="discard")
            released=True
        else:
            t=command(store,course,advance,verified=verified)
        if t["state"]=="running":
            yield dict(type="progress",task=t)
            for text in verified:
                released=True
                yield dict(type="content",text=text)
    if not released and t["state"]=="ready":
        for text in [t["lesson"],*[s["text"] for s in t["steps"]]]:
            yield dict(type="content",text=text)
    yield dict(type="final",task=t)
