"""Evidence-bound mini lessons for independent questions, comparisons and worked examples."""
import re

from . import lesson_agents, lesson_math

_COMPARE = re.compile(
    r"^(?:请)?(?:比较|对比|解释|说说)?([\w -]{2,20}?)(?:和|与|及)([\w -]{2,20}?)"
    r"(?:之间)?(?:的|有何|有什么|有哪些)?(?:不同|区别|差异)[？?。]?$"
)


def parts(question):
    text = question.strip()
    comparison = _COMPARE.fullmatch(text)
    if comparison:
        return list(comparison.groups())
    chunks = [re.sub(r"^\s*(?:第?[一二三四五六\d]+[.、．)]|[（(]\d+[）)])\s*", "", x.strip())
              for x in re.split(r"[?？]+\s*|[\n；;]+(?=\s*(?:[（(]\d|第?[一二三四五六\d]+[.、．)]))", text)
              if x.strip()]
    # Preserve the established formula pipeline and its independent solver.
    if chunks and all(re.search(r"求导|导数|计算|多少|求解", piece)
                      and not lesson_math.topic(piece) for piece in chunks):
        return []
    if len(chunks) > 1 and not any(k in text for k in ("Dijkstra", "迪杰斯特拉", "原子更新")):
        return chunks
    if lesson_math.topic(text):
        return [text]
    return []


def subject(q):
    if name := lesson_math.topic(q):
        return name
    return re.sub(r"(?:是什么意思|是什么|指什么|的定义|有哪些|有什么作用|如何理解|为什么|怎么理解|的含义)$", "",
                  re.sub(r"^(?:请|什么是|解释一下|解释|讲解|介绍|说明|分析|如何理解|什么叫)+", "", q)).strip()


def gather(questions, courses, rank):
    """Assign passage numbers after merging hits, never across owners or courses."""
    if len(questions) > 6:
        return []
    found = {}
    for n, q in enumerate(questions):
        key = subject(q)
        if len(key) < 2:
            continue
        rows = rank(courses, key)
        rows.sort(key=lambda s: (key.lower() not in s["quote"].lower(), -s.get("score", 0)))
        for row in rows[:4]:
            token = row["course_id"], row["ref"], row["quote"]
            entry = found.setdefault(token, dict(row, parts=[]))
            entry["parts"].append(n)
    return list(found.values())


def _gap(question, reason, refs=()):
    return dict(question=question, ok=False, refs=list(refs), answer=reason, steps=[])


