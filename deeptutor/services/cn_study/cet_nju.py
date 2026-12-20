"""Cross-check objective items against NJU EOL public CET self-study HTML.

Reads plain text only. Never evaluate scripts, open page links or import a key
by number alone. The self-study pages mostly carry letters without rationale;
the accompanying hints are derived locally from the already loaded question.
"""
from collections import defaultdict
from html import unescape
import re
from string import ascii_uppercase

from . import cet_answers


_ROW = re.compile(
    r'<div class="(?:q|blank|mstmt)" data-no="(\d{1,2})" data-ans="([A-Z]?)"[^>]*>'
)
_RADIO = re.compile(
    r'<label class="opt" data-key="([A-D])"[^>]*>[^<]*'
    r'<input [^>]*>[^<]*<span class="okey"[^>]*>[A-D]</span>[^<]*'
    r'<span class="otext"[^>]*>([^<]*)</span>'
)
_WORD = re.compile(r'<option value="([A-O])"[^>]*>[A-O]\. ([^<]*)</option>')
_PARA = re.compile(r'<div class="para" data-key="([A-Z])"[^>]*><b [^>]*>[A-Z]</b>([^<]*)')


def _norm(text):
    return re.sub("[^a-z0-9]", "", unescape(text).lower())


def _same_text(left, right):
    """The HTML occasionally truncates a statement at the first line break."""
    left, right = _norm(left), _norm(right)
    return bool(left) and (left == right or (len(left) >= 40 and right.startswith(left)))


def _matches(q, body, letter, paragraphs):
    n = q["position"]
    if not letter or ord(letter) - 65 >= len(q["options"]):
        return False
    if 36 <= n <= 45:
        stmt = re.search(r'class="qno"[^>]*>\d+\.</span>([^<]*)', body)
        if not stmt or not _same_text(stmt[1], re.sub(r"^\d+\.", "", q["stem"])):
            return False
        parts = re.split(r"(?m)^\s*[\[(]?([A-Z])[\].)]\s*", q.get("passage", ""))
        para = dict(zip(parts[1::2], parts[2::2])).get(letter, "")
        return _same_text(paragraphs.get(letter, ""), para)
    if n >= 46:
        stem = re.search(r'class="stem"[^>]*>([^<]*)', body)
        if not stem or not _same_text(stem[1], re.sub(r"^\d+\.", "", q["stem"])):
            return False
    pattern = _WORD if 26 <= n <= 35 else _RADIO
    pairs = pattern.findall(body)
    expected = 15 if pattern is _WORD else 4
    if len(pairs) != expected or len(q["options"]) != expected:
        return False
    for (key, text), expected_key, choice in zip(pairs, ascii_uppercase, q["options"]):
        # In a few listening pages the last option contains the next heading.
        text = re.split(r"\s+Section [BC]\s+Directions:", text)[0]
        if key != expected_key or not _norm(text) or _norm(text) != _norm(choice):
            return False
    return True


def _page(raw, paper):
    if not raw or len(raw) > 1_000_000 or paper.get("combined"):
        return None
    text = raw.decode("utf-8", errors="replace")
    title = re.search(r"<title>([^<]{1,120})</title>", text)
    name = f"{paper['year']}年{paper['month']}月第{paper['paper']}套·{paper['subject'][2]}级自测"
    if not title or "".join(title[1].split()) != name:
        return None
    paras = _PARA.findall(text)
    if len(paras) != len(dict(paras)):
        return None
    records = list(_ROW.finditer(text))
    rows = {}
    for i, entry in enumerate(records):
        n, letter = int(entry[1]), entry[2]
        if n in rows:
            return None
        end = records[i + 1].start() if i + 1 < len(records) else len(text)
        rows[n] = text[entry.end():end], letter
    return dict(paras), rows


def parse(raw: bytes, paper: dict, questions: list[dict]) -> dict[int, dict]:
    page = _page(raw, paper)
    if page is None:
        return {}
    paragraphs, rows = page
    lookup = {q["position"]: q for q in questions}
    result = {}
    for n, (body, letter) in rows.items():
        if n in lookup and 1 <= n <= 55 and _matches(lookup[n], body, letter, paragraphs):
            result[n] = {
                "answer": letter,
                "explanation": "南大自测参考 · " + cet_answers.explain(lookup[n], letter),
            }
    return result


