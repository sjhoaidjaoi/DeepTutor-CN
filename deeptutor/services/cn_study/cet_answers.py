"""Local reference-key extraction for CET practice. No requests or model calls.

Only a printed key can determine a grade. Reading and listening hints derived
from the question itself are labelled separately from source explanations.
"""
from collections import defaultdict
import re

from .sources import _pdf_lock


_DIGITS = str.maketrans("一二三", "123")
_SUITE = re.compile(r"第\s*([一二三123])\s*套")
_BOUNDARY = re.compile(r"第\s*([一二三四五六七八九十0-9０-９?？�□]{0,3})\s*套")
# Only ignore an explicit standalone cross-reference warning, never a heading
# that also contains an answer, key or continuation marker.
_CAUTION = re.compile(
    r"(?m)^[ \t]*(?:说明|注意)[：:][ \t]*请勿(?:参照|参考)[ \t]*第[ \t]*[一二三123][ \t]*套[。 \t\r]*$"
)
_DATE = re.compile(r"(20\d\d)\s*年\s*(\d{1,2})\s*月")
_REASON = re.compile(
    r"^(\d{1,2})\.[ \t]*(?:([a-zA-Z-]+)[ \t]+\(([A-Z])\)|([A-Z]))[ \t]*—[ \t]*",
    re.M,
)


def choose(paths: list[str], paper: dict) -> list[str]:
    """Pick a single matching file. A shared Markdown key has named sections."""
    level, year, month, number = paper["subject"][2], paper["year"], paper["month"], paper["paper"]
    if paper.get("combined"):
        return []
    # The original PDFs contain KEYS. Paired files for these sessions are scans.
    if level == "四" and (year, month) in {(2024, 12), (2025, 6), (2025, 12)}:
        return []
    folder = f"{level}级真题/{year}.{month:02d}/答案解析/"
    numeric = f"cet{'4' if level == '四' else '6'}_{year}_{month:02d}_{number}_ans.pdf"
    candidates = []
    for path in paths:
        if not path.startswith(folder):
            continue
        name = path[len(folder):]
        if "/" in name or "\\" in name:
            continue
        if name == numeric:
            candidates.append((1, path))
        elif name == f"{year}年{month}月{level}级参考答案（卷面对照校对版）.md":
            candidates.append((0, path))
        elif name.endswith(".pdf") and _SUITE.findall(name.translate(_DIGITS)) == [str(number)]:
            candidates.append((0 if "速查" in name else 2, path))
    return [min(candidates)[1]] if candidates else []


def _pdf(data: bytes) -> str:
    if not data.startswith(b"%PDF-") or len(data) > 32 * 1024**2:
        return ""
    import pymupdf

    try:
        with _pdf_lock, pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or len(doc) > 60:
                return ""
            pages = []
            for page in doc:
                text = page.get_text()
                if len(text) > 35_000:
                    return ""
                pages.append(text)
            return "\n".join(pages)
    except (RuntimeError, ValueError, pymupdf.FileDataError, OSError):
        return ""


def _matches(text, paper):
    heading = _CAUTION.sub("", text)[:200].translate(_DIGITS)
    date = _DATE.search(heading)
    level = re.search(r"([四六])级", heading)
    return (
        date is not None
        and (int(date[1]), int(date[2])) == (paper["year"], paper["month"])
        and level is not None and level[1] == paper["subject"][2]
        and set(_SUITE.findall(heading)) == {str(paper["paper"])}
    )


def _clean(text):
    text = " ".join(text.split())
    return re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", text)


