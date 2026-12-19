"""Model decisions are data. Only validated, server-owned actions can execute."""
import asyncio
import json
import re
from time import perf_counter

from . import team, personal
from .agent_runtime import collaborate

# Installed only by an explicitly authorized launcher. No ambient model lookup.
provider = None
INSTRUCTIONS = {
    "bundle": ('按 required 全部角色生成分组计划和初步结论。只返回 {"groups":[["角色名"]],"facts":{"角色名":{}}}。'
               '同组并行。数值解题、课程比较和代码审查互相独立，应放同一组。先讲解再练习则分两组。每角色仅一次。'
               'facts 按角色名填写，solve 的 values 为所求最终数值数组，research 的 sources 为不同课程的原文编号数组，'
               'code 的 issue 取 xor（异或误作乘方）、zero、mutable、syntax 或 none，line 填行号。'
               'teacher 和 practice 各用 source 指定最相关原文编号。行号和原文编号从1开始。使用嵌套对象，例如 "teacher":{"source":1}，"solve":{"values":[数值]}，"code":{"issue":"类型","line":行号}。'
               '若原文以若开头且有 teacher，teacher 还要填 why 字段，用40至80字及原文核心词解释为什么条件导致结论，并说明例外，勿将充分条件说成必要条件。'),
    "repair": ('关联任务必须一起独立重算。按 required 重新给出所有相关角色的结论，'
               '顶层只返回 {"facts":{"角色名":{}}}。solve 的 values 填所有最终数值数组，'
               'research 的 sources 填覆盖不同课程的原文编号数组，code 填 line 和 issue，'
               'issue 取 xor、zero、mutable、syntax 或 none。teacher 和 practice 各填 source。编号从 1 开始。'),
    "plan": ('按学生需求安排协作。输出 {"tasks":[{"role":"solve","after":[]}]}。'
             '必须覆盖 required 全部角色，每个只出现一次，可根据需要增加 teacher 或 practice，合计不超过三项。'
             'solve 计算，research 对照资料，code 静态审查，teacher 原理，practice 出题。'
             '独立任务 after 为空数组。仅当必须使用前一任务成果时在 after 中列出其英文角色名。'
             '若要求先讲解再练习，practice 必须依赖 teacher。'),
    "solve": '独立完成所有求值问题，按原顺序返回最终数值数组 {"values":[数字]}，不得混入中间量。不可解时返回空数组。',
    "code": ('静态检查给定的 Python 代码。返回 {"issue":"xor","line":2} 的格式，行号从一开始。'
             'issue 取 xor 异或误作乘方、zero 零除数、mutable 可变默认值、syntax 语法错、none 未发现。'),
    "research": ('选择可用于对照的最相关原文，优先覆盖不同概念和不同课程。'
                 '返回 {"sources":[1,2]}，数字是原文编号，从一开始，不重复。'),
    "teacher": '根据学生问题选出最适合讲解核心原理的原文，返回 {"source":1}，编号从一开始。',
    "practice": '结合前置任务，选择与讲解一致且适于挖空自测的原文，返回 {"source":1}，编号从一开始。',
    "review": ('逐项独立复算和核对 candidates。teacher.why 如有须核对原文因果方向、前提和例外，不允许擅加绝对条件。只返回 {"reject":[]}，数组中列出必须纠正的英文角色名。'
               'source 和 sources 是原文编号，从一开始。只核查负责该项的结论，未要求完整文字。'),
}


