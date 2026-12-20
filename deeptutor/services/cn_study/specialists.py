"""Deterministic course specialists. Never execute text extracted from a notebook."""
from collections import deque
import re
from uuid import uuid4

from . import bank, pilot, sources, training
from .execution import digest
from .store import RevisionConflict

TOPICS = {
    "stack": r"栈|后进先出|\blifo\b|\bstack\b|push\(|pop\(",
    "binary": r"二分(?:查找|搜索)?|下界|lower[_ ]bound|binary search|折半查找",
}
FOCUS = {
    "pop": r"空栈|空弹|下溢", "mixed": r"混合|交替|栈顶", "full": r"满栈|栈满|容量|上溢",
    "duplicates": r"重复|相等|相同值", "beyond": r"越界|超出|最大值|右端",
    "empty": r"空数组|空表",
}
LESSONS = {
    "stack": "栈遵循后进先出。把栈顶画在右边，入栈向右添一个数，弹出时读出并删掉最右边的数。"
             "例如依次压入 3 和 9，第一次弹出 9，第二次才是 3。",
    "binary": "寻找第一个大于或等于目标值的位置。维护左闭右开区间 [lo, hi)，"
              "中点比目标小时排除到中点为止的元素，否则保留中点作为可能的答案。"
              "两个边界重合时，左边恰好全是小于目标的元素。",
}
DETAILS = {
    "pop": "每次弹出前先检查是否还有元素。空栈也要记录这次操作的结果，栈仍为空。",
    "mixed": "查看栈顶不会删除元素，弹出才会改变栈的大小。",
    "full": "容量已满时，新的入栈操作会被拒绝，原来的栈顶保持不变。",
    "duplicates": "遇到相同值时，左边可能还有相同的元素，要继续往左找。",
    "beyond": "所有元素都小于目标时，插入位置就是数组长度，不能在该位置读值。",
    "empty": "空数组的搜索区间从一开始就是空的，不需要读任何元素。",
}
ROLES = {"retrieve": "knowledge", "teach": "teacher", "select": "practice", "plan": "planner",
         "verify": "validator", "begin": "practice", "assess": "validator", "adjust": "planner"}
MAX_PAGES = 6


class Blocked(Exception):
    """A recoverable, public reason code, never a raw document or exception."""


def reference(item):
    """Derive lower bound by counting or replay stack with opposite orientation."""
    if "array" in item:
        values = item["array"]
        if values != sorted(values) or (item["rule"] == "reads" and values):
            raise Blocked("verification")
        pos = sum(v < item["target"] for v in values)
        suffix = {"hit": "hi=mid", "exit": "lo==hi", "reads": "0"}[item["rule"]]
        return f"{pos},{suffix}"
    q = deque()
    pops = []
    for action in item["ops"].split(", "):
        if re.fullmatch(r"push\(-?\d+\)", action):
            if len(q) < item.get("capacity", float("inf")):
                q.appendleft(int(action[5:-1]))
                result = "OK"
            else:
                result = "FULL"
        elif action == "top()":
            result = str(q[0]) if q else "EMPTY"
        elif action == "pop()":
            result = str(q.popleft()) if q else "EMPTY"
            pops.append(result)
        else:
            raise Blocked("verification")
    return ",".join(pops) if item["rule"] == "pops" else result


def read_source(db, scope, ref_id, task):
    row = db.execute("SELECT kb,filename,page,digest FROM citations "
                     "WHERE owner=? AND course_id=? AND id=?", (*scope, ref_id)).fetchone()
    if not row:
        raise Blocked("source")
    try:
        page = sources.inspect(*row)
    except (LookupError, ValueError, OSError) as exc:
        raise Blocked("source") from exc
    text = " ".join(page["text"].split())
    if "case" in task:
        matched = pilot.sample(pilot.QUESTIONS[task["case"]][0], page=text)
        if (not matched or digest(matched) != task["card_pin"] or page["digest"] != row["digest"]):
            raise Blocked("source")
        passage = pilot.PASSAGES[matched["focus"]]
        return (matched["score"], -len(text)), dict(
            id=ref_id, filename=row["filename"], page=row["page"], quote=passage)
    hits = list(re.finditer(TOPICS[task["goal"]], text, re.I))
    if not hits or page["digest"] != row["digest"]:
        raise Blocked("source")
    # Prefer a passage that mentions the requested condition as well as the topic.
    def rank(hit):
        excerpt = text[max(0, hit.start()-55):hit.end()+110]
        return sum(bool(re.search(FOCUS[k], excerpt)) for k in task["focus"])
    best = max(hits, key=rank)
    score = (rank(best), len(hits))
    quote = text[max(0, best.start()-55):best.end()+110]
    return score, dict(id=ref_id, filename=row["filename"], page=row["page"], quote=quote)


