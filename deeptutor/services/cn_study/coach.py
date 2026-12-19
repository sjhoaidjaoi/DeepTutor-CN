"""Course-local plans and evidence-backed, opt-in short-answer feedback."""
import json
import re
from . import open_practice, training
from .evidence import DAY


def profile(db, scope, now):
    valid = training._citation_check(db, scope)
    attempts = assisted = fixed = 0
    weak, seen = [], set()
    recheck = 0
    independent = None
    for row in db.execute(
        "SELECT payload FROM course_lessons WHERE owner=? AND course_id=? "
        "AND exposed_at BETWEEN ? AND ? ORDER BY exposed_at DESC,rowid DESC LIMIT 60",
        (*scope, now-30*DAY, now),
    ):
        t = json.loads(row[0])
        if t["state"] != "done" or t.get("correct") is None:
            continue
        refs = t.get("sources", [t["source"]]) + t.get("parent_refs", [])
        if not all(valid(s["ref"]) for s in refs):
            continue
        attempts += 1
        assisted += int(bool(t.get("helped")))
        fixed += int(t.get("round",1)>1 and t["correct"] and t["outcomes"][0] in ("partial","conflict"))
        term = t.get("focus") or t["term"]
        if term not in seen:
            if independent is None and (not t["correct"] or t.get("helped") or fixed):
                from . import evidence
                rows = list(evidence.Journal(db, scope).index.values())
                evidence.project(rows, training.ALL_TASKS, training.REVIEWED_ITEMS, valid)
                independent = training.independent_passes(rows)
            if independent and t["exposed"] <= independent.get(term, -1) <= now:
                seen.add(term)
                continue
            corrected = bool(t.get("exercise", {}).get("subjective") and t["correct"] and t.get("outcomes") and t["outcomes"][0] in ("partial", "conflict"))
            recheck += int(corrected)
            if corrected or not t["correct"] or t.get("helped"):
                missing=[p["label"] for p in t.get("feedback",{}).get("items",[]) if not p["met"]]
                weak.append(dict(key=term, label=t["term"],missing=missing[:3], corrected=corrected))
            seen.add(term)
    return dict(attempts=attempts, assisted=assisted, fixed=fixed, recheck=recheck, weak=weak[:4])


def mission(question, minutes):
    first = bool(re.search("先测|先练|先考我|先出题|自测优先",question))
    # Do not split a decimal, a matrix coordinate or a parenthesised constant.
    numbered = re.split(r"(?:(?<![a-zA-Z0-9])[（(][1-9一二三四五六七八九][）)](?=[\u4e00-\u9fff\s])|(?:^|\s)[1-9][.、](?!\d))", question)
    explicit = len(numbered) >= 3
    separator = r"[；;]|[，,]?(?:然后|再)(?=解释|讲解|推导|介绍|分析)"
    if explicit:
        parts = numbered[1:]
    else:
        if question.count("？") + question.count("?") >= 3:
            separator += r"|[？?]"
        parts = re.split(separator, question)
    parts = [s.strip("，, ？?\n") for s in parts if len(s.strip("，, ？?\n")) >= (2 if explicit else 4)]
    return dict(first=first, pace="速练" if minutes<=8 else "精读" if minutes>=30 else "巩固",
                parts=[dict(text=x) for x in parts[:6]] if len(parts)>1 else [],
                overflow=len(parts)>6,
                roles=["knowledge",*(["practice","teacher"] if first else ["teacher","practice"]),
                       "validator","planner"])


def cover(task, hits, search):
    mission = task.get("mission", {})
    if mission.get("overflow"):
        return []
    parts = mission.get("parts", [])
    if not parts:
        return hits
    chosen, missing = [], []
    for index, part in enumerate(parts, 1):
        part.pop("ref", None)
        # A clipped set has a different document frequency distribution.
        # Retain the full-corpus winner if it survived semantic filtering.
        candidates = [s for s in hits if index in s.get("subgoals", [])]
        if not candidates and not any("subgoals" in s for s in hits):
            candidates = search(part["text"], hits)
        if not candidates:
            missing.append(index)
            continue
        best = next(s for s in hits if s["quote"] == candidates[0]["quote"])
        if best not in chosen:
            chosen.append(best)
        part["ref"] = chosen.index(best) + 1
    mission["missing"] = missing
    if missing:
        return []
    return chosen + [s for s in hits if s not in chosen]


