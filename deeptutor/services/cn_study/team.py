"""Course collaboration. Cloud providers must be supplied by an authorized launcher."""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from unicodedata import normalize
import asyncio
import json
import re
from tempfile import TemporaryDirectory
from time import perf_counter, time_ns
from types import SimpleNamespace
from uuid import uuid4

from . import course_files, disciplines, evidence, personal, formula_check, lesson_agents, live_study, planner, training
from . import plan_evidence, seminar
from .agent_runtime import collaborate
from .execution import has_active_attempt
from .store import RevisionConflict

# Do not wait for a timed-out branch while asyncio.run tears down its default
# executor. Only finite, local analysis may use this shared pool.
BRANCH_TIMEOUT = 8.0
_WORKERS = ThreadPoolExecutor(max_workers=6,thread_name_prefix="course-team")

LABELS = {
    "slope": "导数", "chain": "链式法则", "product": "乘积求导", "dot": "点积",
    "entry": "矩阵乘法", "det": "行列式", "force": "牛顿第二定律", "energy": "动能",
    "momentum": "动量", "duplicates": "重复元素", "beyond": "右边界", "empty": "空数组",
    "pop": "空栈", "mixed": "混合操作", "full": "栈容量",
}
ROUTES = {"solve": "deep_solve", "research": "deep_research", "code": "", "teacher": "", "practice": "deep_question"}


def roles(question, code):
    chosen = []
    if re.search(r"解题|求解|计算|求导|导数|推导|列式|多少|方程", question):
        chosen.append("solve")
    if re.search(r"研究|科研|综述|文献|对比|比较|比较分析|比较研究|区别|证据|论证", question):
        chosen.append("research")
    if code.strip() or re.search(r"编程|代码|调试|程序设计|python|debug", question, re.I):
        chosen.append("code")
    if re.search(r"讲解|解释|教学|讲一讲", question):
        chosen.append("teacher")
    if re.search(r"练习|出题|自测|出一道题", question):
        chosen.append("practice")
    if ("teacher" not in chosen and
            re.search(r"Dijkstra|迪杰斯特拉|原子更新|超额选课", question, re.I)):
        chosen.append("teacher")
    return chosen or ["teacher"]