def supplement(raw: bytes, paper: dict, questions: list[dict]) -> list[dict]:
    """Separate one matching item swallowed by its predecessor during OCR.

    Require the same article, the surrounding questions and the swallowed
    statement itself. Only after validation trim the duplicate in place.
    """
    lookup = {q["position"]: q for q in questions if 36 <= q["position"] <= 45}
    missing = set(range(36, 46)) - lookup.keys()
    if len(missing) != 1:
        return []
    n = missing.pop()
    if n - 1 not in lookup or n + 1 not in lookup:
        return []
    page = _page(raw, paper)
    if page is None:
        return []
    paragraphs, rows = page
    if not all(i in rows for i in range(36, 46)):
        return []
    prev = lookup[n - 1]
    passage = prev.get("passage", "")
    parts = re.split(r"(?m)^\s*[\[(]?([A-Z])[\].)]\s*", passage)
    local = dict(zip(parts[1::2], parts[2::2]))
    if (len(local) < 8 or local.keys() != paragraphs.keys()
            or list(local) != list(ascii_uppercase[:len(prev["options"])])):
        return []
    if sum(_norm(v) == _norm(paragraphs[k]) for k, v in local.items()) < len(local) - 2:
        return []
    body, letter = rows[n]
    stmt = re.search(r'class="qno"[^>]*>\d+\.</span>([^<]*)</div>', body)
    pieces = re.split(rf"(?<!\d){n}\.\s*", prev["stem"])
    if not stmt or len(pieces) != 2 or not pieces[0].strip():
        return []
    lookup[n - 1] = {**prev, "stem": pieces[0].strip()}
    matched = {j for j, q in lookup.items()
               if q.get("passage") == passage and _matches(q, *rows[j], paragraphs)}
    if len(matched) < 7 or not {n - 1, n + 1} <= matched:
        return []
    statement = " ".join(unescape(stmt[1]).split())
    tail = re.sub(r"^1t\b", "It", pieces[1])
    if not 20 <= len(statement) <= 500 or _norm(statement) != _norm(tail):
        return []
    q = dict(position=n, section=prev["section"], kind="单选", stem=statement,
             options=prev["options"], passage=passage)
    if not _matches(q, body, letter, paragraphs) or _norm(local[letter]) != _norm(paragraphs[letter]):
        return []
    prev["stem"] = pieces[0].strip()
    return [{**q, "answer": letter, "explanation": "南大自测参考 · " + cet_answers.explain(q, letter)}]


def parse_pdf(raw: bytes, paper: dict, questions: list[dict]) -> dict[int, dict]:
    """Only retain the detailed reading section, with a lexical cross-check.

    The paired 2026-06 PDFs label each cloze answer with both letter and
    word. Use these anchors to reject mislabelled suites before joining the
    remaining reading reference. The source provides no audio explanations.
    """
    if (
        paper.get("combined")
        or (paper["subject"], paper["year"], paper["month"]) != ("英语四级", 2026, 6)
    ):
        return {}
    text = cet_answers._pdf(raw)
    if not cet_answers._matches(text, paper):
        return {}
    reading = text.partition("Part III Reading")[2].partition("Part IV Translation")[0]
    # The third set uses “N (word)” in place of “word (N)”.
    reading = re.sub(
        r"(?m)^(\d{2})\. ([A-Z]) \(([a-zA-Z-]+)\) —",
        r"\1. \3 (\2) —",
        reading,
    )
    lookup = {q["position"]: q for q in questions}
    anchors = set()
    for match in cet_answers._REASON.finditer(reading):
        n = int(match[1])
        if 26 <= n <= 35 and match[2] and n in lookup:
            options = lookup[n]["options"]
            pos = ord(match[3]) - 65
            if pos >= len(options) or _norm(options[pos]) != _norm(match[2]):
                return {}
            anchors.add(n)
    if len(anchors) < 5:
        return {}
    keys, notes = defaultdict(set), {}
    cet_answers._paired(reading, keys, notes, {})
    result = {}
    for n, explanation in notes.items():
        if n not in lookup or not 26 <= n <= 55 or len(keys[n]) != 1:
            continue
        answer = next(iter(keys[n]))
        if ord(answer) - 65 < len(lookup[n]["options"]):
            result[n] = {"answer": answer, "explanation": "南大自测 · " + explanation}
    return result
