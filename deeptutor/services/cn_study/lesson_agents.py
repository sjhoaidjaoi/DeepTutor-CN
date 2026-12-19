"""Five request-local roles for free questions. No ambient model discovery."""
from collections import Counter
from math import log, sqrt
import re
import unicodedata
from time import perf_counter

from . import long_lesson, coach, disciplines, formula_check, personal, pilot, specialists, training
from .agent_runtime import collaborate

# Installed only inside the separately authorized test server. Never configurable by HTTP.
provider = None
STEPS = ("knowledge", "teacher", "practice", "validator", "planner")
ALIASES = (
    ("价格上涨", "涨价", "提价", "价格升高"), ("需求量", "购买量", "买的人"),
    ("下降", "减少", "降低", "变少"), ("速率", "速度", "快慢"),
    ("不存在","不包含","找不到","未找到"), ("插入索引","插入点","插入位置"),
    ("目标值","target","目标元素"), ("后进先出","先入后出", "先进后出", "lifo", "栈"), ("堆栈", "栈"),
    ("出栈", "弹出", "pop"), ("入栈", "压入", "push"),
    ("先进先出","先入先出","fifo","队列"), ("循环数组","环形数组","环形队列"),
    ("归并排序","归并过程","merge sort"), ("左边界","最左位置","首次出现"),
    ("满栈", "栈满", "容量上限"), ("折半查找", "二分查找", "二分搜索", "binary search"),
    ("下界", "lower_bound", "最左位置"), ("导数", "瞬时变化率", "切线斜率"),
    ("导数为零", "驻点"), ("逆矩阵", "矩阵的逆"), ("可逆", "非奇异"),
    ("链式法则","复合函数","内外层求导"), ("点积","数量积","内积"),
    ("行列式","主对角积"), ("动能","运动能量"), ("合力","牛顿第二定律","加速度"),
    ("动量守恒", "总动量不变"), ("光合作用", "光合过程"), ("机会成本", "放弃的最高收益"),
)


def normalize(s):
    return unicodedata.normalize("NFKC", s).strip().lower()


def features(text):
    text = normalize(text)
    text = re.sub(r"是什么|为什么|怎么做|有哪些|有什么|什么|如何|怎样|怎么|多少|请问|请解释|请讲解", " ", text)
    terms = Counter()
    for i, names in enumerate(ALIASES):
        if any(name in text for name in names):
            terms[f"@{i}"] = 3
    for part in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", text):
        if part.isascii():
            if len(part)>1:
                terms[part] += 1
        else:
            terms.update(part[i:i+2] for i in range(len(part)-1))
    return terms


def _section_match(question, section, quote):
    """Reward the most specific heading, especially when its parent is also in the question."""
    titles = [re.sub(r"^[0-9.]+\s*", "", part) for part in section.split(" / ")]
    if not titles or len(titles[-1])<2 or not titles[-1] in question:
        return 0
    return min(.42, .12 + .14*(len(titles)>1) + .12*(titles[-1] in quote))