def _guard_independent(db, owner):
    if has_active_attempt(db, owner, time_ns()//1_000_000):
        raise RevisionConflict


def _guard(db, owner, cid):
    scope = (owner, cid)
    current = live_study._current(db, scope)
    if current and current["state"] in ("answer", "running"):
        raise RevisionConflict
    if live_study._active(db, scope):
        raise RevisionConflict
    course = db.execute("SELECT course,term,revision FROM courses WHERE owner=? AND id=?",scope).fetchone()
    return tuple(course)


def _memory(db, scope, now):
    valid = training._citation_check(db, scope)
    records = list(evidence.Journal(db, scope).index.values())
    evidence.project(records, training.ALL_TASKS, training.REVIEWED_ITEMS, valid)
    status, goals = evidence.summarize(records, training.ALL_TASKS)
    independent = training.independent_passes(records)
    gaps = training._corrections(training.Execution(db, scope, now), records, valid)
    attempts = recent = prior = helped = 0
    episodes = {}
    seen = set()
    for at, raw in db.execute(
        "SELECT exposed_at,payload FROM course_lessons WHERE owner=? AND course_id=? "
        "AND exposed_at BETWEEN ? AND ? AND json_extract(payload,'$.state')='done' "
        "ORDER BY exposed_at DESC,rowid DESC LIMIT 180", (*scope, now-90*training.DAY, now)
    ):
        row = json.loads(raw)
        if row.get("correct") is None or not all(valid(s["ref"]) for s in
                row.get("sources", [row["source"]]) + row.get("parent_refs", [])):
            continue
        attempts += 1
        age = now - at
        recent += int(age <= 7*training.DAY)
        prior += int(7*training.DAY < age <= 14*training.DAY)
        helped += int(age <= 7*training.DAY and (
            not row["correct"] or row.get("helped") or row.get("round", 1) > 1
        ))
        key = row.get("focus")
        if key not in LABELS or at <= independent.get(key,-1) <= now:
            continue
        needs_help=not row["correct"] or row.get("helped") or row.get("round",1)>1
        if needs_help:
            episodes.setdefault(key,[]).append(at)
        if key not in seen and needs_help:
            gaps.setdefault(key,(1,"recall"))
        seen.add(key)
    weak = {k:v[0] for k,v in gaps.items() if k in LABELS}
    due = []
    exposures = training._exposures(db, scope)
    for key, state in status.items():
        if state == "needs_review":
            weak[key] = max(weak.get(key,0), 3)
        if state == "needs_retest":
            goal = training.ALL_TASKS[key][0]
            earliest = goals[goal]["next_ms"]
            last = exposures.get(goal)
            if earliest and earliest <= now and (last is None or now - last >= training.DAY):
                due.append(key)
    # Older episodes inform a suggestion. Only a later audited independent
    # attempt clears protected evidence, and no score is transferred.
    recurring={}
    for key,dates in episodes.items():
        if len(dates)>=2:
            recurring[key]=len(dates)
            strength=1+int(now-dates[0]<=30*training.DAY)+int(len(dates)>=3 and now-dates[1]<=7*training.DAY)
            weak[key]=max(weak.get(key,0),strength)
    from .team_memory import recent as recent_runs
    runs = recent_runs(db, *scope, now, limit=24)
    answered=[r for r in runs if now-30*training.DAY <= r["recall_at"] <= now]
    # A later answer about a different topic must not erase an open correction.
    by_topic={}
    for event in sorted(answered,key=lambda r:-r["recall_at"]):
        by_topic.setdefault(event["focus"] or event["recall_ref"],event)
    recalls=[(event["focus"],event["recall_ref"]) for event in by_topic.values()
             if event["recall_state"]=="review"
             and independent.get(event["focus"],-1)<event["recall_at"]]
    # A pending comparison can suggest a revisit, never an incorrect answer.
    revisit = next((r["focus"] for r in runs if r["focus"] in LABELS
                    and now-r["at"] <= 7*training.DAY and r["focus"] not in seen
                    and independent.get(r["focus"], -1) < r["at"]
                    and any("待核对" in text for text in r["native"].values())), None)
    next_review={goal:state["next_ms"] for goal,state in goals.items() if state.get("next_ms")}
    return dict(prior=prior, helped=helped, next_review=next_review,recalls=recalls,attempts=attempts, recent=recent, weak=weak, due=due, recurring=recurring, independent=independent,
                sessions=len(runs), revisit=revisit,
                pending=sum(v=="pending_review" for v in status.values()),
                ready=training._ready(records))


def trends(store, ids, minutes):
    """Read a bounded learning window. No lesson text, new exposures or attempt writes."""
    if not 1 <= len(ids) <= 12 or len(set(ids)) != len(ids) or not 3 <= minutes <= 180:
        raise ValueError
    now = time_ns() // 1_000_000
    rows = []
    pool = {}
    with store.read() as db:
        _guard_independent(db, store.owner)
        for order, cid in enumerate(ids):
            if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0",
                              (store.owner, cid)).fetchone():
                raise LookupError
            _guard(db, store.owner, cid)
            mem = _memory(db, (store.owner, cid), now)
            weak = sorted(mem["weak"], key=lambda k: (-mem["weak"][k], k))
            if not any((weak, mem["attempts"], mem["due"], mem["sessions"], mem["pending"])):
                continue
            due = mem["due"]
            repeat = mem["recurring"]
            recall = len(mem["recalls"])
            weight = 1 + min(3, mem["helped"]) + min(3, len(repeat)) + max(mem["weak"].values(), default=0)
            if due:
                reason = "复测已到期，开始前再检查资格"
            elif recall:
                reason = "先订正最近的原文自测"
            elif repeat:
                reason = "反复需要帮助，换一道题尝试"
            elif weak or mem["helped"]:
                reason = "先回忆再核对上次卡住的步骤"
            elif mem["revisit"]:
                reason = "核对协作结果与教材"
            else:
                reason = "合上教材复述本课要点"
            pool[cid] = planner.Candidate(cid, "recall", 3, weight + 2*bool(recall),
                                          due=bool(due), focus=bool(due), order=order)
            rows.append(dict(id=cid, recent=mem["recent"], prior=mem["prior"], helped=mem["helped"],
                             sessions=mem["sessions"], due=len(due), corrections=recall,
                             weak=[LABELS[k] for k in weak[:3]], recurring=len(repeat), reason=reason))
    selected = planner.solve(pool, minutes)["plan"] if pool else []
    allocation = {cid: 3 for cid in selected}
    if selected:
        for _ in range(minutes - 3 * len(selected)):
            cid = max(selected, key=lambda k: pool[k].gain / allocation[k])
            allocation[cid] += 1
    for row in rows:
        row["minutes"] = allocation.get(row["id"], 0)
    rows.sort(key=lambda r: (not r["minutes"], -pool[r["id"]].gain))
    return dict(courses=rows, budget=minutes)


def _snapshot(store, ids):
    now = time_ns()//1000000
    result = []
    with store.read() as db:
        _guard_independent(db,store.owner)
        for cid in ids:
            course, term, rev = _guard(db,store.owner,cid)
            scope = (store.owner, cid)
            result.append(dict(id=cid, course=course, term=term, revision=rev,
                               memory=_memory(db, scope, now), rows=list(course_files.passages(db,scope))))
    return result


