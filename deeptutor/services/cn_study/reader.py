"""Authorized reading pages for the course self-test workspace."""
import base64
import json
import re
from time import time_ns

from . import course_files, material_test as mt, quiz_items, sources, team, training
from .store import RevisionConflict


def _pdf(raw, page):
    import pymupdf
    with sources._pdf_lock, pymupdf.open(stream=raw, filetype="pdf") as document:
        sheet = document[page - 1]
        size = sheet.rect
        scale = min(2, 1800 / max(size.width, size.height))
        pix = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        words = []
        for x, y, u, v, text, *_ in sheet.get_text("words")[:8000]:
            rect = pymupdf.Rect(x, y, u, v) * sheet.rotation_matrix
            words.append([rect.x0 / size.width, rect.y0 / size.height,
                          rect.x1 / size.width, rect.y1 / size.height, text])
        return "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode(), words


def _check(db, scope, doc, facts, now):
    # An alias for a later citation must not bypass a blind test on this book.
    rows = db.execute(
        "SELECT t.payload FROM material_tests t JOIN citations c ON c.id=t.book "
        "AND c.owner=t.owner AND c.course_id=t.course_id WHERE t.owner=? AND t.course_id=? "
        "AND c.kb=? AND c.filename=? AND c.digest=?", (*scope, *doc))
    wrong = {}
    for row in rows:
        state = json.loads(row[0])
        if state.get("active"):
            raise RevisionConflict
        state["memory"] = {k: v for k, v in state["memory"].items() if k in facts}
        schedule, _ = mt._schedule(state, facts, now, training._exposures(db, scope))
        if any(item["due"] for item in schedule["scheduled"] + schedule["deferred"]):
            raise RevisionConflict
        for key, record in state["memory"].items():
            if not record["correct"]:
                fact = facts[key]
                wrong[key] = dict(page=fact["page"], prompt=fact["prompt"], answer=fact["answer"])
    return list(wrong.values())


def lecture_file(store, cid, book):
    """Copy one original uploaded to this course, never a KB path supplied by JS."""
    scope = store.owner, cid
    with store.write() as db:
        if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0", scope).fetchone():
            raise LookupError
        team._guard_independent(db, store.owner)
        team._guard(db, *scope)
        doc = mt._document(db, scope, book)
        kb, name, digest = doc
        if (sources.libraries().get(kb) != "CN-Study-" + cid
                or not name.startswith(digest[:12] + "-") or "/" in name):
            raise LookupError
        facts = quiz_items.extract(db, scope, doc)
        now = time_ns() // 1_000_000
        _check(db, scope, doc, facts, now)
        _, _, raw, _ = sources._read(kb, name, 1, digest)
        if len(raw) > course_files.MAX_BYTES:
            raise ValueError
        mt._expose(db, store.owner, list(facts.values()), now)
        return dict(name=name[13:], digest=digest, content=base64.b64encode(raw).decode("ascii"))


def read(store, cid, book, page=0, *, clock=None):
    scope = store.owner, cid
    with store.write() as db:
        if not db.execute("SELECT 1 FROM courses WHERE owner=? AND id=? AND archived=0", scope).fetchone():
            raise LookupError
        team._guard_independent(db, store.owner)
        team._guard(db, *scope)
        doc = mt._document(db, scope, book)
        facts = quiz_items.extract(db, scope, doc)
        now = time_ns() // 1_000_000 if clock is None else clock
        wrong = _check(db, scope, doc, facts, now)
        rows = db.execute(
            "SELECT c.page,p.body FROM citations c LEFT JOIN lesson_pages p ON "
            "p.owner=c.owner AND p.citation=c.id AND p.digest=c.digest "
            "WHERE c.owner=? AND c.course_id=? AND c.kb=? AND c.filename=? AND c.digest=? "
            "ORDER BY c.page LIMIT ?", (*scope, *doc, course_files.MAX_LINKS)).fetchall()
        texts = {}
        for number, body in rows:
            if number not in texts or body:
                texts[number] = body
        if not page:
            page = min(texts)
        if page not in texts:
            raise LookupError
        kb, name, digest = doc
        _, kind, raw, _ = sources._read(kb, name, page, digest)
        if any(value is None for value in texts.values()):
            extracted = course_files.pages(raw, kind)
            texts = {n: text or extracted.get(n, "") for n, text in texts.items()}
        image, words = _pdf(raw, page) if kind == ".pdf" else (None, [])
        outline, exercises, seen = [], [], set()
        for n, text in texts.items():
            lines = text.splitlines()
            title = next((s.strip("# \t") for s in lines if s.strip()), "")
            outline.append(dict(page=n, title=title[:38]))
            for line in lines:
                if not re.match(r"^\s*(?:例题?|练习题?|真题|第?\d{1,3}[.、．题)])", line) and not line.endswith(("？", "?")):
                    continue
                key = re.sub(r"^\s*(?:例题?|练习题?|真题)?\s*\d*[.、．题)]?\s*", "", line)
                key = re.sub(r"\s+", "", key)
                if len(key) >= 6 and key not in seen and len(exercises) < 120:
                    seen.add(key)
                    exercises.append(dict(page=n, prompt=line[:500]))
        # The original page, headings, question extracts and mistake cards are visible together.
        mt._expose(db, store.owner, list(facts.values()), now)
        return dict(page=page, text=texts[page], image=image, words=words, outline=outline,
                    exercises=exercises, wrong=wrong, unit="页" if kind in (".pdf", ".pptx") else "段",
                    points=[dict(term=f["answer"], quote=f["quote"], prompt=f["prompt"])
                            for f in facts.values() if f["page"] == page])

