"""Extractive self-tests. No generated claims, remote services or answer keys on the client."""
from collections import defaultdict
from hashlib import sha256
import re
from unicodedata import normalize

from . import course_files, lesson_agents

# Match a whole defined expression before trying a numeric fact or a recall cue.
_DEFINITION = re.compile(
    r"^(?:[（(]?[一二三四五六七八九十\d]+[.、)）]\s*)?"
    r"(?:所谓)?[「《“]?([\u4e00-\u9fffA-Za-z0-9·-]{2,18}?)[」》”]?"
    r"(?:，?是指|指的是|定义为|指代|是|表示|指(?=[^数标南令针])|遵循|用于|包括|由|通过|[：:])"
)
_ENGLISH = re.compile(
    r"^(?:(?:An?|The) )?([a-z][a-z-]*(?: [a-z][a-z-]*){0,3}?) "
    r"(?:is|are|refers? to|means?|describes?|occurs?|involves?|requires?|can)\b", re.I
)
_NUMBER = re.compile(r"(?<![a-zA-Z0-9.])[-+]?\d+(?:\.\d+)?%?(?![\d.])")
_STOP = {"这个", "我们", "下面", "它们", "其中", "注意", "例如", "例题", "根据", "因为", "所以", "that", "this", "these", "which"}


def clean(value):
    return " ".join(normalize("NFKC", value).split())


def _terms(text, section):
    for pattern in (_DEFINITION, _ENGLISH):
        defined = pattern.search(text)
        if defined:
            yield defined[1]
    for match in re.finditer(r"(?:称为|叫做|又称|等于|简称)[“「]?([\u4e00-\u9fffA-Za-z0-9-]{2,16})[”」]?[，、。；;,.]?$", text):
        yield match[1]
    for term in reversed(section.split(" / ")):
        if term in text:
            yield term
    for term in _NUMBER.finditer(text):
        yield term[0]
    for match in re.finditer(r"[《“「]([^》”」]{2,20})[》”」]", text):
        yield match[1]
    for term in sorted(re.findall(r"\b[A-Za-z][a-zA-Z-]{4,}\b", text), key=len, reverse=True):
        yield term
    for term in lesson_agents.KEY_TERMS:
        if term in text:
            yield term
    # Preserve whole short phrases instead of arbitrary trailing characters.
    for term in re.split(r"[，。、；：\s]|(?:可以|需要|能够|主要|导致|利用|具有|存在|产生|属于|称为|分为|采用|满足|形成|决定|并且|从而|应该|使用|提高|降低|增加|减少|提供|实现|发生|构成|之间|时，|的)", text):
        if 2 <= len(term) <= 8 and re.fullmatch(r"[\u4e00-\u9fff]+", term):
            yield term


def _fact(row):
    text = row["quote"]
    if (len(text) < 9 or text.endswith(("?", "？")) or "://" in text
            or re.search(r"_{2,}|^\s*[A-D][.、)]|[<>]{2}", text)):
        return
    for term in _terms(text, row["section"]):
        if not term or len(term) > 36 or term.lower() in _STOP:
            continue
        if len(term) < 2 and not term.isdigit():
            continue
        if term.isascii():
            prompt = re.sub(r"(?<![a-zA-Z0-9])" + re.escape(term) + r"(?![a-zA-Z0-9])", "____", text)
        else:
            prompt = text.replace(term, "____")
        if prompt.count("____") != 1 or len(prompt.replace("____", "").strip()) < 6:
            continue
        if clean(term).casefold() in clean(prompt).casefold():
            continue
        token = sha256((row["ref"] + "\n" + text + "\n" + term).encode()).hexdigest()
        return dict(row, key=token, prompt=prompt, answer=term)


def extract(db, scope, doc):
    """Bound the candidate pool per page, keeping late chapters in the sample."""
    facts, seen, counts = {}, set(), defaultdict(int)
    for row in course_files.passages(db, scope, documents_in_scope={doc}):
        if counts[row["page"]] >= 12 or row["quote"] in seen:
            continue
        fact = _fact(row)
        if fact:
            seen.add(row["quote"])
            counts[row["page"]] += 1
            facts[fact["key"]] = fact
    return dict(sorted(facts.items(), key=lambda item: item[1]["page"]))


def sample(facts, recent, count):
    """Prefer unseen material, spread the sample across pages and avoid repeated concepts."""
    grouped = defaultdict(list)
    for key, row in facts.items():
        grouped[clean(row["answer"]).casefold()].append(key)
    groups = sorted(grouped.values(), key=lambda group: min((recent.get(k, 0) for k in group)))
    candidates = [min(group, key=lambda k: recent.get(k, 0)) for group in groups]
    fresh = [k for k in candidates if k not in recent]
    selected = []
    for pool in (fresh, [k for k in candidates if k in recent]):
        n = min(count - len(selected), len(pool))
        selected.extend(pool[i * len(pool) // n] for i in range(n))
    return selected


def options(facts, key, nonce):
    target = facts[key]["answer"]
    numeric = bool(_NUMBER.fullmatch(target))
    distractors = {}
    for row in facts.values():
        term = row["answer"]
        if (bool(_NUMBER.fullmatch(term)) == numeric and
                clean(term).casefold() != clean(target).casefold()
                and term not in facts[key]["prompt"]):
            distractors.setdefault(clean(term).casefold(), row["key"])
    if len(distractors) < 2:
        return []

    def order(term):
        return sha256((nonce + key + term).encode()).digest()

    return sorted([key, *sorted(distractors.values(), key=order)[:3]], key=order)