def personalize(t):
    key = t.get("focus") or t["term"]
    plan = t["plan"]
    weak=next((w for w in t.get("weak",[]) if w["key"]==key),None)
    if weak:
        target="、".join(weak.get("missing",[])) or "上次薄弱点"
        plan[0]["title"]="优先订正"+target+"，"+plan[0]["title"]
        plan[-1]["title"]="合上资料，独立说明"+target
        extra=min(plan[0]["minutes"]-1, max(1,t["minutes"]//8))
        plan[0]["minutes"]-=extra
        plan[-1]["minutes"]+=extra
        if weak.get("corrected"):
            plan[0]["title"] = "回忆上次订正的原因，写出正确关系"
            plan[-1]["title"] = "无提示完成同类变式，核对是否重犯"
    if t.get("mission",{}).get("first"):
        t.update(state="answer",exercise=subjective(t),round=1)


def subjective(t):
    skill=open_practice.prepare(t)["skill"]
    if skill in open_practice.CONCEPTS:
        prompt, _, _, checks=open_practice.CONCEPTS[skill]
        labels=[name for name,_ in checks]
    else:
        prompt=f"围绕「{t['term']}」，用自己的话说明核心关系、适用条件并举例。"
        labels=["核心关系","适用条件","例子与原理一致"]
    return dict(subjective=True, skill=skill, prompt=prompt, labels=labels)


def material(ex, quote, answer):
    return dict(题目=ex["prompt"],原文=quote,答卷=answer,要点=ex["labels"])


def segments(data):
    """Only send nonempty, contiguous spans. Indexing starts at one."""
    spans = [s.strip() for s in re.split(r"[，,。；;\n]", data["答卷"]) if s.strip()]
    return dict(题目=data["题目"], 原文=[data["原文"]], 答卷=spans, 要点=data["要点"])


def resolve_spans(packet, response):
    if not isinstance(response, dict) or set(response) != {"marks"} or not isinstance(response["marks"], list):
        raise ValueError("Malformed marks")
    resolved = []
    for mark in response["marks"]:
        if not isinstance(mark, dict) or set(mark) != {"id", "state", "source", "evidence"}:
            raise ValueError("Malformed mark")
        source, index = mark["source"], mark["evidence"]
        if type(source) is not int or source != 1 or type(index) is not int:
            raise ValueError("Invalid citation")
        if mark["state"] == "missing" and index == 0:
            span = ""
        elif 1 <= index <= len(packet["答卷"]):
            span = packet["答卷"][index - 1]
        else:
            raise ValueError("Invalid citation")
        resolved.append(dict(mark, source=packet["原文"][0], evidence=span))
    return {"marks": resolved}


def validate(data, result, local):
    # Model gives classifications only. Points, feedback and weights are server-owned.
    marks = result["marks"]
    labels = data["要点"]
    if set(result)!={"marks"} or not isinstance(marks,list) or len(marks)!=len(labels):
        raise ValueError
    items=[]
    for i,(label,m) in enumerate(zip(labels,marks,strict=True),1):
        if set(m)!={"id","state","evidence","source"} or type(m["id"]) is not int or m["id"]!=i:
            raise ValueError
        state, span, src=m["state"], m["evidence"], m["source"]
        if (state not in ("met","wrong","missing") or not isinstance(src,str)
                or len(src.strip())<2 or src not in data["原文"] or not isinstance(span,str)
                or (span!="" if state=="missing" else len(span.strip())<2 or span not in data["答卷"])):
            raise ValueError
        items.append(dict(label=label,met=state=="met",state=state,source=src))
    level=("conflict" if any(i["state"]=="wrong" for i in items) else
           "pass" if all(i["met"] for i in items) else "partial")
    if ((local["level"]=="conflict" and level!="conflict")
            or (local["level"]=="pass" and level=="conflict")):
        raise ValueError
    if level == "pass":
        # A quoted fragment cannot prove an unrelated operation. Preserve synonyms.
        for mark, label in zip(marks, labels, strict=True):
            rule = {"求和": r"和|加|点积|内积|[+＋∑Σ]", "两项相乘": r"乘|积|[×*·]",
                    "速度为零时动能为零": r"零|0|静止"}.get(label)
            if label == "速度为零时动能为零" and not open_practice.zero_boundary(data["答卷"]):
                raise ValueError("Missing zero-speed implication")
            if rule and not re.search(rule, mark["evidence"]):
                raise ValueError("Missing operation evidence")
        if re.search(r"不确定|也许|我猜|[?？]", data["答卷"].strip()):
            raise ValueError("Uncertain response")
    first=next((i["label"] for i in items if not i["met"]),None)
    return dict(local, level=level, method="ai", items=items,
                score=round(100*sum(i["met"] for i in items)/len(items)),
                next=f"对照原文，重写「{first}」并说明理由。" if first else "换一个条件，检查结论是否仍然成立。")


async def assess(provider,t,answer):
    local=open_practice.grade(t,answer)
    data=material(t["exercise"],t["source"]["quote"],answer)
    try:
        return validate(data,await provider.assess(data),local)
    except TimeoutError:
        problem = "批改请求超时"
    except (ValueError, TypeError, KeyError):
        problem = "分项批改格式、引文或结论未通过核验"
    except Exception:
        problem = "批改服务未完成请求"
    return dict(local, level="review", method="review", items=[],
                next=problem + "，请对照原文或请老师复核。未自动重发。")