def textbook_hits(question,rows,*,distinct=True):
    """Restore nearby explanatory sentences without crossing a citation boundary."""
    from .precision import candidates
    found=plan_evidence.prioritize(question, candidates(question,rows))
    positions={}
    def identity(row):
        return row["ref"],row.get("section"),row["quote"]
    def same(a,b):
        return all(a.get(key)==b.get(key) for key in ("ref","page","section","digest","filename"))
    for i,row in enumerate(rows):
        positions.setdefault(identity(row),i)
    result=[]
    covered=set()
    for match in found:
        anchor=positions[identity(match)]
        if anchor in covered:
            continue
        parts={anchor:match["quote"]}
        for direction in (1,-1):
            for step in (1,2,3):
                idx=anchor+step*direction
                if not 0<=idx<len(rows) or idx in covered:
                    break
                nxt=rows[idx]
                if (not same(nxt,match) or nxt.get("formula") or nxt["quote"].endswith(("？","?"))
                        or sum(map(len,parts.values()))+len(nxt["quote"])+len(parts)>240):
                    break
                parts[idx]=nxt["quote"]
        covered.update(parts)
        snippet=" ".join(parts[k] for k in sorted(parts))
        if distinct and any(item["quote"]==snippet for item in result):
            continue
        result.append(dict(match, quote=snippet))
        if len(result)==3:
            break
    return result


def _rank(courses, question):
    if questions := seminar.parts(question):
        return seminar.gather(questions, courses, _rank_single)
    return _rank_single(courses, question)


def _rank_single(courses, question):
    from .precision import inference
    if inference(question,[],condition_pair) is not None:
        # A bridge may share no words with either endpoint. Collect only rules
        # whose premises can be reached, and preserve contrary evidence.
        rules=[dict(r,course_id=c["id"],course=c["course"]) for c in courses for r in c["rows"]
               if condition_pair(r["quote"])]
        path=inference(question,rules,condition_pair)["evidence"]
        if path:
            return [rules[i-1] for i in dict.fromkeys(path)]
    hits = []
    for course in courses:
        rows=course["rows"]
        if len(rows) >= 100:
            found = textbook_hits(question, rows)
        else:
            found = plan_evidence.prioritize(question, lesson_agents.search(question, rows))[:2]
        for row in found:
            hits.append(dict(row, course_id=course["id"], course=course["course"]))
    return hits


def _code_review(code):
    if not code.strip():
        return "请粘贴 Python 片段。先写正常输入、空输入和边界输入的预期输出，再检查实现。", "missing"
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return f"第 {getattr(exc,'lineno',None) or 1} 行附近语法未通过，请核对缩进、括号与冒号。", "done"
    notes = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.BitXor):
                notes.append(f"第 {node.lineno} 行的 ^ 表示按位异或。若要乘方，请用 **。")
            if isinstance(node.op, (ast.Div,ast.FloorDiv,ast.Mod)) and isinstance(node.right,ast.Constant) and node.right.value==0:
                notes.append(f"第 {node.lineno} 行的除数为零，先处理零值分支。")
        if isinstance(node, (ast.FunctionDef,ast.AsyncFunctionDef)) and any(
            isinstance(v,(ast.List,ast.Dict,ast.Set)) for v in node.args.defaults):
            notes.append(f"第 {node.lineno} 行的可变默认值会在多次调用间共享，考虑改为 None。")
    return (" ".join(notes[:5]) or "语法可解析。请分别验证空输入、单元素与重复元素，检查循环能否终止。") + " 仅做静态检查，未运行代码。", "done"


def _research(sources):
    from deeptutor.agents.research.utils.citation_manager import CitationManager
    citations = []
    with TemporaryDirectory(prefix="course-citations-") as tmp:
        manager = CitationManager(uuid4().hex, tmp)
        for i, src in enumerate(sources,1):
            key = manager.generate_research_citation_id("block_1")
            trace = SimpleNamespace(query="课程对照", summary=f"材料 {i}", timestamp=0)
            if not manager.add_citation(key,"rag",trace,"",{"sources":[{"text":src["quote"]}]}):
                raise ValueError
            citations.append(f"[[{key}]]")
        verified = manager.validate_citation_references(" ".join(citations))
        if not verified["is_valid"] or verified["total_found"] != len(sources):
            raise ValueError
    rows = [f"{c} {s['course']} · {s['quote']}" for c,s in zip(citations,sources,strict=True)]
    shared = set.intersection(*({term for term in lesson_agents.KEY_TERMS if term in s["quote"]} for s in sources))
    overlap = "、".join(sorted(shared)[:4]) if len(sources)>1 else ""
    summary = ("共同用词有“"+overlap+"”，需核对定义与适用条件。") if overlap else "分别列出定义和前提，不能仅凭检索命中推断结论相同。"
    combined = " ".join(s["quote"] for s in sources)
    if ("链式法则" in combined and "乘以内层导数" in combined and
            re.search("二分查找(?:要求|需要|必须).{0,6}有序", combined)):
        summary = ("比较两种方法，先看各自依赖的条件。复合函数求导需检查内外层在相应点可导，"
                   "漏乘内层导数会改变结果。二分查找依靠有序性排除一半候选项，"
                   "无序时即使目标存在也可能漏掉。左闭右开是本材料采用的区间约定。"
                   if "左闭右开" in combined else
                   "链式法则需乘以内层导数。二分查找依靠有序性排除候选项，无序时可能漏掉目标。")
    if len({s["course_id"] for s in sources})<2:
        summary = "仅有一门课程提供相关证据，跨课比较仍需材料。"
    return "\n".join([*rows, summary])


