"""Closed synthetic course benchmark. Input comes exclusively from the pilot corpus."""
from time import monotonic

from .agent_runtime import collaborate
from .pilot import (
    CONTRACT, PASSAGES, QUESTIONS, accept, check_card, example, grounded, rank, vector,
)


async def evaluate(client):
    """The gold labels are used for evaluation and release checks, never as prompt hints."""
    docs = await collaborate("knowledge", "index", lambda: client.embed(list(PASSAGES.values())))
    index = dict(zip(PASSAGES, map(vector, docs), strict=True))
    intents = await collaborate("planner", "route", lambda: client.ask(
        "规划员", "按问题顺序返回 intents 字符串数组。每题选择最符合的资料编号，不相关则填 none。",
        dict(资料=PASSAGES, 问题=[q for q, _ in QUESTIONS])))
    routes = intents.get("intents")
    if not isinstance(routes, list) or len(routes) != len(QUESTIONS):
        raise ValueError("Bad intent count")
    results = []
    for i, (query, expected) in enumerate(QUESTIONS):
        started = monotonic()
        intent = routes[i]
        if not isinstance(intent, str) or intent not in (*PASSAGES, "none"):
            intent = "invalid"
        embedded, = await collaborate("knowledge", "retrieve", lambda: client.embed([query]))
        ranking = rank(embedded, index)
        labels = [name for name, _ in ranking]
        accepted = accept(intent, ranking)
        row = dict(id=i, intent=intent, query=embedded, first=labels[0], top3=labels[:3],
                   accepted=accepted, score=round(ranking[0][1], 5))
        results.append(row)
        if expected != "none":
            # The same question and full corpus go to an independent single-call baseline.
            control = await client.ask("独立答疑员", "选出最匹配的资料编号 focus，逐字引用 quote，给出 60 字内讲解 lesson。",
                                       dict(问题=query, 资料=PASSAGES))
            row["baseline"] = control.get("focus") == expected and valid_quote(control, expected)
        if accepted:
            try:
                card = await teach(client, query, intent)
            except InvalidCard:
                row["discarded"] = True
            else:
                if intent == expected:
                    row["card"] = card
        row["elapsed_ms"] = round(1000*(monotonic()-started))
    return dict(contract=CONTRACT, documents=index, cases=results)


class InvalidCard(ValueError):
    pass


def valid_quote(result, focus):
    quote = result.get("quote")
    return (isinstance(quote, str) and 6 <= len(quote.strip()) <= 100 and quote in PASSAGES[focus]
            and isinstance(result.get("lesson"), str) and 6 <= len(result["lesson"]) <= 200)


async def teach(client, query, focus):
    evidence = dict(问题=query, 原文=PASSAGES[focus])
    teacher = await collaborate("teacher", "teach", lambda: client.ask(
        "教师", "只据原文回答。quote 逐字复制一句原文，lesson 用简体中文讲解原因，限 60 字。不写链接、代码或标记。",
        evidence))
    if not valid_quote(teacher, focus):
        raise InvalidCard
    lesson = {key: teacher[key] for key in ("lesson", "quote")}
    proposal = await collaborate("practice", "select", lambda: client.ask(
        "练习设计员", "根据原文与讲解选择练习条件。严格输出 JSON 对象，字段名为 focus、n、review。"
        "focus 须从 pop 空弹、mixed 交替、full 满栈、"
        "duplicates 重复、empty 空数组、beyond 超上界中选一个英文键。另给整数 n 在20到90之间用于构造例题，"
        "以及针对该条件的一句复习方法 review，限 40 个汉字，只写中文，不写代码或不等号。", evidence | lesson))
    card = lesson | {k: proposal.get(k) for k in ("focus", "n", "review")}
    try:
        drill = check_card(focus, card)
    except ValueError as e:
        raise InvalidCard from e
    verdict = await collaborate("validator", "verify", lambda: client.ask(
        "核验员", "核查引用、讲解、复习建议和例题与原文的一致性。返回布尔值 ok。独立解题，"
        "answer 必须为字符串，只写最终数字或按顺序的弹出值（英文逗号分隔，空为 EMPTY）。",
        evidence | card | dict(例题=drill["prompt"])))
    if verdict.get("ok") is not True or str(verdict.get("answer", "")).replace(" ", "") != drill["answer"]:
        raise InvalidCard
    return card


