"""Public synthetic material and pure checks. Never calls a provider from the Web app."""
from __future__ import annotations

import hashlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re

from . import bank

CHAT = "qwen3.7-plus"
EMBED = "text-embedding-v4"
DIM = 1024
PASSAGES = {
    "pop": "栈中没有元素时，弹出操作返回空标记，栈仍为空。每次弹出都要按顺序记录结果。",
    "full": "顺序栈达到容量上限后，压入新元素会失败，原来的栈顶保持不变。",
    "mixed": "栈按后进先出处理。查看栈顶只读不删，弹出会移除栈顶，交替执行时需逐步更新。",
    "duplicates": "二分查找升序数组的下界时，遇到相等元素仍要向左收缩，保留最左边的重复值。",
    "empty": "二分查找空数组时，初始区间左右端点都为零，无需读取元素，插入位置是零。",
    "beyond": "用二分查找下界时，若目标大于所有数，插入位置等于数组长度，不应再访问该位置。",
}
QUESTIONS = (
    ("一个元素也没有时再出栈，会发生什么？", "pop"),
    ("顺序栈已经装不下了，再压入会覆盖原来的值吗？", "full"),
    ("先看一眼栈顶再弹出，少了几个元素？", "mixed"),
    ("有序表里好几个值一样，怎么定位第一个？", "duplicates"),
    ("有序表没有任何数，找插入点还要读几次数组？", "empty"),
    ("查的数比末项还大，下界索引在哪里？", "beyond"),
    ("碗已经全部取走了，再从这摞碗顶部取一次，该怎么记录？", "pop"),
    ("按分数升序排好名次，怎样找到并列同分最靠前的下标？", "duplicates"),
    ("如何计算矩阵的行列式？", "none"),
    ("怎么用英语准备一份简历？", "none"),
)
CONTRACT = hashlib.sha256(json.dumps(
    [CHAT, EMBED, DIM, "cosine-v1", PASSAGES, QUESTIONS], ensure_ascii=False
).encode()).hexdigest()


def vector(raw):
    if (not isinstance(raw, list) or len(raw) != DIM or
            any(type(v) not in (float, int) or not math.isfinite(v) for v in raw)):
        raise ValueError("Invalid vector")
    norm = math.hypot(*raw)
    if not math.isfinite(norm) or norm < 1e-10:
        raise ValueError("Invalid norm")
    return [v / norm for v in raw]


def rank(query, documents):
    x = vector(query)
    rows = [(name, math.fsum(a*b for a, b in zip(x, vector(doc), strict=True)))
            for name, doc in documents.items()]
    return sorted(rows, key=lambda row: -row[1])


def accept(intent, rows):
    return bool(intent in PASSAGES and rows and rows[0][0] == intent and
                rows[0][1] >= 0.35 and (len(rows) == 1 or rows[0][1] - rows[1][1] >= 0.01))


def grounded(result, ranking):
    """Require agreement with a blind reranker when simple retrieval is inconclusive."""
    intent = result["intent"]
    if "rerank" not in result:
        return accept(intent, ranking)
    decision = result["rerank"]
    return (intent in PASSAGES and decision["focus"] == intent and
            decision["quote"] == PASSAGES[intent] and
            any(k == intent and score >= 0.35 for k, score in ranking[:3]))


def example(focus, n):
    """The model chooses parameters, never executable instructions or a grading key."""
    from .specialists import reference

    if type(n) is not int or not 20 <= n <= 90:
        raise ValueError("Parameter out of range")
    if focus in {"pop", "mixed", "full"}:
        ops = {
            "pop": f"push({n}), pop(), pop()",
            "mixed": f"push({n}), push({n+1}), top(), pop(), top()",
            "full": f"push({n}), push({n+1}), push({n+2}), top()",
        }[focus]
        item = dict(ops=ops, rule="pops" if focus == "pop" else "stack")
        if focus == "full":
            item["capacity"] = 2
        prompt = ("容量为 2，" if focus == "full" else "") + "从空栈依次执行 " + ops
        prompt += "。各次弹出结果是什么？空标记记作 EMPTY。" if focus == "pop" else "。最后看到的栈顶是多少？"
    else:
        values, rule = {
            "duplicates": ([n-1, n, n, n+1], "hit"),
            "empty": ([], "reads"),
            "beyond": ([n-4, n-2, n-1], "exit"),
        }[focus]
        item = dict(array=values, target=n, rule=rule)
        prompt = f"在 {values} 中查找 {n} 的下界。从 0 开始计数，插入位置是多少？"
    answer, trace = bank.solve(item)
    if answer != reference(item) or any(item == bank.item_for(focus, r) for r in bank.ROLES):
        raise ValueError("Example failed verification")
    return dict(prompt=prompt, answer=answer if "ops" in item else answer.split(",")[0], trace=trace)


def check_card(focus, card):
    if not isinstance(card, dict) or set(card) != {"quote", "lesson", "n", "review", "focus"}:
        raise ValueError("Invalid fields")
    if focus not in PASSAGES or card["focus"] != focus:
        raise ValueError("Wrong focus")
    for k in ("quote", "lesson", "review"):
        v = card[k]
        if (not isinstance(v, str) or not 6 <= len(v.strip()) <= 220 or
                not re.search(r"[\u4e00-\u9fff]", v) or
                re.search(r"https?[:/]|sk-|[<>\x00-\x1f]", v, re.I)):
            raise ValueError("Invalid content")
    if card["quote"] not in PASSAGES[focus]:
        raise ValueError("Unknown quote")
    return example(focus, card["n"])


@lru_cache(maxsize=1)
def _snapshot(raw):
    return json.loads(raw)


def sample(text, *, page=None):
    """Read an explicitly enabled, isolated replay. No course input leaves this function."""
    file = os.getenv("DEEPTUTOR_CN_PILOT_FILE")
    if not file:
        return None
    try:
        i = next(i for i, (q, _) in enumerate(QUESTIONS) if text.strip() == q)
        path = Path(file)
        if not path.is_absolute() or path.stat().st_size > 2_000_000:
            return None
        raw = path.read_bytes()
        data = _snapshot(raw)
        if data["contract"] != CONTRACT or data["origin"] not in ("simulation", "bailian"):
            return None
        if data["origin"] == "bailian" and (
                hashlib.sha256(raw).hexdigest() != os.getenv("DEEPTUTOR_CN_PILOT_SHA256")):
            return None
        result = data["cases"][i]
        if result["id"] != i or set(data["documents"]) != set(PASSAGES):
            return None
        # Bind document vectors to exact normalized paragraphs, not filenames or
        # course IDs. A user-edited paragraph cannot inherit another embedding.
        documents = data["documents"]
        if page is not None:
            compact = "".join(page.split())
            documents = {k: v for k, v in documents.items() if PASSAGES[k] in compact}
        ranking = rank(result["query"], documents)
        if not grounded(result, ranking):
            return None
        focus = result["intent"]
        card = result["card"]
        drill = check_card(focus, card)
        clarification = ("从非空栈先看一次栈顶，再弹出一次，共少一个元素。查看只读，弹出才移除。"
                         if focus == "mixed" else "")
        return dict(case=i, focus=focus, lesson=card["lesson"], review=card["review"], clarification=clarification,
                    quote=card["quote"], example=drill, origin=data["origin"],
                    score=round(dict(ranking)[focus], 4))
    except (StopIteration, OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, RecursionError):
        return None