def _cross_check(piece, calc):
    """Use a separate numeric identity, never evaluate a student expression."""
    q = re.sub(r"\s+", "", normalize("NFKC", piece.replace("²","^2"))).lower().replace("−","-")
    if calc["skill"] == "chain":
        match = re.search(r"=\((-?\d{1,5})x([+-]\d{1,5})\)\^2(?:在|,在?)x=(-?\d{1,5})",q)
        if not match:
            return False
        a,b,x = map(int,match.groups())
        # Symmetric first difference is exact for a quadratic, with step one.
        twice = (a*(x+1)+b)**2 - (a*(x-1)+b)**2
    elif calc["skill"] == "entry":
        pairs = re.findall(r"\((-?\d{1,5}),(-?\d{1,5})\)",q)
        if len(pairs)!=2:
            return False
        twice = sum((int(x)+int(y))**2-int(x)**2-int(y)**2 for x,y in zip(*pairs))
    elif calc["skill"]=="energy":
        units = q.translate(str.maketrans("零一二三四五六七八九负","0123456789-"))
        m = re.search(r"质量(?:为|是)?(\d{1,4})(?:kg|千克),?速度(?:为|是)?(-?\d{1,5})(?:米每秒|m/s)",units)
        if not m:
            return False
        mass,speed = map(int,m.groups())
        twice = abs(mass*speed)*abs(speed)
    else:
        return False
    return twice == 2*calc["value"] and f" = {calc['value']}" in calc["text"]


def _calculations(question, sources):
    pieces = [s for s in re.split(r"[。；;？?\n]",question) if s.strip()]
    found = []
    for piece in pieces:
        if piece.count("²")+piece.count("^2") > 1 or piece.count("质量")>1:
            return []
        calc = formula_check.compute(piece+"。",sources)
        if calc:
            if not _cross_check(piece, calc):
                return []
            found.append(calc)
        elif re.search(r"求导|求解|计算|导数|多少",piece) and re.search(r"[=＝]|\d",piece):
            return []
    return found if len(found)<=6 else []


def _solution(calcs):
    return "\n".join(c["text"] for c in calcs)


def condition_pair(quote):
    """Use only explicit forward implications; never infer their converse."""
    match=re.search(r"(?:^|[。；])(?:若|如果|当)([^。；，]{3,60}?)时?，(?:则|那么|就会|就)([^。；，]{3,70})",quote)
    if not match:
        return None
    # A comma may introduce a condition that limits the conclusion. Never
    # truncate the sentence into an unconditional rule or a cloze answer.
    tail=re.split(r"[。；\n]",quote[match.end():],maxsplit=1)[0]
    if tail.strip() or re.search(r"除非|否则|未必|不一定|仅当|只在|前提是|但还需",match[0]):
        return None
    return match.groups()