def unit(q, indexed):
    name = lesson_math.topic(q)
    key = subject(q)
    candidates = [(i, s["quote"]) for i, s in indexed
                  if not s["quote"].endswith(("？", "?")) and len(key) >= 2
                  and key.lower() in s["quote"].lower()]
    if name:
        if any(lesson_math.disputed(name, text) for _, text in candidates):
            return _gap(q, "依据中有适用条件限制或矛盾，请先核对原文。", [i for i, _ in candidates])
        refs = [i for i, text in candidates if lesson_math.supports(name, text)]
        if not refs:
            return _gap(q, f"请补充包含{name}的公式或方法及适用条件的教材段落。")
        try:
            answer, steps, drill = lesson_math.solve(name, q)
        except ValueError as exc:
            return _gap(q, str(exc), refs)
        return dict(question=q, ok=True, refs=refs[:1], answer=answer, steps=steps,
                    drill=dict(prompt=drill[0], answer=drill[1]))
    from .precision import inference
    from .team import _calculations, _solution, _conflicts, condition_pair
    rows = [s for _, s in indexed]
    relevant = {i for i, _ in candidates}
    conflict = _conflicts([s for i, s in indexed if i in relevant])
    if conflict:
        return _gap(q, "材料的说法冲突，请先核对原文。", [i for i, s in indexed if s in conflict])
    proof = inference(q, rows, condition_pair)
    if proof is not None:
        # The graph numbers edges in this question's subset. Display the shared numbering.
        refs = [indexed[n-1][0] for n in proof["evidence"]]
        if proof["status"] != "done":
            return _gap(q, proof["text"], refs)
        steps = [re.sub(r"^依据 (\d+)，", lambda m: f"依据 {indexed[int(m[1])-1][0]}，", step)
                 for step in proof["steps"]]
        return dict(question=q, ok=True, refs=list(dict.fromkeys(refs)), answer=proof["text"],
                    steps=steps, drill=dict(prompt="不看推导，写出每一步成立的条件。能否直接反向推出起点？",
                                            answer=proof["text"]+"。反向推理需要额外依据。"))
    calcs = _calculations(q, rows) if indexed else []
    if calcs:
        return dict(question=q, ok=True, refs=[indexed[c["ref"] - 1][0] for c in calcs],
                    answer=_solution(calcs), steps=[v for c in calcs for v in c.get("derivation", [])],
                    drill=dict(prompt="遮住讲解，重新代入题设并核对结果。", answer=_solution(calcs)))
    if not candidates or len(key) < 2:
        return _gap(q, "没有找到对应材料，请补充概念定义或把条件写得更具体。")
    definitions = []
    for i, quote in candidates:
        match = re.search(re.escape(key) + r"(?:是指|指的是|定义为|指|表示|是)([^。；!?？]{3,140})", quote, re.I)
        if match:
            definitions.append((i, match[1].strip()))
    if definitions:
        if len(set(text for _, text in definitions)) > 1:
            return _gap(q, "教材给出了不同表述，请先对照各自的适用范围。", [i for i, _ in definitions])
        i, meaning = definitions[0]
        return dict(question=q, ok=True, refs=[i], answer=f"{key}指{meaning}。",
                    steps=[f"识别关键词「{key}」，再抓住定义中的限定「{meaning}」。",
                           "举一个符合限定的例子，再删去一个必要条件，检查是否仍符合定义。"],
                    drill=dict(prompt=f"哪一个概念符合这个定义？{meaning}", answer=key))
    i, quote = candidates[0]
    if len(quote) < len(key) + 6 or re.search(r"求|计算|证明|推导", q):
        return _gap(q, "找到了相关原文，但不足以推出所求结论。", [i])
    pair = condition_pair(quote)
    if pair:
        premise, effect = pair
        return dict(question=q, ok=True, refs=[i], answer=f"在「{premise}」的条件下，可推出「{effect}」。",
                    steps=["先检查前提是否成立。", "仅凭这个推论，不能从结果反推唯一原因。"],
                    drill=dict(prompt=f"如果{premise}，教材给出的结果是什么？", answer=effect))
    try:
        term = lesson_agents.cloze(quote)
        explanation = lesson_agents.local_explanation(quote, lesson_agents.question_type(q))
    except ValueError:
        return _gap(q, "仅有片段，暂缺足够的定义或条件。", [i])
    return dict(question=q, ok=True, refs=[i], answer=explanation,
                steps=["对照原句，保留范围和限定词。", quote],
                drill=dict(prompt=quote.replace(term, "____"), answer=term))


def branch(role, question, sources):
    questions = parts(question)
    if len(questions) > 6:
        return dict(status="missing", verified=False, text="一次最多拆解六问，请分批提问。", steps=[])
    units, drills = [], []
    for index, q in enumerate(questions):
        indexed = [(i, s) for i, s in enumerate(sources, 1) if index in s.get("parts", [0])]
        row = unit(q, indexed)
        if drill := row.pop("drill", None):
            drills.append(dict(**drill, number=index+1, refs=row["refs"]))
        units.append(row)
    total = len(units)
    count = sum(row["ok"] for row in units)
    if role == "practice":
        return dict(status="done" if drills else "missing", drills=drills, steps=[],
                    text=f"随堂自测 · {len(drills)} 题。先独立作答，再展开参考，不计入复测成绩。"
                    if drills else "待补齐题设或材料后再练习。")
    refs = sorted({ref for row in units if row["ok"] for ref in row["refs"]})
    text = f"已按教材讲解 {count}/{total} 问。"
    if count < total:
        text += "其余问题请先补充条件或材料。"
    elif _COMPARE.fullmatch(question.strip()):
        text += "对照两项的定义，看清各自描述的对象和适用条件。"
    return dict(status="done" if count else "missing", verified=count == total, evidence=refs,
                text=text, steps=[], units=units)
