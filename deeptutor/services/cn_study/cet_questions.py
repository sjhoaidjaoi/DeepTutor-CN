"""Extract the student-facing part of a text-layer CET paper, without its key."""

from html import unescape
import re
from string import ascii_uppercase

from .sources import _pdf_lock

_PAGE_HEADING = re.compile(
    r"^[・•-]? *20\d\d *年 *\d{1,2} *月(?:大学)?(?:英语)?[四六]级(?:考试)?真题.{0,25}套[)）]?"
    r"(?: 第\d+ 页，共\d+ 页)? *[\xad・•«]*$"
)
_KEY = re.compile(
    r"(?im)^(?:keys\b|answer\s+key\b|参考答案|答案速查|试题答案|答案与解析|本资源根据|全真试题整理)"
)
_PART = re.compile(r"(?im)^Part *(IV|III|II|I)\b")
_NUMBER = re.compile(r"(?m)^(\d{1,2})(?:\.(?!\d)| (?=[A-Z]))")
_STATEMENT = re.compile(r"(?m)^(3[6-9]|4[0-5])(?:\.(?!\d)| (?=[A-Z]))")
_READING = re.compile(r"(?m)^(4[6-9]|5[0-5])(?:\.(?!\d)| (?=[A-Z]))")
_INSTRUCTION = re.compile(
    r"(?mi)^(?:Questions?\s+\d|Section\s+[A-C]|Directions:|"
    r"(?:three|four) questions\. Both the (?:passage|conversation) and the questions)"
)
_LABEL = re.compile(r"(?<!\w)([A-Z])\)")
_PARAGRAPH = re.compile(r"(?m)^([A-Z])\)")
_REFERENCE = re.compile(
    r'<section class="part" id="(writing|translation)">'
    r'<h2>[^<]*<span class="tag">Part (I|IV)</span>\s*(写作|翻译)\s*'
    r'<span class="score">[^<]*</span></h2>\s*'
    r'<div class="subjective"><h3>[^<]*</h3>\s*'
    r'<div class="passage(?: zh)?">([^<]{1,5000})</div>\s*'
    r'<div class="rubric"><h3>[^<]*</h3>\s*'
    r'<pre class="rubrictxt">([^<]{0,12000})</pre></div></div></section>'
)


def _matches_title(first_page: str, paper: dict) -> bool:
    """Reject a labelled paper that disagrees with its catalog entry."""
    title = "".join(_PART.split(first_page, maxsplit=1)[0][:300].split())
    date = re.search(r"(20\d\d)年(\d{1,2})月", title)
    level = re.search(r"英语[四六]级", title)
    edition = re.search(r"(?:第|真题[(（])([123一二三])(?:套|[)）])", title)
    if date and (
        paper.get("year", int(date[1])) != int(date[1])
        or paper.get("month", int(date[2])) != int(date[2])
    ):
        return False
    if level and paper.get("subject", level[0]) != level[0]:
        return False
    if edition:
        number = int(edition[1].translate(str.maketrans("一二三", "123")))
        if paper.get("paper", number) != number:
            return False
    return True


def _read_pdf(data: bytes, paper: dict) -> str:
    import pymupdf

    if not data.startswith(b"%PDF-") or len(data) > 32 * 1024**2:
        return ""
    lines = []
    try:
        with _pdf_lock, pymupdf.open(stream=data, filetype="pdf") as doc:
            if not doc.is_pdf or doc.needs_pass or not 0 < len(doc) <= 60:
                return ""
            for i, page in enumerate(doc):
                text = page.get_text()
                if len(text) > 24000 or (i == 0 and not _matches_title(text, paper)):
                    return ""
                for line in text.splitlines():
                    line = " ".join(line.split())
                    if not line or line == "." or _PAGE_HEADING.fullmatch(line):
                        continue
                    if re.fullmatch(r"第 *\d+ *页[,，] *共 *\d+ *页", line):
                        continue
                    if re.fullmatch(r"(?:[一二三四]、(?:写作|听力理解|阅读理解|翻译)|[1-9]|1\d)", line):
                        continue
                    lines.append(line)
    except (RuntimeError, OSError, ValueError, IndexError):
        return ""
    # Some documents use the Cyrillic В instead of a Latin B for the option label.
    text = "\n".join(lines).replace("В)", "B)")
    text = text.translate(str.maketrans({"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV"}))
    text = re.sub(r"(?m)^Part (?:in|UI)(?=\s+Reading)", "Part III", text)
    text = re.sub(r"(?m)^Part I?N(?=\s+Translation)", "Part IV", text)
    return re.sub(r"(?<!\w)([A-Z])）", r"\1)", text)


def _join(text: str) -> str:
    return " ".join(text.replace("-\n", "-").split())


def _chinese(text: str) -> str:
    return re.sub(r"(?<=[\u4e00-\u9fff，。；、]) (?=[\u4e00-\u9fff])", "", _join(text))