def specialize(role, question, code, sources):
    if role in ("teacher", "practice") and seminar.parts(question):
        return seminar.branch(role, question, sources)
    if role == "code":
        text,status = _code_review(code)
        return dict(text=text,status=status,steps=[])
    if not sources:
        return dict(status="missing",text="没有匹配的课程依据，请补充相关教材或改写问题。",steps=[])
    if role == "solve":
        from deeptutor.capabilities.solve.session import SolveSession
        session = SolveSession(uuid4().hex, max_replans=1)
        session.set_plan("核对题设", [("S1","确定公式与参数"),("S2","代入并计算")])
        calcs = _calculations(question,sources)
        if not calcs:
            session.replan("暂不能可靠复算",[("S1","核对教材条件"),("S2","补全参数后转交深度解题")])
            return dict(status="missing",text="未识别可独立复算的完整题设，暂不给数值结论。",
                        steps=[s.goal for s in session.steps])
        session.mark_done("S1","依据材料 "+ "、".join(str(c["ref"]) for c in calcs))
        session.mark_done("S2",_solution(calcs))
        return dict(text=_solution(calcs), status="done",
                    steps=[session.steps[0].summary]+[step for c in calcs for step in c.get("derivation",[])])
    if role == "research":
        return dict(text=_research(sources),status="done",steps=[])
    if role == "practice":
        for i,source in enumerate(sources,1):
            pair=condition_pair(source["quote"])
            if pair:
                premise,effect=pair
                return dict(status="done", text=f"假设{premise}，根据教材可以得到什么结论？请说明理由。",
                            answer=effect,steps=[f"先写出推理，再用教材依据 {i} 核对。仅供自测。"])
        for i, source in enumerate(sources, 1):
            try:
                answer = lesson_agents.cloze(source["quote"])
            except ValueError:
                continue
            prompt = source["quote"].replace(answer, "____")
            return dict(text=f"补全原文：{prompt}", status="done",
                        steps=[f"作答后展开教材依据 {i} 核对。仅供自测，不计入独立复测。"])
        return dict(text="材料不足以生成填空题，请补充定义或例子。", status="missing", steps=[])
    from .precision import inference
    from .worked_cases import explain
    worked = explain(question, sources)
    if worked is not None:
        return worked
    proof=inference(question,sources,condition_pair)
    if proof is not None:
        return proof
    quote = sources[0]["quote"]
    pair=condition_pair(quote)
    if pair:
        premise,effect=pair
        boundary="若缺少其中的条件，不能直接断言相反的结果。"
        if all(term in premise for term in ("页面","不在内存","后备存储")) and "调入" in effect:
            boundary=("当前内存缺少访问所需的内容，本例可以从后备存储取回。若后备存储中也没有该页，"
                      "原文条件已改变，不能仅凭这条规则断定能否恢复。")
        elif all(term in premise for term in ("供给","需求","价格上限","低于均衡")) and "短缺" in effect:
            boundary=("在限定价格下，需求量上升而供给量下降。若价格上限高于均衡价格，原均衡交易仍可进行，"
                      "不能据此推出短缺。")
        return dict(text=f"先看前提：{premise}。满足这个条件时，可以推出「{effect}」。"+boundary,
                    steps=["按原文检查从条件到结论的中间关系。"+quote,
                           f"反过来，只看到「{effect}」能否断定原条件成立？单靠这个推论不能排除其他原因。"],
                    status="done")
    if (re.search("二分查找|折半查找", question)
            and re.search("二分查找(?:要求|需要|必须).{0,6}有序", quote)
            and not re.search("无需|不需要|不要求|并非", quote)):
        return dict(text="以升序数组为例。若目标比中间元素大，左侧和中间元素都不可能是目标，"
                         "可以一次排除这一半。若目标更小，同理可排除右侧和中间元素。"
                         "无序数组没有这个保证，直接折半可能漏掉目标。",
                    steps=["自检：在 [5, 1, 3] 中找 5。若因 5 大于中间的 1 而只查右边，会错过哪个位置？"],
                    status="done")
    return dict(text=lesson_agents.local_explanation(sources[0]["quote"],lesson_agents.question_type(question)),
                steps=[],status="done")


def _conflicts(sources):
    return personal.conflicts(sources) or plan_evidence.conflict_pair(sources)


def _verify(branches, question, sources):
    from .worked_cases import explain
    conflict = _conflicts(sources)
    worked = explain(question, sources) if sources and not conflict and any(
        branch["role"] == "teacher" for branch in branches
    ) else None
    for branch in branches:
        separate = branch["role"] in ("teacher", "practice") and seminar.parts(question)
        if conflict and branch["role"] != "code" and not separate:
            for key in ("units", "drills", "answer", "evidence"):
                branch.pop(key, None)
            refs = [str(sources.index(s)+1) for s in conflict]
            branch.update(status="missing", verified=False, text=f"材料 {refs[0]} 和 {refs[1]} 的说法冲突，已暂停结论。请核对前提并选择合适的教材。",steps=[])
        elif separate:
            role = branch["role"]
            checked = seminar.branch(role, question, sources)
            changed = any(branch.get(k) != v for k, v in checked.items())
            branch.clear()
            branch.update(checked, role=role, capability=ROUTES[role])
            if changed and checked["status"] == "done":
                branch["status"] = "recovered"
        elif branch["role"] == "teacher" and worked is not None:
            repaired = any(branch.get(field) != worked[field] for field in ("text", "steps"))
            for field in ("answer", "evidence", "verified"):
                branch.pop(field, None)
            branch.update(worked)
            if repaired and worked["status"] == "done":
                branch["status"] = "recovered"
        elif branch["role"] == "teacher" and "evidence" in branch:
            from .precision import inference
            verified=inference(question,sources,condition_pair)
            if verified is not None:
                branch.update(verified)
                branch["verified"]=verified["status"]=="done"
        elif branch["role"] == "solve":
            expected = _calculations(question,sources)
            if expected and branch["text"] != _solution(expected):
                branch.update(status="recovered",text=_solution(expected),
                              steps=[step for c in expected for step in c.get("derivation",[])])
            elif not expected and branch["status"]=="done":
                branch.update(status="missing",text="无法复算，已撤回数值结论。",steps=[])
        elif branch["role"] == "research" and sources:
            # Check the displayed citation/quote pairs separately from the registry.
            rows = [f"{s['course']} · {s['quote']}" for s in sources]
            expected = "\n".join(f"[[CIT-1-{i:02d}]] {row}" for i, row in enumerate(rows, 1))
            if branch["status"] not in ("done","recovered") or not branch["text"].startswith(expected + "\n"):
                branch.update(status="recovered", steps=[],
                              text="引文未通过核验，改用教材原文。\n" + "\n".join(rows))
    return branches


