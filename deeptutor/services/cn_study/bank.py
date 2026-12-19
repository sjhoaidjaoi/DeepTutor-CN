"""Versioned teaching items. The evaluation set is never loaded by the app."""

from copy import deepcopy
from hashlib import sha256
import json
import re
import unicodedata

from . import disciplines

VERSION = 1
POP_VERSION = 2


def version(condition):
    return POP_VERSION if condition == "pop" else VERSION



ROLES = ("lesson", "practice", "transfer")


def _search(values, target, rule):
    return {"array": values, "target": target, "rule": rule}


def _stack(ops, capacity=None):
    return {"ops": ops, "rule": "stack", **({"capacity": capacity} if capacity else {})}


_ITEMS = {
    "duplicates": (
        _search([1, 2, 2, 5], 2, "hit"),
        _search([3, 3, 3, 8, 10], 3, "hit"),
        _search([-5, -2, 0, 4, 4], 4, "hit"),
    ),
    "beyond": (
        _search([2, 6, 8], 11, "exit"),
        _search([-1], 0, "exit"),
        _search([0, 2, 2, 7], 8, "exit"),
    ),
    "empty": (
        _search([], 7, "hit"),
        _search([], 0, "exit"),
        _search([], -1, "reads"),
    ),
    "pop": (
        _stack("push(8), pop(), pop()"),
        _stack("push(0), pop(), pop(), pop()"),
        _stack("pop(), push(-1), pop(), pop()"),
    ),
    "mixed": (
        _stack("push(4), push(7), pop(), push(6), pop(), pop()"),
        _stack("push(3), pop(), push(0), push(1), pop(), top()"),
        _stack("push(1), push(6), push(13), push(2), pop(), top(), pop()"),
    ),
    "full": (
        _stack("push(2), push(6), push(7), top()", 2),
        _stack("push(1), push(3), pop(), push(5), push(7), pop()", 2),
        _stack("push(0), push(12), push(-1), push(5), top()", 2),
    ),
}


def item_for(condition: str, role: str, *, item_version=None) -> dict:
    if condition in disciplines.TASKS and role in ROLES:
        return disciplines.item(condition, ROLES.index(role))
    if condition not in _ITEMS or role not in ROLES:
        raise ValueError("Unsupported drill")
    item = deepcopy(_ITEMS[condition][ROLES.index(role)])
    if condition == "pop" and item_version != 1:
        item["rule"] = "pops"
    return item


def fingerprint(item: dict) -> str:
    v = POP_VERSION if item.get("rule") == "pops" else VERSION
    canonical = json.dumps([v, item], sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode()).hexdigest()


def solve(item: dict) -> tuple[str, list[str]]:
    """Run only authored operations. No student input is ever interpreted."""
    if item.get("rule") == "numeric":
        return disciplines.solve(item)
    steps = []
    if "array" in item:
        values, target = item["array"], item["target"]
        lo, hi, reads = 0, len(values), 0
        while lo < hi:
            mid = (lo + hi) // 2
            reads += 1
            old = f"[{lo}, {hi})"
            if values[mid] < target:
                lo = mid + 1
            else:
                hi = mid
            steps.append(f"{old} · a[{mid}] = {values[mid]} → [{lo}, {hi})")
        steps.append(f"lo = hi = {lo} · reads = {reads}")
        suffix = {"hit": "hi=mid", "exit": "lo==hi", "reads": str(reads), "stop": "STOP"}
        return f"{lo},{suffix[item['rule']]}", steps
    stack = []
    pops = []
    for op in item["ops"].split(", "):
        push = re.fullmatch(r"push\((-?\d+)\)", op)
        if push:
            if len(stack) < item.get("capacity", float("inf")):
                stack.append(int(push[1]))
                value = "OK"
            else:
                value = "FULL"
        elif op == "pop()":
            value = str(stack.pop()) if stack else "EMPTY"
            pops.append(value)
        elif op == "top()":
            value = str(stack[-1]) if stack else "EMPTY"
        else:
            raise ValueError("Unsupported operation")
        steps.append(f"{op} → {value} · {stack}")
    return ",".join(pops) if item["rule"] == "pops" else value, steps


def grade(answer: str, solution: str) -> str:
    text = unicodedata.normalize("NFKC", answer).strip().lower()
    # Never merge two adjacent numbers, e.g. "1 2" must not pass as "12".
    if re.search(r"\w\s+\w", text):
        return "unknown"
    parts = re.sub(r"\s+", "", text).split(",")
    expected = solution.lower().split(",")
    if len(expected) > 1 and "empty" in expected:
        if any(not re.fullmatch(r"-?[0-9]+|empty", v) for v in parts):
            return "unknown"
        actual = [v if v == "empty" else str(int(v)) for v in parts]
        if actual == expected:
            return "correct"
        if len(actual) < len(expected):
            return "partial" if actual == expected[:len(actual)] or actual == ["empty"] else "incorrect"
        return "incorrect"
    if parts == expected:
        return "correct"
    if not re.fullmatch(r"-?[0-9]+|empty", parts[0]):
        return "unknown"
    if parts[0] != "empty":
        parts[0] = str(int(parts[0]))
    if len(parts) == 2 and re.fullmatch(r"[0-9]+", parts[1]):
        parts[1] = str(int(parts[1]))
    if parts == expected:
        return "correct"
    if parts[0] != expected[0]:
        return "incorrect"
    if len(expected) == 2 and (len(parts) == 1 or parts == [expected[0], ""]):
        return "partial"
    if len(parts) == len(expected) == 2 and re.fullmatch(
        r"(?:lo|hi)(?:=|==|<|>|<=|>=)(?:mid|lo|hi)(?:[+-]1)?|[0-9]+|stop", parts[1]
    ):
        if parts[1] in {"hi==lo", "lo>=hi", "hi<=lo"} and expected[1] == "lo==hi":
            return "correct"
        return "incorrect"
    return "unknown"