def search(question, rows):
    """TF-IDF cosine over character pairs, words and Chinese concept aliases."""
    query = features(question)
    prepared = getattr(rows, "vectors", None)
    if prepared is None:
        documents = [features(row["quote"]) for row in rows]
        df = Counter(k for doc in documents for k in doc)
        if isinstance(rows, personal.Corpus):
            rows.vectors = documents, df
    else:
        documents, df = prepared
    def encode(counts):
        return {k: (1+log(v))*(1+log((1+len(rows))/(1+df[k]))) for k,v in counts.items()}
    q = encode(query)
    norm = max(1, sqrt(sum(n*n for n in q.values())))
    ranked = []
    sections={}
    substantive = {k for k in query if not k.startswith("@")}
    textbook = len(rows)>=500 and any(r.get("section") for r in rows)
    relation=re.search(r"([\u4e00-\u9fff]{2,8})[与和]([\u4e00-\u9fff]{2,10}?)(?:有何|有什么|的关系|如何|之间)",question)
    for row, doc in zip(rows,documents,strict=True):
        if row["quote"].endswith(("？", "?")):
            continue
        section=row.get("section","")
        if section and section not in sections:
            sections[section]=features(section).keys() & query.keys()
        context=sections.get(section,set())
        matches = query.keys() & doc.keys()
        if textbook and len(substantive)>=5 and len(matches | context)<(3 if len(substantive)>=7 else 2) and not any(
                k.startswith("@") or (k.isascii() and len(k)>=3) for k in matches):
            continue
        if context and row.get("formula"):
            ranked.append(dict(row, score=.04))
            continue
        if not matches or (len(query)>=7 and not context and len(matches)==1
                           and not next(iter(matches)).startswith("@") and not next(iter(matches)).isascii()):
            continue
        d = encode(doc)
        score = sum(q[k]*d[k] for k in matches) / (norm*sqrt(sum(n*n for n in d.values())))
        # Prefer substantive prose over table labels sharing one operation.
        score *= .70 if row["quote"].startswith("|") else 1
        if "哪一端" in question or "哪端" in question:
            score *= 1.65 if re.search("栈顶|栈底|队首|队尾|头部|尾端",row["quote"]) else 1
        if context:
            score=min(1.,score+.035*min(len(context),6)+(_section_match(question,section,row["quote"]) if textbook else 0))
        if textbook:
            quote=row["quote"]
            # A running header alone or a short caption is weaker than the corresponding paragraph.
            if len(quote)<=12 and not re.search(r"[0-9=∑]",quote):
                score*=.65
            if relation:
                score*=1.9 if all(k in quote for k in relation.groups()) else .72
            if " / " in section and re.search(r"哪些|几种|哪几类",question):
                score+=.20 if re.search(r"[两二三四五六七八\d]种|分为|包括",quote) else .06
            score=min(score,1.)
        if score >= .035:
            ranked.append(dict(row, score=round(score,5)))
    return sorted(ranked,key=lambda r: -r["score"])