def _schedule(courses, minutes, sources, repair_courses=(), question=""):
    pool, summaries, bindings = {}, [], {}
    conflicts = {s["course_id"] for s in _conflicts(sources)}
    shown = set(lesson_agents.exposures(dict(source=sources[0],sources=sources))) if sources else set()
    focused = {s["course_id"] for s in sources}
    for i, c in enumerate(courses):
        cid, mem = c["id"],c["memory"]
        weight = max(mem["weak"].values(),default=0)
        priority = sorted(mem["weak"],key=lambda k:-mem["weak"][k])
        indexed = [(n,s) for n,s in enumerate(sources,1) if s["course_id"] == cid]
        topics = [s for _,s in indexed]
        due = [k for k in mem["due"] if training.ALL_TASKS[k][0] not in shown]
        related = {disciplines.match(t["quote"]) for t in topics} - {None}
        priority.sort(key=lambda k:k not in related)
        matched=next((k for k in priority if k in related),None)
        key = matched or next((disciplines.match(t["quote"]) for t in topics if disciplines.match(t["quote"])),None)
        advice = plan_evidence.advise(question, indexed, key, cid in conflicts)
        # Material linked to a new subject takes precedence over an unrelated
        # past gap in the same course. Never pair a new source with that old goal.
        if topics:
            key = advice.focus
            related = {key} if key else set()
            weight = mem["weak"].get(key, 0)
            if len(focused)==1 and len(courses)>1:
                weight+=3
            due=[k for k in due if k in related]
        else:
            key = next(iter(priority or due),None) or mem.get("revisit")
        donors=[]
        if key and key in related and key not in mem.get("independent",{}):
            donors=[other["course"] for other in courses if other["id"]!=cid
                    and key in other["memory"]["weak"] and key not in mem["weak"]]
        if donors:
            weight+=1
        recurring=[LABELS[k] for k in priority if k in mem.get("recurring",{})]
        goal = training.ALL_TASKS[key][0] if key else advice.goal
        action = advice.title
        if key and not action:
            prerequisites = [p for p in training.ALL_TASKS[key][2] if p not in mem["ready"]]
            action = ("先复习"+LABELS[prerequisites[0]]+"，再练习" if prerequisites else "独立回忆") + LABELS[key]
        reason=advice.gap or "本次目标有教材依据"
        if not topics and key:
            action="按历史记录复习"+LABELS[key]+"，补充本课材料后核对"
            reason="参考历史学习情况，未找到本次教材依据"
        primary = sources[advice.evidence[0] - 1] if advice.evidence else {}
        bindings[cid] = dict(
            topic=advice.topic or LABELS[key], evidence=list(advice.evidence),
            ref=primary.get("ref", ""), goal=goal, focus=key, gap=advice.gap,
        )
        if key in mem.get("recurring",{}):
            reason=f"近 90 天内有 {mem['recurring'][key]} 次作答需要帮助或订正"
        if donors and not advice.title:
            action="换用本课例题，迁移练习"+LABELS[key]
            reason="关联已选课程的薄弱点，未转移掌握成绩"
        elif key in due:
            reason="已到复测时间，开始前仍须重新核验资格"
        relevant_refs = {sources[n-1].get("ref") for n in advice.evidence}
        pending = any(focus in related if focus else ref in relevant_refs
                      for focus, ref in mem.get("recalls", ()))
        if pending:
            weight+=2
            reason="最近的原文自测仍需订正，未改变独立成绩"
            action="先订正原文自测，再"+action
        if topics and cid in repair_courses:
            reason="本次核验发现需要重新确认的结论"
            weight+=2
            action="先核对未通过的结论与教材，再"+action
        summaries.append(dict(course_id=cid,course=c["course"],recall_pending=pending,recurring=recurring,transfer_from=donors,
                              reason=reason,retest_after=None,attempts=mem["attempts"],recent=mem["recent"],
                              sessions=mem.get("sessions", 0),revisit=LABELS.get(mem.get("revisit")),
                              goal=goal,focus=key,pending=mem["pending"],weak=[LABELS[k] for k in priority],action=action))
        pool[cid] = planner.Candidate(cid,"recall",3,1+weight+int(bool(mem.get("revisit")) and not weight),focus=bool(topics),due=bool(due),order=i)
    # A repeated skill in two selected courses gets a transfer exercise
    # instead of two identical assignments.
    assigned=set()
    for item in summaries:
        focus=item["focus"]
        if focus and focus in disciplines.TASKS and (focus,item["action"]) in assigned:
            for variant in ("用不同题设检查{}的适用条件","对比两门课中{}的用法","用反例解释{}的适用边界"):
                proposed=variant.format(LABELS[focus])
                if (focus,proposed) not in assigned:
                    item["action"]=proposed
                    break
        assigned.add((focus,item["action"]))
    selected = planner.solve(pool,minutes)["plan"]
    allocated = {k:3 for k in selected}
    for _ in range(minutes-3*len(selected)):
        winner = max(selected,key=lambda k:pool[k].gain/allocated[k])
        allocated[winner]+=1
    index = {r["course_id"]:r for r in summaries}
    return dict(memory=summaries,
                plan=[dict(course_id=k,course=index[k]["course"],minutes=allocated[k],
                           title=index[k]["action"],**bindings[k])
                      for k in selected],
                deferred=[r["course"] for r in summaries if r["course_id"] not in selected])


