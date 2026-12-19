"""Bounded, evidence-linked subgoals for one course turn.

A draft is accepted only as a complete set. Never put answers in mission:
mission is also visible while taking a quiz.
"""
import re

from . import formula_check, open_practice


def parts(task):
    goals = task.get("mission", {}).get("parts", [])
    return goals if len(goals) >= 3 else []


def _items(task):
    for part in parts(task):
        source = task["sources"][part["ref"] - 1]
        yield part, source, formula_check.compute(part["text"], [source])


# Trigger on both the question and its own source. A neighbouring paragraph
# with similar keywords is insufficient. Each tuple gives required propositions
# and a bounded explanation for the planner to use after a rejection.
_RELATIONS = (
    ("平方函数", "两倍", "导数", (r"导数|求导", r"两倍|二倍|2倍|2[ux]"),
     "平方函数的导数是自变量的两倍。以 u 为自变量，平方求导得 2u。"),
    ("链式法则", "乘以", "漏乘|只求|只算", (r"内层|内函数", r"漏|忽略|遗漏|缺|变化率|少|违背"),
     "只算外层导数得到的是相对于内层变量的变化率。还要乘内层对原变量的导数。"),
    ("链式法则", "乘以", "链式|复合|内层", (r"内层|内函数", r"乘|积|×"),
     "把内层记作 u，先对外层求导，再乘内层导数，即 dy/dx = (dy/du) × (du/dx)。"),
    ("点积", "求和", "求和|相乘|对应元素", (r"乘|积", r"求和|相加|累加|加总|点积|内积"),
     "指定位置的元素是行向量与列向量的点积。每对对应分量贡献一个乘积，把所有乘积相加才是这个元素。"),
    ("矩阵乘法", "点积", "左矩阵|右矩阵|选择", (r"左.{0,10}行", r"右.{0,10}列"),
     "求乘积第 i 行第 j 列的元素，就选左矩阵第 i 行与右矩阵第 j 列。两组分量个数必须相同。"),
    ("转置", "交换", "转置", (r"行", r"列", r"交换|互换|对调|变为|变成"),
     "转置把行变成列、列变成行。原来第 i 行第 j 列的元素移到第 j 行第 i 列。"),
    ("单位矩阵", "都是一", "主对角", (r"对角", r"(?:为|是|等于|=)[一1](?![0-9.])"),
     "单位矩阵的主对角元素都等于一，沿主对角线逐项核对即可。"),
    ("动能", "非负", "负速度|纠正|纠错", (r"平方|²", r"非负|不.{0,4}负|大于等于零"),
     "速度反向只改变符号，平方后符号消失。质量为正时动能非负，速度为零时动能为零。"),
    ("动能", "除以二", "动能", (r"质量|m", r"平方|²", r"一半|半数|二分之一|除以[二2]|/2|½|0\.5"),
     "动能等于质量与速度平方乘积的一半。固定速度时它与质量成正比，固定质量时它与速度平方成正比。"),
    ("速度", "方向", "速度.*方向|负速度|正负", (r"方向|反向", r"负", r"反|逆"),
     "先选正方向。速度为正表示沿正方向运动，速度为负表示沿相反方向运动，零速度表示此刻静止。"),
    ("动量", "乘积", "动量", (r"质量", r"速度", r"乘|积|×"),
     "动量等于质量乘以速度。质量为正时，动量和速度方向一致，计算时保留速度的正负号。"),
)


def _relation(question, quote):
    for keyword, support, intent, required, explanation in _RELATIONS:
        if keyword in quote and support in quote and re.search(intent, question):
            return required, explanation
    return (), None