def _table(text):
    """Recognize numbered rows and transposed blocks of numbers then letters."""
    for match in re.finditer(r"(?<!\S)(\d{1,2})\.\s*([A-Z])(?=\s|$)", text):
        yield int(match[1]), match[2]
    numbers, letters = [], []
    for token in [*text.split(), "END"]:
        is_num = re.fullmatch(r"\d{1,2}", token)
        is_key = re.fullmatch("[A-Z]", token)
        if (is_num and letters) or not (is_num or is_key):
            if len(numbers) == len(letters) and numbers:
                if numbers == list(range(numbers[0], numbers[0] + len(numbers))):
                    yield from zip(numbers, letters, strict=True)
            numbers, letters = [], []
        if is_num:
            numbers.append(int(token))
        if is_key:
            letters.append(token)


def _same_suite(text, number):
    """Stop before a different or unreadable suite, preserving original offsets."""
    text = _CAUTION.sub(lambda m: " " * len(m[0]), text)
    for suite in _BOUNDARY.finditer(text):
        if suite[1].translate(_DIGITS) != str(number):
            return "" if suite.start() < 90 else text[:suite.start()]
    return text


def _embedded(text, number):
    markers = list(re.finditer(r"(?m)^(?:KEYS\b|[^\n]{0,42}答案速查)", text))
    if len(markers) != 1:
        return
    tail = text[markers[0].start():]
    # Later pages can append another edition after a valid answer block.
    yield from _table(_same_suite(tail, number))


def _markdown(text, number, keys, notes, models):
    """The two tables have different starting numbers and distinct suite rows."""
    for part in re.split(r"(?m)^## ", text):
        if part.startswith(("听力", "阅读")):
            start, count = (1, 25) if part.startswith("听力") else (26, 30)
            for line in part.splitlines():
                if not re.match(rf"^\|\s*第\s*{number}\s*套\s*\|", line):
                    continue
                cells = [cell.split() for cell in line.split("|")[2:-1]]
                if len(cells) == count // 5 and all(len(c) == 5 for c in cells):
                    for offset, cell in enumerate(cells):
                        for index, letter in enumerate(cell):
                            keys[start + offset * 5 + index].add(letter)
        elif re.match(rf"^第\s*{number}\s*套[：:]", part):
            for example in re.split(r"(?m)^### ", part):
                if example.startswith(("写作", "翻译")):
                    title, _, body = example.partition("\n")
                    n = 56 if title.startswith("写作") else 57
                    models[n] = _clean(body)
                    notes[n] = f"{title}。这是该套试卷的学习示例，其他合适表达也可以。"


def _paired(text, keys, notes, models):
    # Reject speculative answers explicitly inferred from options without audio.
    speculative = "录音缺失" in text or "仅选项顺序不同" in _clean(text)
    for n, letter in _table(text):
        if not (speculative and n <= 25):
            keys[n].add(letter)
    markers = list(_REASON.finditer(text))
    for i, match in enumerate(markers):
        n = int(match[1])
        if speculative and n <= 25:
            continue
        letter = match[3] or match[4]
        keys[n].add(letter)
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        body = re.split(
            r"(?m)^(?:Section |Part |Passage |Conversation |Recording |\d{1,2}\s*$)",
            text[match.end():end],
            maxsplit=1,
        )[0]
        if body.strip():
            prefix = f"{match[2]}。" if match[2] else ""
            notes[n] = "参考解析 · " + prefix + _clean(body)[:600]
    for n, title, end in ((56, "参考范文", "Part II "), (57, "参考译文", "翻译要点")):
        _, marker, after = text.partition(title + "：")
        if not marker:
            continue
        body, stop, rest = after.partition(end)
        if stop:
            models[n] = _clean(body)
            if n == 56:
                notes[n] = _clean(text.partition("写作思路：")[2].partition(title)[0])
            else:
                notes[n] = _clean(rest.partition("全真试题")[0]).removeprefix("解析").lstrip("：")


_COMMON = frozenset(
    "they them their this that also those these there where whom about upon some what which when "
    "with have been more such from much many were will could might would should does into than "
    "after other while before only most very both your under over says according passage".split()
)


def _terms(text):
    return set(re.findall(r"[a-z]{4,}|\d+(?:\.\d+)?%?", text.lower())) - _COMMON