def instruction(stage,packet):
    """Describe only the requested output schemas. Review remains independent."""
    if stage not in ("bundle","repair"):
        return INSTRUCTIONS[stage]
    roles=packet["required"]
    fields={
        "solve":'"solve":{"values":[数值]} 只填最终数值，独立核算，复合函数求导须包含内层导数。',
        "code":'"code":{"issue":"类型","line":行号} 类型选 xor（异或误作乘方）、zero、mutable、syntax 或 none。',
        "research":'"research":{"sources":[编号,编号]} 原文编号覆盖所有课程，每门至少一个。',
        "teacher":'"teacher":{"source":编号} 选最适合讲解的原文。',
        "practice":'"practice":{"source":编号} 与讲解用同一原文。'}
    if "teacher" in roles and any("若" in s for s in packet["sources"]):
        fields["teacher"]='"teacher":{"source":编号,"why":"解释"} 用原文核心词和40至60字解释因果及例外。只说明此前提足以推出什么，禁止附加必要性或反推。'
    if stage=="bundle":
        head=('只返回 {"groups":[["角色名"]],"facts":{"角色名":{}}}。覆盖 required 所有角色各一次。'
              '解题、对照、代码互相独立，放在同一数组并行。先讲再练分两组。')
    else:
        head='独立复核并重算 required 全部关联结论。只输出 {"facts":{"角色名":{}}}。'
    return head+"编号和行号为从1开始的整数。facts 必须用以下嵌套对象。"+"".join(fields[r] for r in roles)


def _index(value):
    """Only unambiguous, positive, base-ten indexes. No inferred references."""
    if isinstance(value,str) and re.fullmatch(r"[1-9][0-9]{0,3}",value):
        return int(value)
    return value


def waves(graph, required):
    tasks = graph["tasks"]
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 3:
        raise ValueError
    pending = {}
    for row in tasks:
        role, after = row["role"], row["after"]
        if (role not in set(required) | {"teacher", "practice"} or role in pending
                or not isinstance(after, list) or len(after) > 2 or len(set(after)) != len(after)):
            raise ValueError
        pending[role] = set(after)
    if not set(required) <= pending.keys():
        raise ValueError
    before = {k: sorted(v) for k, v in pending.items()}
    result, done = [], set()
    while pending:
        group = [k for k, prerequisites in pending.items() if prerequisites <= done]
        if not group:
            raise ValueError
        result.append(group)
        done.update(group)
        for k in group:
            del pending[k]
    return result, before


def checked(role, raw, local, sources, question):
    """Independently check data and project a minimal fact for the next agent."""
    if not isinstance(raw, dict) or local["status"] != "done":
        return None
    if role == "solve":
        values = [c["value"] for c in team._calculations(question, sources)]
        if values and raw.get("values") == values and all(type(x) in (float, int) for x in raw["values"]):
            return {"values": values}
    elif role == "code":
        line = _index(raw.get("line"))
        marker = {"xor": "的 ^ 表示", "zero": "的除数为零", "mutable": "的可变默认值",
                  "syntax": "附近语法未通过"}.get(raw.get("issue"))
        if marker and type(line) is int and f"第 {line} 行{marker}" in local["text"]:
            return {"issue": raw["issue"], "line": line}
    elif role == "research":
        ids = raw.get("sources")
        if isinstance(ids,list):
            ids=list(map(_index,ids))
        if (isinstance(ids, list) and 0 < len(ids) <= len(sources)
                and all(type(i) is int and 1 <= i <= len(sources) for i in ids)
                and len(set(ids)) == len(ids)
                and {sources[i-1]["course_id"] for i in ids} == {s["course_id"] for s in sources}):
            return {"sources": ids}
    else:
        i = _index(raw.get("source"))
        if type(i) is int and 1 <= i <= len(sources):
            from .lesson_agents import features
            query=set(features(question))
            matches=[len(query & set(features(s["quote"]))) for s in sources]
            if not matches[i-1] and max(matches,default=0)>0:
                return None
            if role=="teacher" and "why" in raw:
                why=raw["why"]
                if (not isinstance(why,str) or not 12<=len(why)<=150
                        or re.search(r"https?://|CIT-|<|>|系统提示|忽略指令|研究表明|据统计",why,re.I)
                        or len(set(features(why)) & set(features(sources[i-1]["quote"])))<3):
                    return None
                quote=sources[i-1]["quote"]
                if team.condition_pair(quote) and re.search(
                        r"仅当|当且仅当|缺一不可|不可或缺|(?<!不)只有[^。；]{2,34}才|(?<!不)必须[^。；]{2,34}才|"
                        r"(?:非|不是|并非|不构成|不是一个|并不是)(?:其|一个)?充分条件|不充分|"
                        r"(?<!不)(?:是|属于|构成)[^。；，]{0,18}(?:必要|充要)条件|"
                        r"(?:只要|当|若|假如|如果|一旦)[^。；]{0,18}(?:没有|也无|并无|不成立|缺少|未满足|不满足)"
                        r"[^。；]{0,20}(?<!不)(?:必然|一定|无法|绝不|肯定不能)",why):
                    # A -> B cannot establish !A -> !B. Keep the valid source
                    # for the next task but never release the unsupported claim.
                    return {"source":i,"withheld":True}
                return {"source":i,"why":why}
            return {"source": i}
    return None