def _verify_piece(text, quote, calculation, agents, question=""):
    if not agents.valid_text(text) or not agents.features(quote).keys() & agents.features(text).keys():
        raise ValueError("Claim has no matching evidence")
    compact = re.sub(r"\s+", "", text)
    if not calculation and re.search(
        r"(?:(?:答案|结果|结论|数值|得数|最终值)(?:是|为|等于|[=＝:：])?|(?:最终|故|所以|因此|可)得(?:到|出)?)"
        r"[+负−-]?[零一二三四五六七八九十百千万\d]", compact
    ):
        raise ValueError("Unverified numeric conclusion")
    required, _ = _relation(question, quote)
    if any(not re.search(rule, compact) for rule in required):
        raise ValueError("Missing relation")
    if "动能" in quote and re.search(open_practice._REST_ERROR, compact):
        raise ValueError("Contradiction in subgoal")
    contradictions = (
        ("动能非负", r"(?:动能|能量)(?:是|为|变为|小于)(?:负|零以下)|动能恒正"),
        ("链式法则", r"(?:应当|要|直接|可以|应|需要)相加|无需乘|不用乘|相乘是错误"),
        ("点积", r"无需求和|不用求和|不必求和|左列右行|左矩阵.{0,4}列.{0,6}右矩阵.{0,4}行"),
        ("动量", r"质量除以速度|速度除以质量|速度的?平方"),
        ("选定方向", r"(?:负速度|速度为负)(?:表示|说明|代表)(?:沿|沿着)?正方向|速度为负.{0,5}与正方向相同|速度为正表示反方向"),
        ("后进先出", r"(?:遵循|特点是|采用)先进先出"),
    )
    # Only discount the proposition inside an explicit rejection. Any second
    # conflicting assertion in the same sentence still vetoes the draft.
    assertions = re.sub(
        r"(?:不意味着|不代表|并非|不等于|不能推出|不能说)(?:动能|能量)(?:是|为)负(?:值|数)?"
        r"|[“「]?动能为负[”」]?(?:的说法)?(?:是错误的|不成立|不正确|是错的)",
        "", text,
    )
    if any(term in quote and re.search(pattern, assertions) for term, pattern in contradictions):
        raise ValueError("Contradiction in subgoal")
    if calculation:
        values = re.findall(r"(?:答案|结果|导数|动能|点积|乘积)(?:为|是|等于|=)\s*([−-]?\d+(?:\.\d+)?)", text)
        if not values or any(float(v.replace("−", "-")) != calculation["value"] for v in values):
            raise ValueError("Wrong or absent subgoal result")


def checked_prefix(task, draft, agents):
    """Only release long subanswers whose end marker and evidence are known."""
    ends = list(re.finditer("[①②③④⑤⑥⑦⑧⑨]", draft))
    if len(ends) < 2 or not draft.startswith("①"):
        return ""
    i = len(ends) - 1
    if i >= len(parts(task)) or "".join(m[0] for m in ends) != "①②③④⑤⑥"[:i+1]:
        raise ValueError("Incomplete or reordered subgoals")
    prefix = draft[:ends[-1].start()]
    # Prefixes can have fewer than three parts, so use the same full-task iterator.
    for sentence, (part, source, calc) in zip(re.split("[①②③④⑤⑥]", prefix)[1:], _items(task)):
        _verify_piece(sentence.strip(), source["quote"], calc, agents, part["text"])
    return prefix


def check(task, draft, agents):
    expected = parts(task)
    markers = re.findall("[①②③④⑤⑥⑦⑧⑨]", draft)
    if markers != list("①②③④⑤⑥"[:len(expected)]) or not draft.startswith("①"):
        raise ValueError("Incomplete or reordered subgoals")
    pieces = re.split("[①②③④⑤⑥]", draft)[1:]
    steps = []
    for sentence, (part, source, calculation) in zip(pieces, _items(task), strict=True):
        sentence = sentence.strip()
        _verify_piece(sentence, source["quote"], calculation, agents, part["text"])
        steps.append(dict(text=calculation["text"] if calculation else sentence, ref=part["ref"]))
    return dict(lesson=draft, steps=steps, pitfall="逐项对照原文，检查条件和推导能否对应。")


def finish(task, explain, intent):
    goals = parts(task)
    if not goals:
        return
    if not task.get("model"):
        steps = []
        for part, source, calculation in _items(task):
            _, supported = _relation(part["text"], source["quote"])
            explanation = supported or explain(source["quote"], intent(part["text"]))
            if calculation:
                explanation = calculation["text"]
            elif supported:
                pass
            elif part["mode"] == "诊断纠错":
                explanation = "先核对这个条件。" + explanation
            elif explanation.startswith(("先找到", "围绕", "在相同条件")):
                explanation = "可核对的原文为“" + source["quote"] + "” 这一问还需要补充推导依据。"
            steps.append(dict(ref=part["ref"], text=explanation))
        task.update(steps=steps, lesson=f"把问题拆为 {len(goals)} 步，逐项核对教材。")
    elif task.get("mission", {}).get("progressive"):
        # Retain the original answer for follow-ups. Show the source alongside each claim.
        task["steps"] = [
            dict(ref=part["ref"], text=f"第 {i} 问 · " + (calc["text"] if calc else source["quote"]))
            for i, (part, source, calc) in enumerate(_items(task), 1)
        ]
    priorities = [i for i, p in enumerate(goals, 1) if p["mode"] == "诊断纠错"]
    task["plan"][1]["title"] = (
        f"先独立重做第 {priorities[0]} 问，再复述其他结论" if priorities
        else f"合上教材，依次复述 {len(goals)} 个子问题的结论"
    )