def checked_source(db, scope, task):
    _, source = read_source(db, scope, task["ref"], task)
    if digest(source) != task["pin"]:
        raise Blocked("source")
    return source


class Team:
    @staticmethod
    def material(task):
        card = pilot.sample(pilot.QUESTIONS[task["case"]][0])
        if not card or digest(card) != task["card_pin"] or task["focus"] != [card["focus"]]:
            raise Blocked("source")
        return card

    def __init__(self, store, db, course, task, now):
        self.store, self.db, self.course = store, db, course
        self.scope = (store.owner, course)
        self.t, self.now = task, now

    def study(self, action="resume", **values):
        cmd = dict(action=action, request_id=uuid4().hex, minutes=self.t["minutes"],
                   focus=[], exclude=[], goal=self.t["goal"])
        return training.run(self.store, self.course, cmd | values, transaction=self.db, now=self.now)

    def retrieve(self):
        t = self.t
        ids = [t["selected"]] if t["selected"] else [r[0] for r in self.db.execute(
            "SELECT id FROM citations WHERE owner=? AND course_id=? ORDER BY rowid DESC LIMIT ?",
            (*self.scope, MAX_PAGES))]
        matches = []
        for key in ids:
            try:
                matches.append(read_source(self.db, self.scope, key, t))
            except Blocked:
                continue
        if not matches:
            raise Blocked("source")
        _, source = max(matches, key=lambda row: row[0])
        t.update(ref=source["id"], pin=digest(source), inspected=len(ids))
        if "case" in t:
            self.material(t)
            return "已核对语义检索结果和当前课程原文"
        return f"在 {len(ids)} 个关联位置中找到匹配原文"

    def teach(self):
        t = self.t
        source = checked_source(self.db, self.scope, t)
        if "case" in t:
            if self.material(t)["quote"] not in source["quote"]:
                raise Blocked("verification")
            return "已核对讲解引文，例题通过两种算法复算"
        details = t["focus"] or [k for k, pat in FOCUS.items()
                                 if training.TASKS[k][0] == t["goal"] and re.search(pat, source["quote"])]
        t["lesson"] = LESSONS[t["goal"]] + "".join(DETAILS[k] for k in details[:2])
        return "根据主题和原文关键词整理讲解"

    def select(self):
        t = self.t
        session = self.study()
        if session["active"]:
            raise Blocked("active")
        keys = [k for k, topic in session["goals"].items() if topic == t["goal"]]
        weights = {"needs_review": 0, "needs_retest": 1, "unseen": 2, "verified_once": 3}
        choices = [k for k in keys if session["status"][k] in weights]
        if not choices or any(k not in choices for k in t["focus"]):
            raise Blocked("pending")
        t["targets"] = t["focus"] or [min(choices, key=lambda k: (weights[session["status"][k]],
                                                                  session["minutes"][k]))]
        return "已按指定条件和个人记录选择练习" if t["focus"] else "优先复查薄弱项，再按预计用时选题"

    def plan(self):
        t = self.t
        focus = t.get("targets", t["focus"])
        preview = self.study("plan", new_round=True, focus=focus, locked=focus,
                             citation_id=t.get("ref", ""))
        if preview["active"]:
            raise Blocked("active")
        if not preview["feasible"] or not preview["plan"]:
            raise Blocked("time")
        allowed = [k for k in preview["plan"] if k not in preview["blocked"]]
        if not allowed:
            raise Blocked("pending")
        prereqs = [p for k in focus if k not in allowed for p in training.TASKS[k][2]]
        first = next((k for k in prereqs + focus if k in allowed), allowed[0])
        queue = [first] + [k for k in preview["plan"] if k != first]
        if first in prereqs:
            t["first_reason"] = "先完成前置练习，再尝试目标条件。"
        elif preview["status"][first] == "needs_review":
            t["first_reason"] = "优先回顾上次独立复测出错的条件。"
        elif first in t["focus"]:
            t["first_reason"] = "优先练习本次指定的条件。"
        else:
            t["first_reason"] = "按复习记录和预计用时选择第一题。"
        t.update(plan=queue, preview=preview["preview_id"], prefs=preview["prefs"],
                 replaces=bool(preview["execution"]), estimate=preview["estimated_min"])
        if "select" in t["steps"]:
            t["candidates"] = [bank.fingerprint(bank.item_for(first, role)) for role in bank.ROLES]
        return f"在 {t['minutes']} 分钟内安排 {len(queue)} 个练习条件"

    def verify(self):
        t = self.t
        if "case" in t:
            self.material(t)
        if "retrieve" in t["steps"]:
            checked_source(self.db, self.scope, t)
        if "select" in t["steps"]:
            for role, fp in zip(bank.ROLES, t["candidates"], strict=True):
                item = bank.item_for(t["plan"][0], role)
                if bank.fingerprint(item) != fp or reference(item) != bank.solve(item)[0]:
                    raise Blocked("verification")
        if "plan" in t["steps"]:
            result = self.study("plan", new_round=True, **t["prefs"])
            if t["preview"] != result["preview_id"] or set(t["plan"]) != set(result["plan"]):
                raise Blocked("stale")
        if self.study()["active"]:
            raise Blocked("active")
        t["verified"] = True
        if t.get("ref"):
            t["exposed"] = self.now
        return "已核对" + "、".join(label for key, label in (
            ("retrieve", "原文位置与摘要"), ("select", "首题各版本参考解"), ("plan", "计划与时限")
        ) if key in t["steps"])

    def begin(self):
        t = self.t
        if "case" in t:
            self.material(t)
        if not t.get("verified") or self.study()["active"]:
            raise Blocked("active")
        try:
            saved = self.study("save", new_round=True, preview_id=t["preview"], **t["prefs"])
            result = self.study("begin", condition=t["plan"][0],
                                plan_revision=saved["execution"]["revision"])
        except RevisionConflict as exc:
            raise Blocked("stale") from exc
        item = result["active"]
        if item["fingerprint"] not in t["candidates"] or reference(item["item"]) != bank.solve(item["item"])[0]:
            raise Blocked("verification")
        t["attempt"] = item["id"]
        return "已按确认的安排启动计时"

    def assess(self):
        t = self.t
        session = self.study()
        if session["active"]:
            raise RevisionConflict("ACTIVE_DRILL")
        row = next((r for r in session["history"] if r["id"] == t["attempt"]), None)
        if not row or row["fingerprint"] not in t["candidates"] or row["source_invalid"]:
            raise Blocked("verification")
        if row["status"] == "closed":
            key = reference(row["item"])
            if bank.grade(row["answer"], key) != row["grade"]:
                raise Blocked("verification")
        t.update(grade=row.get("grade", row["status"]), status=session["status"][row["condition"]],
                 assessed_revision=session["execution"]["revision"])
        return "已复核答题记录和学习状态"

    def adjust(self):
        t = self.t
        session = self.study()
        run = session["execution"]
        # Do not replace another tab's plan or an edited evidence record.
        bound = self.db.execute("SELECT revision FROM review_events WHERE owner=? AND course_id=? "
                                "AND attempt_id=? AND kind IN ('submit','skip','expired') ORDER BY seq DESC",
                                (*self.scope, t["attempt"])).fetchone()
        if not bound or run["revision"] != bound[0] or run["revision"] != t["assessed_revision"]:
            raise Blocked("stale")
        # The agent locks its target for the first preview. If a prerequisite
        # just failed, defer only that unreachable target, retaining focus,
        # deadline, completed work and the user's other constraints.
        if (session["conflict"] == "LOCK_CONFLICT" and session["prefs"] == t["prefs"]):
            locked = session["prefs"]["locked"]
            deferred = {k for k in locked if k in run["blocked"]
                        and t["plan"][0] in training.TASKS[k][2]}
            if deferred:
                prefs = dict(session["prefs"], locked=[k for k in locked if k not in deferred])
                alternative = self.study("plan", **prefs)
                if alternative["feasible"] and alternative["plan"]:
                    session = alternative
        t.update(remaining=session["plan"], budget=session["budget"], applied=False)
        t["next_ms"] = session["objectives"][t["goal"]]["next_ms"]
        if t["grade"] == "correct":
            t["coaching"] = "已记入练习记录。达到时间条件后，另做未见过的变式题。"
        elif t["status"] == "pending_review":
            t["coaching"] = "作答待核对，暂不计入独立复测通过记录。"
        else:
            t["coaching"] = "先复盘本题的边界条件，再按剩余时间继续练习。"
        if "mixed" in t["focus"] and "mixed" in run["blocked"]:
            t["coaching"] += "交替操作需要先通过空栈练习，并留足练习时间。"
        if session["plan"] and session["feasible"] and session["plan"] != session["saved"]:
            session = self.study("save", preview_id=session["preview_id"], **session["prefs"])
            t["applied"] = True
        t["final_revision"] = session["execution"]["revision"]
        return "已按作答和剩余时间更新队列" if t["applied"] else "已重新核算可做题目和剩余时间"

