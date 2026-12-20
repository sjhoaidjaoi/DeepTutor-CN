"""Operator-specified selectors for licensed web pages and labelled print banks."""
from hashlib import sha256
import re
from urllib.parse import urljoin


def _stable(source, key):
    return "src-" + sha256((source["url"] + "\n" + key).encode()).hexdigest()[:24]


def rows_from_web(source, raw, area, *, tree=None):
    """Only selectors from the private, local manifest are evaluated."""
    from lxml import html

    if tree is None:
        tree = html.fromstring(raw.decode(source.get("charset", "utf-8-sig")),
                               parser=html.HTMLParser(no_network=True, recover=True))
    blocks = tree.xpath(source["row"])
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= 2500:
        raise ValueError("未匹配条目，需核对网页是否改版")
    result = []
    for node in blocks:
        item = dict(source.get("defaults", {}))
        for key, selector in source["fields"].items():
            values = node.xpath(selector)
            if not isinstance(values, list):
                values = [values]
            strings = []
            for val in values:
                s = val.text_content() if hasattr(val, "text_content") else str(val)
                s = " ".join(s.split())
                if s:
                    strings.append(s)
            if key in ("tags", "majors", "options"):
                item[key] = strings
            elif len(strings) > 1:
                raise ValueError("单值字段匹配到多个结果")
            elif strings:
                item[key] = int(strings[0]) if key in ("year", "month", "paper", "position") else strings[0]
        for field in ("url", "register", "audio"):
            if field in item:
                item[field] = urljoin(source["url"], item[field])
        if "id" not in item:
            primary = item["stem"] if area == "exams" else item["url"]
            if area == "exams" and "position" in item:
                primary = "|".join(str(item.get(k, "")) for k in
                                   ("subject", "year", "month", "paper", "position"))
            item["id"] = _stable(source, primary)
        result.append(item)
    return result


def labelled_paper(source, raw):
    """Extract conventional numbered single-choice questions, never infer a missing answer."""
    from .student_files import extract

    text = extract(raw).replace("\r", "")
    starts = list(re.finditer(r"(?m)^\s*\d{1,3}[.、．)]\s*(?=\S)", text))
    if not starts or len(starts) > 500:
        raise ValueError("试卷需有题号")
    result = []
    for index, match in enumerate(starts):
        end = len(text) if index+1 == len(starts) else starts[index+1].start()
        block = text[match.end():end].strip()
        answer = re.search(r"(?ims)^\s*(?:答案|Answer)\s*[:：]\s*([A-O])\s*\n"
                           r"\s*(?:解析|Explanation)\s*[:：]\s*(.+)$", block)
        if not answer:
            raise ValueError("答案或解析待补齐")
        body = block[:answer.start()]
        parts = re.split(r"(?m)^\s*([A-O])[.、．)]\s*", body)
        if parts[1::2] != list("ABCDEFGHIJKLMNO"[:len(parts[1::2])]):
            raise ValueError("选项顺序异常")
        stem = parts[0].strip()
        result.append(dict(source.get("defaults", {})) | {
            "id": _stable(source, stem), "url": source["url"], "kind": "单选",
            "stem": stem, "options": [q.strip() for q in parts[2::2]],
            "answer": answer[1].upper(), "explanation": answer[2].strip(),
        })
    return result