def explain(question: dict, answer: str) -> str:
    """Review cues from the actual passage/options. Never infer the key."""
    n = question["position"]
    options = question["options"]
    if not re.fullmatch("[A-Z]", answer) or ord(answer) - 65 >= len(options):
        return ""
    choice = _clean(options[ord(answer) - 65])
    passage = question.get("passage") or ""
    if n <= 25:
        other = set().union(*(_terms(item) for item in options if item != choice))
        cues = sorted(_terms(choice) - other, key=lambda t: (-len(t), t))[:3]
        focus = " / ".join(cues) or choice
        return (
            f"听力复盘 · 参考选项 {answer}「{choice}」。重听时留意 {focus} 的同义表达，"
            "核对说话人、否定和转折。这里没有经核对的录音逐句解析。"
        )
    if n <= 35:
        context = _clean(passage)
        blank = re.search(rf"_+\s*{n}\s*_+", context)
        if blank:
            excerpt = context[max(0, blank.start()-80):blank.start()]
            excerpt += f"【{choice}】" + context[blank.end():blank.end()+80]
            return f"选词回填 · 将 {answer}（{choice}）放回原句，检查前后搭配和词性。…{excerpt}…"
        return f"选词回填 · 将 {answer}（{choice}）代入第 {n} 空，核对句子成分与前后搭配。"
    prefix = "原文检索提示"
    if n <= 45:
        pieces = re.split(r"(?m)^\s*[\[(]?([A-Z])[\].)]\s*", passage)
        passage = dict(zip(pieces[1::2], pieces[2::2])).get(answer, "")
        prefix = f"段落匹配 · 回到 {answer} 段"
    query = _terms(question["stem"]) | _terms(choice)
    sentences = re.split(r"(?<=[.!?])\s+", _clean(passage))
    best = max(sentences, key=lambda sentence: len(query & _terms(sentence)))
    overlap = sorted(query & _terms(best), key=lambda t: (-len(t), t))[:4]
    if overlap:
        return f"{prefix} · 用 {' / '.join(overlap)} 定位，核对题干与原文的同义改写。原文片段「{best[:400]}」"
    if n <= 45:
        return f"{prefix}，对照题干中的人物、时间及因果关系，注意同义改写。"
    return f"仔细阅读 · 对照原文检查 {answer}「{choice}」的主语、限定条件和因果关系。来源未附逐题说明。"


def parse(files: dict[str, bytes], paper: dict, questions: list[dict], original: bytes = b"") -> dict:
    """Join by position only after edition checks. Conflicts are ungraded."""
    if paper.get("combined"):
        return {}
    keys, notes, models = defaultdict(set), {}, {}
    text = _pdf(original)
    if text and _matches(text, paper):
        for n, letter in _embedded(text, paper["paper"]):
            keys[n].add(letter)
    for path in choose(list(files), paper):
        data = files[path]
        if path.endswith(".md") and len(data) <= 256_000:
            text = data.decode("utf-8-sig", errors="replace")
            _markdown(text, paper["paper"], keys, notes, models)
        else:
            text = _pdf(data)
            if _matches(text, paper):
                _paired(_same_suite(text, paper["paper"]), keys, notes, models)
    output = {}
    for question in questions:
        n = question["position"]
        if n in {56, 57}:
            if 30 <= len(models.get(n, "")) <= 4000:
                output[n] = dict(answer=models[n], explanation=notes.get(n, "")[:800])
        elif 1 <= n <= 55 and len(keys[n]) == 1:
            answer = next(iter(keys[n]))
            if re.fullmatch("[A-Z]", answer) and ord(answer) - 65 < len(question["options"]):
                output[n] = dict(answer=answer, explanation=notes.get(n) or explain(question, answer))
        elif len(keys[n]) > 1:
            output[n] = dict(answer="", explanation="同套公开参考答案存在冲突，本题暂不计分。",
                             conflict_source="原卷与配套答案汇总")
    return output