async def _dispatch(courses, question, code, minutes, use_model=False, *, native=False, emit=None, ranked=None):
    task = uuid4().hex
    trace = []

    async def step(role, fn, *args):
        start = perf_counter()
        async def work():
            return await asyncio.get_running_loop().run_in_executor(_WORKERS,copy_context().run,fn,*args)
        result = await collaborate(role,"team_"+role,work,task_id=task)
        trace.append(dict(role=role,ms=round(1000*(perf_counter()-start))))
        return result

    sources = ranked if ranked is not None else await step("knowledge",_rank,courses,question)
    selected = roles(question,code)
    local_lesson = bool(seminar.parts(question)) and not native and not use_model
    if local_lesson:
        selected = ["teacher", "practice"] + [s for s in selected if s in ("code", "research")]

    async def branch(role):
        try:
            result = await asyncio.wait_for(step(role,specialize,role,question,code,sources),timeout=BRANCH_TIMEOUT)
        except Exception:
            trace.append(dict(role=role,failed=True))
            result = dict(status="recovered",text="该分支暂不可用，先按课程材料复习。",steps=[])
        return dict(role=role,capability=ROUTES[role],**result)

    from . import team_ai
    client = team_ai.provider
    if local_lesson or (getattr(client, "personal", False) and not use_model):
        client = None
    from .precision import inference
    proof = "teacher" in selected and inference(question,[],condition_pair) is not None
    model = (await team_ai.dispatch(client, task, trace, step, selected, question, code, sources, emit)
             if client is not None and not native and not proof else None)
    if model:
        branches, coordination = model
        selected = [b["role"] for b in branches]
    else:
        branches = await asyncio.gather(*(branch(r) for r in selected))
        coordination = dict(mode="fallback" if client is not None and not proof else "local",
                            waves=[selected], reviewed=False, retried=None)
    checked = await step("validator",_verify,branches,question,sources)
    if native and client is not None:
        from . import native_team
        coordination = await native_team.dispatch(client,task,trace,checked,question,code,sources,emit)
    # Only one additional wave. Never retry on conflicting evidence, and
    # do not count a sequential replan as parallel execution.
    if (sources and "teacher" not in selected and not _conflicts(sources)
            and any(b["role"] == "solve" and b["status"] == "missing" for b in checked)):
        follow_up = await branch("teacher")
        follow_up["steps"].insert(0, "题设不足，先回到教材理解原理，再补充条件。")
        coordination["waves"].append(["teacher"])
        checked.extend(await step("validator", _verify, [follow_up], question, sources))
    repair_courses=set()
    for b in checked:
        if b.get("verified") is False or b["status"]=="recovered":
            if b["role"]=="code":
                repair_courses.update(s["course_id"] for s in sources
                                      if re.search("程序|代码|编程|算法|查找|排序",s["course"]+s["quote"]))
            elif b["role"]=="solve":
                repair_courses.update(sources[c["ref"]-1]["course_id"] for c in _calculations(question,sources))
            else:
                repair_courses.update(s["course_id"] for s in sources)
    plan = await step("planner",_schedule,courses,minutes,sources,repair_courses,question)
    if local_lesson:
        units = next((b.get("units", []) for b in checked if b["role"] == "teacher"), [])
        by_course = {row["course_id"]: row for row in plan["plan"]}
        for summary in plan["memory"]:
            # Bind only verified subquestions in this course, including in the saved history.
            cid = summary["course_id"]
            used = [(i, ref) for i, unit in enumerate(units, 1) if unit["ok"]
                    for ref in unit["refs"] if sources[ref - 1]["course_id"] == cid]
            refs = list(dict.fromkeys(ref for _, ref in used))
            targets = "、".join(dict.fromkeys(str(i) for i, _ in used))
            action = (f"不看答案重做第 {targets} 问，再按教材逐步核对" if used
                      else "补充本课对应条件后再练习" if units else "请把提问拆为每批至多六问")
            summary.update(action=action, goal="", focus=None, transfer_from=[], recall_pending=False,
                           reason="仅安排有本课依据的分问" if used else "缺少可核对的结论")
            if cid in by_course:
                by_course[cid].update(title=action, topic="分问复练" if used else "材料待补充",
                                      evidence=refs, ref=sources[refs[0]-1]["ref"] if used else "",
                                      goal="", focus=None, gap="" if used else summary["reason"])
    return dict(**plan,branches=checked,trace=trace,sources=sources,coordination=coordination,
                parallel=any(len(group)>1 for group in coordination["waves"]))