def schedule(minutes, correct=None, *, intent="概念", term=""):
    # Integer allocation; a dedicated remediation slot for errors.
    read = max(1, minutes // (4 if correct is True else 3))
    review = max(1, minutes // (2 if correct is False else 4))
    practice = minutes-read-review
    strategy = {"原因":"标出原因和结果", "概念":"找出定义和适用条件",
                "比较":"列出比较对象和差异", "方法":"标出步骤与约束"}[intent]
    exercise = f"合上教材，复述「{term}」所在的句子" if term else "合上教材复述关键段落"
    return [dict(title=t, minutes=n) for t,n in (
        (strategy,read), (exercise,practice),
        (f"回看「{term}」并重新作答" if correct is False else
         f"用「{term}」自拟新例子" if correct else "核对依据与订正",review))]


def local_explanation(quote, intent):
    # Extract short, checkable relations; keep qualifications in view. Never
    # supply an unstated cause, a reverse implication or missing numeric data.
    line = quote.rstrip("。；.！")
    if "栈顶" in line and "入栈" in line and "出栈" not in line:
        return "入栈时把新元素放到栈顶，原来的栈顶会被它盖住。"
    if "栈顶" in line and "出栈" in line and "入栈" not in line:
        return "非空栈执行出栈时取走栈顶元素，下一层才会露出来。"
    if all(k in line for k in ("栈顶","添加","删除","入栈","出栈")):
        return "两种操作都在栈顶进行。入栈把新元素放到栈顶，出栈先移走这个元素。"
    if "环形数组" in line and "首尾相接" in line:
        return "把队尾移到数组末端后，下一格回到开头，这样可以再次使用前面腾出的空间。"
    if "不包含" in line and "插入索引" in line and "$i$" in line:
        return "目标值不存在时，查找结束后的左指针 i 就是插入位置。把它插在第一个更大的元素之前。"
    if all(k in line for k in ("链式法则","外层","内层","乘")):
        return "先令内层等于 u。对外层求导后，乘上内层对 x 的导数，得到 dy/dx = (dy/du) × (du/dx)。"
    if "平方函数" in line and "导数" in line and "两倍" in line:
        return "对平方函数 y=u² 求导可以得到 2u。把给定的自变量值代入 2u 即可。"
    if "点积" in line and "行" in line and "列" in line:
        return "先取左矩阵的指定行和右矩阵的指定列，逐项相乘，再把各项的积相加。"
    if "动能" in line and "速度" in line and "平方" in line and "质量" in line:
        return "先将带方向的速度平方，再乘质量的一半。速度为零时动能为零，反向运动也不会使动能变负。"
    change = re.fullmatch(r"(?:(.{2,60})，)?([^，]{2,24}?)(?:会使|会导致|导致)([^，]{2,40})", line)
    if change:
        condition = f"先看前提「{change[1]}」。" if change[1] else ""
        return condition + f"从「{change[2]}」推到「{change[3]}」，复述时要保留这个方向。"
    conditional = re.fullmatch(r"(?:当|若|如果)?([^，]{2,30}?)(?:时|的情况下)，(.{2,55})", line)
    if conditional:
        return f"把条件和结果分开看。条件是「{conditional[1]}」，此时「{conditional[2]}」。"
    definition = re.match(r"^([^，。；]{2,20}?)(?:是指|指的是|定义为|表示|是)(.{4,80})$", line)
    if definition:
        return f"理解「{definition[1]}」时，重点是「{definition[2]}」。试着举一个符合这段描述的例子。"
    anchor = cloze(quote)
    if intent == "原因":
        return f"围绕「{anchor}」标出前提和变化。这一段不足以单独解释原因，请对照上下文。"
    if intent == "方法":
        return f"围绕「{anchor}」试做一步，再核对这一步的初始条件和结果。"
    if intent == "比较":
        return f"在相同条件下比较两种情形，找出与「{anchor}」有关的差异。"
    return f"先找到「{anchor}」所在的分句，再用自己的话复述它和其他条件的关系。"


KEY_TERMS = ("栈顶","栈底","入栈","出栈","环形数组","队首","队尾","插入索引","左边界",
             "有序数组","有序数据","归并排序","自变量的两倍","内层导数","速度的平方",
             "点积","合力","动能","动量","行列式","链式法则","平方函数","时间复杂度")


def cloze(text):
    preferred = next((k for k in KEY_TERMS if k in text),None)
    if preferred:
        return preferred
    candidates = re.findall(r"[a-zA-Z0-9]{2,20}|[\u4e00-\u9fff]{2,}", text)
    if not candidates:
        raise ValueError("No cloze")
    # Prefer the defined noun before a definition, otherwise a short result.
    found = re.search(r"([\u4e00-\u9fff]{2,8})(?:是指|称为|定义为|指的是|是|表示|指出)",text)
    term = found[1] if found else candidates[-1][-4:]
    return term


def question_type(text):
    if re.search("区别|对比|不同", text):
        return "比较"
    if re.search("为什么|原因|为何", text):
        return "原因"
    if re.search("定义|什么叫|含义|意义", text):
        return "概念"
    if re.search("怎么|怎样|如何|步骤|计算", text):
        return "方法"
    return "概念"


def exposures(task):
    goals = {task["goal"]} if task.get("goal") else set()
    for row in task.get("sources",[task["source"]]):
        text = row["quote"]
        goals.update(k for k,pat in specialists.TOPICS.items() if re.search(pat,text,re.I))
        goals.update(disciplines.TASKS[k][0] for k,p in disciplines.PATTERNS.items() if re.search(p,text))
    return sorted(goals)


def teaching_mode(text):
    if re.search("错|漏|纠正|不对|误区",text):
        return "诊断纠错"
    if re.search("举例|例子|迁移|换成|改成",text):
        return "变式迁移"
    if re.search("推导|计算|求导|算出|多少|导数",text):
        return "分步推导"
    return {"比较":"对比辨析","原因":"因果分析","概念":"概念辨析","方法":"分步演示"}[question_type(text)]


def allowed(t, rows):
    return provider is not None and provider.allows(t["question"], [r["quote"] for r in rows])


def valid_text(value):
    return (isinstance(value,str) and 4 <= len(value) <= 300 and
            not re.search(r"[<>\x00-\x1f]|https?://|sk-",value,re.I))


async def work(task, rows):
    """Only one role per UI transition. The provider sees no course or identity metadata."""
    started=perf_counter()
    role = task.get("mission",{}).get("roles",STEPS)[len(task["log"])]
    question = task["question"]
    rich = bool(getattr(provider,"personal",False))
    if rich:
        use = bool(task.get("cloud") and not task.get("fallback")
                   and (role=="knowledge" or task.get("vector")))
    else:
        use = (not task.get("fallback") and (role == "knowledge" or task.get("vector", False))
               and allowed(task, rows))
    if task.get("cloud") and not rich:
        use = False
        task.update(fallback=True)
    if role not in {"knowledge","planner"} and task.get("vector") and not use:
        task.update(fallback=True)

    async def execute():
        if role == "knowledge":
            task.update(intent=question_type(question),mode=teaching_mode(question),
                        compact=bool(use and rich and getattr(provider,"compact",False)))
            if rich or not use:
                parts = task.get("mission", {}).get("parts", [])
                for part in parts:
                    part["mode"] = teaching_mode(part["text"])
                hits = coach.cover(task, personal.candidates(task,rows,search),search)
                if conflict:=personal.conflicts(hits):
                    task.update(state="clarify",sources=conflict,source=conflict[0])
                    return "同一规则出现两种表述，已暂停生成并保留双方出处"
                # Resolve explicit computations against the exact supporting rule before paying for ranking.
                fast=bool(use and hits and getattr(provider,"progressive",False)
                          and not task.get("mission",{}).get("parts") and formula_check.compute(question,hits[:3]))
                if use and getattr(provider,"progressive",False):
                    task["mission"].update(progressive=True,parallel=not task["mission"]["first"])
                if hits and use and not fast:
                    hits = coach.cover(task,await personal.select(task,hits,provider),search)
                if not hits:
                    task["state"]="missing"
                    return "请关联包含相关概念的讲义或换个问法"
                hits=hits[:max(3, len(parts))] if parts else personal.prioritize(task,hits[:3])
                task.update(sources=hits,source=hits[0],vector=use and not fast,
                            calculation=None if len(parts) >= 3 else formula_check.compute(question,hits))
                checked=bool(task["calculation"] and getattr(provider,"adaptive",False) and use)
                task["proof_route"]=checked
                task["route"]=("本机复算并由模型独立核验" if checked else
                               "模型分步讲解并交叉核验" if use else
                               "本机分步复算" if task["calculation"] else
                               "多段对照" if len(hits)>1 else "依据原文讲解")
                return f"检索 {len(rows)} 个段落，保留 {len(hits)} 条依据"
            if use:
                docs = await provider.embed([r["quote"] for r in rows])
                query, = await provider.embed([question])
                ranked = pilot.rank(query, dict(enumerate(docs)))
                if not ranked or ranked[0][1] < .35:
                    task["state"] = "missing"
                    return "没有找到足够相关的段落"
                idx, score = ranked[0]
                chosen = dict(rows[idx], score=round(score,5))
            task.update(source=chosen, vector=use)
            return f"已根据{task['intent']}问题检索 {len(rows)} 个段落"
        quote = task["source"]["quote"]
        evidence = dict(问题=personal.query(task),原文=quote)
        if role == "teacher":
            if task.get("proof_route") and use:
                task["outline"]=personal.proof(task["calculation"])
                task["draft"]=task["outline"]["lesson"]
                return "检测到可复算题，已按当前参数生成推导，交给核验角色独立检查"
            if rich and use:
                await personal.teach(task,provider,valid_text)
                return "已按教材分步推导并标出易错点"
            if use:
                answer = await provider.ask("教学员","仅依据原文回答问题。返回 JSON，字段 lesson 为简体中文讲解，"
                                            "不超过 90 字。若证据不足则填空字符串。",evidence)
                if not valid_text(answer.get("lesson")):
                    raise ValueError("Ungrounded")
                task["draft"] = answer["lesson"]
            return "已准备有出处的讲解" if use else "已提取原文要点"
        if role == "practice":
            term = cloze(quote)
            if task.get("mission",{}).get("first"):
                pass
            elif use and task.get("compact"):
                candidate = task.pop("keyword",None)
                if (isinstance(candidate,str) and re.fullmatch(r"\w{2,8}",candidate)
                        and candidate in quote and not any(candidate!=k and candidate in k and k in quote
                                                            for k in KEY_TERMS)):
                    term=candidate
            elif use:
                proposal = await provider.ask("练习员","围绕讲解选择一个适合挖空的原文关键词。返回 JSON，"
                                              "字段 term 必须是原文中连续的 2 至 8 个字，不带标点。",evidence|dict(讲解=task["draft"]))
                term = proposal.get("term")
                if not isinstance(term,str) or not re.fullmatch(r"\w{2,8}",term) or term not in quote:
                    raise ValueError("Invalid span")
            task.update(term=term, blank=quote.replace(term,"____"))
            return "已从课文生成一道原文填空"
        if role == "validator":
            if task["term"] not in quote or task["blank"].replace("____",task["term"]) != quote:
                raise ValueError("Incorrect span")
            if rich and use:
                await personal.verify(task,provider)
                return "已核对推导、引用和原文填空"
            if use:
                verdict = await provider.ask("核验员","核对讲解是否得到原文支持并从原文还原空缺。返回 JSON，"
                                            "字段 ok 为布尔值，answer 只填被替换的原词。", evidence|dict(
                                                讲解=task["draft"],题目=task["blank"]))
                if verdict.get("ok") is not True or verdict.get("answer") != task["term"]:
                    raise ValueError("Rejected")
                task.update(lesson=task["draft"], model=True)
            return "讲解和填空已交叉核验" if use else "已逐字核对引文和填空答案"
        if not task.get("model"):
            task["lesson"] = local_explanation(quote, task["intent"])
            if len(task.get("sources",[]))>1:
                seen=set()
                task["steps"]=[]
                for i,s in enumerate(task["sources"],1):
                    text=local_explanation(s["quote"],task["intent"])
                    if text not in seen:
                        task["steps"].append(dict(text=text,ref=i))
                        seen.add(text)
                if ("栈顶" in quote and "入栈" in quote and "出栈" in quote
                        and task["steps"][0]["text"]==task["lesson"]):
                    task["steps"][0]["text"]="从空栈依次放入 3、9，先试着说出哪一个数在顶端。"
            if (task.get("mode")=="诊断纠错" and ("漏" in question or "只算外层" in question)
                    and any("链式法则" in s["quote"] for s in task["sources"])):
                task["lesson"]="先分清外层函数和内层函数。只求外层导数会漏掉内层的变化率。"
                task["pitfall"]="用 u 代入内层，写出 dy/du 和 du/dx 后相乘。"
            if task.get("mode")=="变式迁移" and "链式法则" in quote:
                task["lesson"]="例如 y=(3x+1)²。把内层设为 u=3x+1，外层是 u²。分别求导后相乘得到 2(3x+1)×3。"
        if calculation:=task.get("calculation"):
            if task.get("model") and task.get("proof_route"):
                pass  # The verified draft already contains the local derivation.
            elif task.get("model"):
                task["steps"].append(dict(text="本机复算 · "+calculation["text"],ref=calculation["ref"]))
            else:
                task["lesson"]=calculation["text"]
                if calculation["skill"]=="chain" and calculation.get("derivation"):
                    task["steps"]=[dict(text=s,ref=calculation["ref"]) for s in calculation["derivation"]]
                    task["pitfall"]="求完外层导数，还要乘内层的导数。"
        task.update(plan=schedule(task["minutes"],intent=task["intent"],term=task["term"]),state="ready")
        coach.personalize(task)
        long_lesson.finish(task, local_explanation, question_type)
        return "已按可用分钟分配学习任务"

    try:
        message = await collaborate(role, "lesson_"+role, execute, task_id=task["id"])
    except Exception as exc:
        if not use:
            raise
        # No network retry. Discard every unverified model output.
        reasons={"knowledge":"语义检索未完成","teacher":"教学稿或引用格式未通过检查",
                 "practice":"填空词未通过检查","validator":"讲解核验未通过","planner":"规划生成异常"}
        reason=reasons[role]
        if isinstance(exc,TimeoutError):
            reason+="（超时）"
        elif type(exc) is ValueError:
            reason={"Rejected":"核验角色不同意当前推导","Blank mismatch":"核验得到的填空词与原文不一致",
                    "Numeric disagreement":"本机复算与讲解数值不一致","Invalid citation":"讲解引用越界"}.get(str(exc),reason)
        task.update(fallback=True, model=False,reason=reason,route="回到本机教学")
        task.pop("draft",None)
        task.pop("outline",None)
        task.pop("lesson",None)
        if "source" in task and role in ("practice","validator"):
            quote = task["source"]["quote"]
            term = cloze(quote)
            task.update(term=term, blank=quote.replace(term,"____"))
        if role == "knowledge":
            return await work(task, rows)
        message = "模型未通过检查，改用本地原文"
    task["log"].append(dict(role=role,message=message,elapsed_ms=round((perf_counter()-started)*1000)))
    if task.get("source"):
        quote = task["source"]["quote"]
        topics = [k for k,pat in specialists.TOPICS.items() if re.search(pat, quote, re.I)]
        skill = disciplines.match(quote)
        if skill and not topics:
            task.update(goal=disciplines.TASKS[skill][0], focus=skill)
        elif len(topics) == 1:
            task["goal"] = topics[0]
            focus = next((k for k, pattern in specialists.FOCUS.items()
                          if training.TASKS[k][0] == topics[0] and re.search(pattern, question+" "+quote)),None)
            if focus:
                task["focus"] = focus