async def recover(client, data):
    """Inspect missing evidence once. The reranker sees no score, original intent or label."""
    for row in data["cases"]:
        if row["intent"] not in PASSAGES or "card" in row or "rerank" in row:
            continue
        query, expected = QUESTIONS[row["id"]]
        ranking = rank(row["query"], data["documents"])
        choices = {k: PASSAGES[k] for k, _ in sorted(ranking[:3])}
        started = monotonic()
        decision = await collaborate("knowledge", "rerank", lambda: client.ask(
            "资料复核员", "判断哪段原文最能解答问题，包括结构相同的生活类比。"
            "返回 focus（最佳段落英文编号，不匹配则 none）和 quote（逐字完整复制所选段落，含标点）。",
            dict(问题=query, 段落=choices)))
        row["rerank"] = {k: decision.get(k) for k in ("focus", "quote")}
        row["accepted"] = grounded(row, ranking)
        if row["accepted"]:
            try:
                card = await teach(client, query, row["intent"])
            except InvalidCard:
                row["discarded"] = True
            else:
                if row["intent"] == expected:
                    row["card"] = card
                    row.pop("discarded", None)
        row["recheck_ms"] = round(1000*(monotonic()-started))
    return data


async def guided(client, data):
    """Constrained exercise design. Independent verification sees no local answers."""
    pending = []
    for row in data["cases"]:
        if not row.get("discarded") or not row.get("accepted") or "card" in row:
            continue
        focus = row["intent"]
        if not grounded(row, rank(row["query"], data["documents"])):
            continue
        i = row["id"]
        if i not in (0, 2, 6) or focus not in ("pop", "mixed"):
            raise ValueError("Not part of the measured gaps")
        n = 34 + i
        drill = example(focus, n)
        evidence = dict(问题=QUESTIONS[i][0], 原文=PASSAGES[focus], 练习=drill["prompt"])
        started = monotonic()
        result = await collaborate("teacher", "coach", lambda: client.ask(
            "栈教学员", "用中文回答问题，必要时说明生活类比对应关系。只输出 lesson 讲解和 review 练习方法，"
            "各 10 到 40 个汉字，不含代码、换行和练习答案。", evidence))
        row["guided_ms"] = round(1000*(monotonic()-started))
        card = dict(focus=focus, n=n, quote=PASSAGES[focus], lesson=result.get("lesson"),
                    review=result.get("review"))
        try:
            check_card(focus, card)
        except ValueError:
            row["guided_failure"] = "format"
            continue
        pending.append((row, card, drill, evidence | dict(讲解=card["lesson"], 方法=card["review"])))
    if not pending:
        return data
    verdict = await collaborate("validator", "inspect", lambda: client.ask(
        "独立验证员", "逐条核对讲解和方法与原文的相符性，并独立解练习。返回 JSON 对象，键为 rows，值为与输入等长同序的数组。"
        "每项仅含 ok 布尔值和 answer 字符串。若问各次弹出，按顺序写所有弹出值，用英文逗号分隔，"
        "空标记为 EMPTY。若问栈顶，仅写最后栈顶数字。", [x[3] for x in pending]))
    rows = verdict.get("rows")
    if not isinstance(rows, list) or len(rows) != len(pending):
        raise InvalidCard
    for (row, card, drill, _), result in zip(pending, rows, strict=True):
        if (result.get("ok") is True and str(result.get("answer", "")).replace(" ", "") == drill["answer"]
                and card["focus"] == QUESTIONS[row["id"]][1]):
            row["card"] = card
            row["bounded_example"] = True
            row.pop("discarded")
        else:
            row["guided_failure"] = "verdict"
    return data


def metrics(data):
    rows = data["cases"]
    positives = [r for r in rows if QUESTIONS[r["id"]][1] != "none"]
    negatives = [r for r in rows if QUESTIONS[r["id"]][1] == "none"]
    return dict(samples=len(rows), relevant=len(positives), unrelated=len(negatives),
                intent=sum(r["intent"] == QUESTIONS[r["id"]][1] for r in rows),
                top1=sum(r["first"] == QUESTIONS[r["id"]][1] for r in positives),
                top3=sum(QUESTIONS[r["id"]][1] in r["top3"] for r in positives),
                refused=sum(r["intent"] == "none" and not r["accepted"] for r in negatives),
                grounded=sum(r["accepted"] and r["intent"] == QUESTIONS[r["id"]][1]
                             for r in positives),
                verified=sum("card" in r for r in positives),
                baseline_quote=sum(r["baseline"] for r in positives))