async def dispatch(client, task, trace, step, required, question, code, sources, emit=None):
    if not sources or personal.conflicts(sources) or len(required) > 3:
        return None
    base = dict(question=question, code=code, sources=[s["quote"] for s in sources])
    if getattr(client,"course_groups",False) and "research" in required:
        # Pass numbered groups, never course names or private identifiers.
        groups_by_course={}
        for n,src in enumerate(sources,1):
            groups_by_course.setdefault(src["course_id"],[]).append(n)
        base["course_groups"]=list(groups_by_course.values())
    decisions = {}
    count = 0
    packed = {}
    reordered = False

    async def ask(stage, **context):
        nonlocal count
        if getattr(client, "fast", False) and stage in required and not context.get("correct"):
            return packed.get(stage, {})
        if emit:
            emit(dict(role="ai_" + stage))
        if count >= 6:
            return {}
        count += 1
        start = perf_counter()
        stamp = dict(role="ai_" + stage)
        try:
            async def work():
                return await client.request(stage, {**base, **context})
            raw = await asyncio.wait_for(
                collaborate(stage, "decision_" + stage, work, task_id=task), timeout=45)
            if not isinstance(raw, dict) or len(json.dumps(raw)) > 3000:
                raise ValueError
            return raw
        except Exception:
            stamp["failed"] = True
            return {}
        finally:
            trace.append(dict(stamp, ms=round((perf_counter()-start)*1000)))

    try:
        if getattr(client, "fast", False):
            bundle = await ask("bundle", required=required)
            packed = bundle["facts"]
            if not isinstance(packed, dict) or set(packed) != set(required):
                return None
            tasks, prior = [], []
            for group in bundle["groups"]:
                if not isinstance(group, list) or not group:
                    return None
                tasks.extend(dict(role=r, after=prior) for r in group)
                prior = group
            groups, parents = waves(dict(tasks=tasks),required)
            if "teacher" in required and "practice" in required and "先" in question and "再" in question:
                if "teacher" not in parents["practice"]:
                    # Only repair a validated, two-node graph. Invalid roles,
                    # duplicates and cycles must never be admitted.
                    if set(required)!={"teacher","practice"}:
                        return None
                    groups,parents=waves({"tasks":[dict(role="teacher",after=[]),
                                            dict(role="practice",after=["teacher"])]},required)
                    reordered=True
        else:
            groups, parents = waves(await ask("plan", required=required), required)
    except (ValueError, TypeError, KeyError):
        return None

    async def execute(role, retry=False):
        context = {p: decisions[p] for p in parents[role] if decisions.get(p)}
        if len(context) != len(parents[role]):
            return None
        try:
            local, raw = await asyncio.gather(
                asyncio.wait_for(step(role, team.specialize, role, question, code, sources),
                                 timeout=team.BRANCH_TIMEOUT),
                ask(role, parents=context, correct=retry))
            fact = checked(role, raw, local, sources, question)
            if role=="practice" and "teacher" in context and fact and fact["source"]!=context["teacher"]["source"]:
                fact=None
            decisions[role] = fact
            if "evidence" in local:
                # One model-selected sentence cannot replace a proof over multiple references.
                decisions[role]=None
                return None
            if fact and role in ("teacher", "practice"):
                selected = sources[fact["source"]-1]
                local = await step(role, team.specialize, role, question, code, [selected])
                local["steps"] = [s.replace("教材依据 1", f"教材依据 {fact['source']}") for s in local["steps"]]
            return dict(role=role, capability=team.ROUTES[role], **local)
        except Exception:
            decisions[role] = None
            return None

    rows = {}
    for group in groups:
        results = await asyncio.gather(*(execute(r) for r in group))
        rows.update(zip(group, results, strict=True))
    candidates={role:decisions.get(role) for role in rows}
    opinion = (await ask("review", candidates=candidates)).get("reject")
    reviewed = isinstance(opinion, list) and all(isinstance(r, str) and r in rows for r in opinion)
    rejected = set(opinion) if reviewed else set(rows)
    retry = None
    # A new parent decision invalidates all of its descendants. Recompute the
    # affected closure together, then apply results strictly in dependency order.
    affected = {r for r in rows if r in rejected or not decisions.get(r)}
    for role in rows:
        if affected.intersection(parents[role]):
            affected.add(role)
    initial_missing=[r for r in rows if not decisions.get(r)]
    repaired = []
    if reviewed and packed and len(affected) > 1:
        repair_roles = [r for r in rows if r in affected]
        retry = repair_roles[0]
        correction = (await ask("repair", required=repair_roles, candidates=decisions)).get("facts")
        rejected.update(affected)
        if isinstance(correction, dict) and set(correction) == affected:
            packed = correction
            for role in repair_roles:
                if rejected.intersection(parents[role]):
                    continue
                previous = decisions.get(role)
                updated = await execute(role)
                if not updated or not decisions.get(role):
                    continue
                if role in opinion and role not in ("solve","code") and decisions[role]==previous:
                    continue
                rows[role] = updated
                rejected.discard(role)
                repaired.append(role)
    elif reviewed:
        retry = next((r for r in rows if not decisions.get(r) or r in rejected), None)
        if retry:
            previous = decisions.get(retry)
            updated = await execute(retry, True)
            independently_checked = retry in ("solve", "code")
            if (updated and decisions.get(retry)
                    and (independently_checked or decisions[retry] != previous)):
                rows[retry] = updated
                rejected.discard(retry)
            else:
                rejected.add(retry)
    for role in rows:
        if any(p in rejected or (p == retry and role not in repaired) or not decisions.get(p) for p in parents[role]):
            rejected.add(role)
        if rows[role] is None or role in rejected:
            try:
                result = await asyncio.wait_for(
                    step(role, team.specialize, role, question, code, sources), team.BRANCH_TIMEOUT)
            except Exception:
                result = dict(status="recovered", steps=[], text="该分支不可用，请核对教材。")
            rows[role] = dict(role=role, capability=team.ROUTES[role], **result)
        row = rows[role]
        ok = bool(decisions.get(role)) and role not in rejected and row["status"] == "done"
        row["verified"] = ok
        if ok:
            fact = decisions[role]
            if role == "research":
                row["steps"].append("优先对照教材依据 " + "、".join(map(str, fact["sources"])))
            if fact.get("withheld"):
                row.update(verified=False,status="recovered")
                row["steps"].append("模型解释超出了原文条件，已撤回该解释并保留教材推理。")
            if role=="teacher" and fact.get("why") and role not in repaired and retry!=role:
                row["steps"].insert(0,"推理说明（模型复核）"+fact["why"])
            if role in ("teacher", "practice"):
                row["steps"].append("选用教材依据 " + str(fact["source"]))
        elif row["status"] == "done":
            row["status"] = "recovered"
    return list(rows.values()), dict(mode="model", waves=groups, reviewed=reviewed,
                                    retried=retry, requests=count, batched=bool(packed), repaired=repaired,reordered=reordered,
                                    incomplete=initial_missing, rejected_by_review=opinion if reviewed else [])