def _essay_reference(rubric: str) -> tuple[str, str]:
    if "参考范文：" in rubric:
        before, _, answer = rubric.partition("参考范文：")
        return answer, before.partition("写作思路：")[2]
    if "📄 范文" in rubric:
        essay = rubric.partition("📄 范文")[2]
        answer, _, explanation = essay.partition("📌 写作亮点：")
        return answer, explanation
    # A suggested outline is guidance, not a sample response.
    return "", rubric.partition("参考立意与思路")[2]


def _translation_reference(rubric: str) -> tuple[str, str]:
    body = rubric.partition("参考译文：")[2].partition("📚 仅供参考")[0]
    parts = re.split(r"(?:📌\s*)?(?:翻译要点(?:解析)?|关键译点)：", body, maxsplit=1)
    return parts[0], parts[1] if len(parts) == 2 else ""


def parse_subjective(raw: bytes, paper: dict) -> list[dict]:
    """Only consume the labelled plain-text fields of an NJU practice page."""
    if len(raw) > 1_000_000 or paper.get("subject") not in ("英语六级", "英语四级"):
        return []
    html = raw.decode("utf-8-sig", "replace")
    html = re.sub(r' data-page-node-id="[A-Za-z0-9_-]{1,64}"', "", html)
    label = f"{paper['year']}年{paper['month']}月 第{paper['paper']}套"
    if re.findall(r"<title>([^<]+)</title>", html) != [f"{label} · {paper['subject'][2:]}自测"]:
        return []
    if re.findall(r"<h1>([^<]+)</h1>", html) != [label + " 自测练习"]:
        return []
    rows = {}
    for name, part, title, prompt, rubric in _REFERENCE.findall(html):
        if name in rows:
            return []
        prompt = unescape(prompt).partition("本资源根据")[0].partition("全真试题整理")[0].strip()
        rubric = unescape(rubric).partition("全真试题整理")[0].strip()
        if re.search(r"[<>�]|参考范文|参考译文|写作思路|翻译要点|答案", prompt):
            continue
        if re.search(r"[<>�]", rubric):
            rubric = ""
        if (name, part, title) == ("writing", "I", "写作"):
            if not prompt.startswith(("Directions:", "Directions ", "Suppose ")):
                continue
            # Some transcriptions append the last line of a Chinese writing hint.
            english = re.sub(r"^Directions[: ]", "", prompt)
            stem = _join(re.split(r"[\u4e00-\u9fff]|===", english, maxsplit=1)[0])
            answer, explanation = _essay_reference(rubric)
            n = 56
        elif (name, part, title) == ("translation", "IV", "翻译"):
            prompt = _chinese(prompt.removeprefix("【中文原文】").removeprefix("【原文】"))
            if not re.search(r"[\u4e00-\u9fff]", prompt):
                continue
            stem = "请将下面的段落翻译成英文。\n" + prompt
            answer, explanation = _translation_reference(rubric)
            n = 57
        else:
            continue
        if not stem:
            continue
        rows[name] = dict(
            **_row(n, title, stem, []), answer=_join(answer), explanation=_chinese(explanation)
        )
    return sorted(rows.values(), key=lambda row: row["position"])


def _pieces(pattern: re.Pattern, text: str) -> tuple[str, dict]:
    """Do not silently overwrite a duplicated question number or option letter."""
    parts = pattern.split(text)
    keys = parts[1::2]
    if len(keys) != len(set(keys)):
        return "", {}
    return parts[0].strip(), dict(zip(keys, (part.strip() for part in parts[2::2])))


def _options(body: str, size: int) -> tuple[str, list[str]]:
    # Two-column papers may be read as A C B D. The letter is authoritative.
    prefix, items = _pieces(_LABEL, body)
    if sorted(items) != list(ascii_uppercase[:size]):
        return "", []
    values = [_join(items[k]) for k in sorted(items)]
    if not all(values) or len(set(values)) != size or any(len(v) > 1000 for v in values):
        return "", []
    return _join(prefix), values


def _row(n: int, section: str, stem: str, options: list[str], passage: str = "") -> dict:
    kind = {56: "写作", 57: "翻译"}.get(n, "听力" if n <= 25 else "单选")
    row = dict(position=n, section=section, stem=stem, options=options, kind=kind)
    if passage:
        row["passage"] = passage
    return row


def _listening(text: str) -> list[dict]:
    rows = []
    _, items = _pieces(_NUMBER, text)
    bodies = {int(k): _INSTRUCTION.split(v, maxsplit=1)[0] for k, v in items.items()}
    # Some two-column PDF streams place a whole group's A/B column first.
    # Rejoin only unbroken, consecutive groups with exactly as many C/D pairs.
    pending = []
    for n, item in bodies.items():
        labels = "".join(_LABEL.findall(item))
        if pending and n != pending[-1] + 1:
            pending.clear()
        if labels == "AB" and item == items.get(str(n)):
            pending.append(n)
            continue
        if pending and labels == "AB" + "CD" * (len(pending) + 1):
            left, *right = re.split(r"(?<!\w)(?=C\))", item)
            bodies[n] = left
            for index, pair in zip([*pending, n], right):
                bodies[index] += "\n" + pair
        pending.clear()
    for n in range(1, 26):
        item = bodies.get(n, "")
        stem, options = _options(item, 4)
        if options:
            rows.append(_row(n, "听力理解", stem or "根据录音内容，选择最佳答案。", options))
    return rows