def _prepare(store, course_id, question, others, minutes, code):
    ids = [course_id,*others]
    if len(ids)>4 or len(set(ids))!=len(ids) or not 3<=minutes<=180 or not 1<=len(question.strip())<=500 or len(code)>4000:
        raise ValueError
    return _snapshot(store, ids)


def run(store, course_id, question, others, minutes, code, *, use_model=False):
    courses = _prepare(store,course_id,question,others,minutes,code)
    data = asyncio.run(_dispatch(courses,question,code,minutes,use_model))
    return _commit(store,courses,data)


def exposed_goals(data):
    # A generated explanation may introduce a different examinable objective.
    # Never persist its prose, nor infer mastery from it.
    rows=list(data["sources"])
    for branch in data.get("branches",[]):
        for unit in branch.get("units", ()):
            rows.extend(dict(quote=t) for t in [unit["answer"], *unit["steps"]])
        rows.extend(dict(quote=t) for t in [branch.get("text",""),*branch.get("steps",[]),
                                          branch.get("native",{}).get("text","")] if t)
    return lesson_agents.exposures(dict(source=rows[0],sources=rows)) if rows else []


def _commit(store, courses, data, preview=False):
    with store.write() as db:
        _guard_independent(db,store.owner)
        for c in courses:
            if _guard(db,store.owner,c["id"]) != (c["course"],c["term"],c["revision"]):
                raise RevisionConflict
            hits = [s for s in data["sources"] if s["course_id"]==c["id"]]
            if hits and not live_study._valid(db,(store.owner,c["id"]),dict(sources=hits)):
                raise RevisionConflict
        now = time_ns()//1000000
        from .team_memory import save
        if not preview:
            visible=set(exposed_goals(data))
            for entry in data["memory"]:
                goal=entry["goal"]
                if not goal:
                    continue
                scope=(store.owner,entry["course_id"])
                last=training._exposures(db,scope).get(goal,0)
                waiting=max(last,now if goal in visible else 0)+training.DAY
                memory=next(c["memory"] for c in courses if c["id"]==scope[1])
                earliest=max(waiting,memory.get("next_review",{}).get(goal,0))
                if earliest>now:
                    entry["retest_after"]=earliest
            save(db, store.owner, courses, data, now)
        goals = exposed_goals(data)
        if goals:
            db.executemany("INSERT INTO team_exposures VALUES(?,?,?) ON CONFLICT(owner,goal) "
                           "DO UPDATE SET exposed_at=max(exposed_at,excluded.exposed_at)",
                           [(store.owner,goal,now) for goal in goals])
    if preview:
        return
    for s in data["sources"]:
        s.pop("digest",None)
    return data


async def _progress(events):
    """Aggregate counters only. First fragment, checks and phase changes never wait."""
    pending={}
    last={}
    while True:
        item=await events.get()
        if item is not None and item.get("kind")=="native_delta":
            key=item["role"],item["stage"]
            row=pending.setdefault(key,dict(kind="native_delta",role=key[0],stage=key[1],chars=0,fragments=0))
            row["chars"]+=item["chars"]
            row["fragments"]+=1
            now=perf_counter()
            if key not in last or now-last[key]>=.08 or row["fragments"]>=16:
                last[key]=now
                yield pending.pop(key)
            continue
        for row in pending.values():
            yield row
        pending.clear()
        if item is None:
            break
        yield item


async def stream(store,course_id,question,others,minutes,code,*,use_model=False,native=False):
    """Only release excerpts or independently checked answers after a fresh guard."""
    from contextlib import suppress
    courses = await asyncio.to_thread(_prepare,store,course_id,question,others,minutes,code)
    start = perf_counter()
    sources = await asyncio.to_thread(_rank,courses,question)
    elapsed = round((perf_counter()-start)*1000)
    if sources:
        await asyncio.to_thread(_commit,store,courses,{"sources":sources[:1]},True)
        yield dict(type="delta",text="教材依据 · "+sources[0]["quote"]+"\n")
    events = asyncio.Queue()
    job = asyncio.create_task(_dispatch(courses,question,code,minutes,use_model,
                                       native=native,emit=events.put_nowait,ranked=sources))
    job.add_done_callback(lambda _:events.put_nowait(None))
    try:
        async for item in _progress(events):
            if item.get("kind")=="checked":
                await asyncio.to_thread(_commit,store,courses,{"sources":sources,"branches":[item]},True)
                from .team_memory import TITLES
                yield dict(type="progress",task=dict(kind="checked",role=item["role"]))
                yield dict(type="delta",text="\n"+TITLES[item["role"]]+" · "+item["text"]+"\n")
            else:
                yield dict(type="progress",task=item)
        data = await job
        data["trace"].insert(0,dict(role="knowledge",ms=elapsed))
        yield dict(type="final",task=await asyncio.to_thread(_commit,store,courses,data))
    finally:
        if not job.done():
            job.cancel()
        with suppress(asyncio.CancelledError):
            await job