def _cloze(text: str) -> list[dict]:
    text = text.partition("📌")[0].partition("微信公众号")[0]
    text = re.split(r"more than once\.|Banked Cloze", text, maxsplit=1)[-1]
    text = _restore_i(text)
    text = re.sub(r"(?m)^0\)", "O)", text)
    passage, words = _options(text, 15)
    if not words or any(len(word) > 60 for word in words):
        return []
    passage = passage.removesuffix("Word Bank:").strip()
    blanks = re.compile(r"(?<!\w)(?:_+|\[)?(2[6-9]|3[0-5])(?:_+|\])?(?![\d%])")
    if blanks.findall(passage) != [str(i) for i in range(26, 36)]:
        return []
    passage = blanks.sub(r"___\1___", passage)
    passage = re.sub(r"___(?=[a-z])", "___ ", passage)
    return [
        _row(i, "选词填空", f"第 {i} 空应填入哪个词？每词限用一次。", words, passage)
        for i in range(26, 36)
    ]


def _restore_i(text: str) -> str:
    """A lost closing parenthesis is recoverable between consecutive H and J."""
    return re.sub(r"(?m)^(H\).+\n)I ([^\n]+)(?=\nJ\))", r"\1I) \2", text)


def _matching(text: str) -> list[dict]:
    text = re.split(r"Answer Sheet 2\.|Long Reading Matching", text, maxsplit=1)[-1]
    # Numbered lists can carry both list indices and actual paper numbers.
    text = re.sub(r"(?m)^(?:[1-9]|10)\. (?=(?:3[6-9]|4[0-5])\.)", "", text)
    first_label = _PARAGRAPH.search(text)
    first_number = _STATEMENT.search(text)
    if not first_label or not first_number:
        return []
    # Some editions print the ten statements before the article.
    a, b = sorted([first_label.start(), first_number.start()])
    intro, article, statements = text[:a], text[a:b], text[b:]
    if first_number.start() < first_label.start():
        article, statements = statements, article
    _, paragraphs = _pieces(_PARAGRAPH, _restore_i(article.replace("\nStatements:", "")))
    _, items = _pieces(_STATEMENT, statements.partition("📖")[0])
    if len(paragraphs) < 2 or list(paragraphs) != list(ascii_uppercase[:len(paragraphs)]):
        return []
    if not all(paragraphs.values()):
        return []
    title = _join(intro.partition("原文段落")[0])
    passage = "\n\n".join(
        filter(None, [title] + [f"{k}) {_join(value)}" for k, value in paragraphs.items()])
    )
    options = ["段落 " + k for k in paragraphs]
    return [
        _row(i, "长篇阅读 · 段落匹配", _join(items[str(i)]), options, passage)
        for i in range(36, 46)
        if items.get(str(i))
    ]


def _reading(text: str, first: int, section: str) -> list[dict]:
    article, items = _pieces(_READING, text)
    article = re.sub(r"^Questions \d+ to \d+ are based on the following passage\.", "", article)
    passage = _join(article)
    if not passage:
        return []
    rows = []
    for i in range(first, first + 5):
        stem, options = _options(items.get(str(i), ""), 4)
        if stem and options:
            rows.append(_row(i, section, stem, options, passage))
    return rows


def parse(data: bytes, paper: dict) -> list[dict]:
    """Only return unambiguous questions; gaps keep their original numbers."""
    if paper.get("combined"):
        return []
    text = _KEY.split(_read_pdf(data, paper), maxsplit=1)[0]
    _, parts = _pieces(_PART, text)
    rows = _listening(parts.get("II", ""))
    _, sections = _pieces(re.compile(r"(?m)^Section ([ABC])\b"), parts.get("III", ""))
    rows.extend(_cloze(sections.get("A", "")))
    rows.extend(_matching(sections.get("B", "")))
    _, readings = _pieces(re.compile(r"(?m)^Passage (One|Two)\b"), sections.get("C", ""))
    rows.extend(_reading(readings.get("One", ""), 46, "仔细阅读 · 第一篇"))
    rows.extend(_reading(readings.get("Two", ""), 51, "仔细阅读 · 第二篇"))
    writing = _join(parts.get("I", "").partition("✍")[0])
    prompt = re.split(r"Directions:|Writing \(30 minutes\)(?! Directions:)", writing, maxsplit=1)
    if len(prompt) == 2 and prompt[1].strip():
        rows.append(_row(56, "写作", prompt[1].strip(), []))
    translation = _join(parts.get("IV", ""))
    translation = re.split(r"Answer Sheet 2\.|【(?:中文)?原文】", translation, maxsplit=1)
    if len(translation) == 2 and re.search(r"[\u4e00-\u9fff]", translation[1]):
        source = _chinese(translation[1])
        rows.append(_row(57, "翻译", "请将下面的段落翻译成英文。\n" + source, []))
    return rows
