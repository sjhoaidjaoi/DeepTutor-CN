"""Read a single public CET edition on demand for the isolated local profile.

Only catalogue keys travel to this API. Neither a browser URL nor a user document
can select a remote host. Private drafts never leave the student store.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPException
import json
from pathlib import Path
import re
from threading import Lock
from time import time
from urllib.parse import quote, unquote
from urllib.request import Request, build_opener
from uuid import uuid4

from . import cet_answers, cet_catalog, cet_nju

MEDIA = json.loads(Path(__file__).with_name("cet_media.json").read_text("utf-8"))
# Preserve unresolved discrepancies even when one of the two sources goes offline.
DISPUTES = json.loads(Path(__file__).with_name("cet_disputes.json").read_text("utf-8"))
BANK = "https://raw.githubusercontent.com/couldyyy9/cet-website/HEAD/"
TRACKS = {
    "couldyyy9": BANK,
    "OyamaMeek": "https://raw.githubusercontent.com/OyamaMeek/CET-question-bank/HEAD/",
    "瑞斯拜英语": "https://rsbenglish.com/downloads/audio/",
    "南京大学": "https://eol.nju.edu.cn/",
}
LOCKS = [Lock() for _ in range(3)]
PDF_LIMIT = 32 * 1024**2


def edition(p):
    return f"{4 if p['subject'] == '英语四级' else 6}-{p['year']}-{p['month']}-{p['paper']}"


def tracks(p, alternate=False):
    media = MEDIA.get(edition(p), {})
    available = [dict(name=f"第 {p['paper']} 套 · {key}", url=base + quote(media[key]) + ("?inline=1" if key == "瑞斯拜英语" else ""))
                 for key, base in TRACKS.items() if key in media]
    official = []
    for track in p.get("tracks", []):
        match = re.search(r"(?:第|全)\s*([一二三123])\s*套", track["name"])
        if match and int(match[1].translate(str.maketrans("一二三", "123"))) == p["paper"]:
            official.append(track)
    # Do not start another set's audio even if it is the only recording that month.
    return available + official if alternate else official + available


def annotate(rows):
    known = {edition(p) for p in rows}
    for key, media in MEDIA.items():
        if key not in known and "bank" in media:
            level, year, month, suite = map(int, key.split("-"))
            rows.append(dict(subject="英语四级" if level == 4 else "英语六级",
                             year=year, month=month, paper=suite, source="cet-website",
                             url="https://github.com/couldyyy9/cet-website/blob/HEAD/" + media["bank"]))
    for p in rows:
        p.update(interactive=not bool(p.get("combined")), playable=bool(tracks(p)))
    rows.sort(key=lambda p: (-p["year"], -p["month"], p["subject"], p["paper"]))


def _fetch(url, limit=PDF_LIMIT):
    req = Request(url, headers={"User-Agent": "DeepTutor-CN-CET/1"})
    try:
        with build_opener(cet_catalog._NoRedirect).open(req, timeout=16) as res:
            data = res.read(limit + 1)
        if not data or len(data) > limit:
            raise OSError("文件大小异常")
        return data
    except (OSError, HTTPException, TimeoutError) as exc:
        raise OSError("来源不可用") from exc


def _bank(data, p):
    """A second public transcription. Never transplant its key onto PDF options."""
    doc = json.loads(data)
    if (doc["level"], int(doc["year"]), int(doc["month"]), int(doc["set"])) != (
        "cet" + edition(p)[0], p["year"], p["month"], p["paper"]
    ):
        raise ValueError("套次不符")
    rows = []
    for raw in doc["questions"]:
        n = int(raw["no"])
        if not 1 <= n <= 55:
            continue
        passage = doc["passages"].get(raw.get("passage"), {})
        body = passage.get("text", "")
        choices = raw["options"]
        if n <= 25:
            section = "听力理解"
        elif n <= 35:
            section = "选词填空"
            choices = passage["wordBank"]
        elif n <= 45:
            section = "段落匹配"
            paras = passage["paragraphs"]
            body = "\n\n".join(f"[{k}] {paras[k]}" for k in sorted(paras))
            choices = {k: f"{k} 段" for k in paras}
        else:
            section = "仔细阅读"
        if (not 2 <= len(choices) <= 26 or (n > 25 and not body.strip())
                or sorted(choices) != list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"[:len(choices)])):
            continue
        options = [choices[k].strip() for k in sorted(choices)]
        if not all(options) or raw["answer"] not in choices:
            continue
        q = dict(position=n, kind="听力" if n <= 25 else "单选",
                 section=section, options=options, passage=body, answer=raw["answer"],
                 stem="根据录音选择最佳答案。" if n <= 25 else str(raw["stem"]).strip())
        q["explanation"] = cet_answers.explain(q, q["answer"])
        rows.append(q)
    return rows


def _assemble(p, rows, alternate=False):
    questions = []
    seen = set()
    audio = tracks(p, alternate)
    source = "cet-website" if alternate else p["source"]
    url = ("https://github.com/couldyyy9/cet-website/blob/HEAD/" + MEDIA[edition(p)]["bank"]
           if alternate else p["url"])
    for row in sorted(rows, key=lambda q: q["position"]):
        n = row["position"]
        if n in seen or not 1 <= n <= 57 or not row["stem"].strip():
            raise ValueError("题号异常")
        answer = row.get("answer", "")
        note = row.get("explanation", "")
        if n <= 55:
            if not 2 <= len(row["options"]) <= 26 or not all(s.strip() for s in row["options"]):
                continue
            if not re.fullmatch("[A-Z]", answer) or ord(answer) - 65 >= len(row["options"]):
                answer = ""
                note = note or "未能可靠匹配本题答案，暂不计分。"
        elif not note:
            note = ("核对题目要求、论点、段落衔接和结尾，检查时态及主谓一致。" if n == 56
                    else "逐句核对信息完整性，特别检查数字、专有名词、逻辑关系和时态。")
        q = {**row, "id": f"cet-{edition(p)}-{'b' if alternate else 'p'}-{n}",
             "source": source, "subject": p["subject"], "year": p["year"], "month": p["month"],
             "paper": p["paper"], "url": url, "difficulty": "进阶", "chapter": row["section"],
             "answer": answer, "explanation": note}
        if n <= 25 and audio:
            q["audio"] = audio[0]["url"]
        questions.append(q)
        seen.add(n)
    graded = sum(q["position"] <= 55 and bool(q["answer"]) for q in questions)
    evidence = {str(q["position"]): q["conflict_source"] for q in questions if q.get("conflict_source")}
    return dict(questions=questions, conflicts=sorted(map(int, evidence)), conflict_sources=evidence,
                missing=sorted(set(range(1, 58)) - seen),
                graded=graded, tracks=audio, alternate=alternate, url=url)


def _crosscheck(result, p, doc):
    """Keep different transcriptions separate. Conflicting keys never count."""
    questions = result["questions"]
    verified = cet_nju.parse(doc, p, questions)
    # The 2025-06 CET6 second review page has the third set's key appended
    # to the second reading. It cannot corroborate the bank's answers.
    if edition(p) == "6-2025-6-2":
        verified = {n: ref for n, ref in verified.items() if n <= 25}
    conflicts = set(result.get("conflicts", ()))
    for q in questions:
        n = q["position"]
        if n in conflicts or n not in verified:
            continue
        other = verified[n]
        if q["answer"] and q["answer"] != other["answer"]:
            q.update(answer="", explanation="公开资料的参考答案不一致，暂不计分。")
            conflicts.add(n)
            result.setdefault("conflict_sources", {})[str(n)] = "公开自测交叉比对"
        elif not q["answer"] and "冲突" not in q["explanation"]:
            q.update(other)
    result["graded"] = sum(bool(q["answer"]) and q["position"] <= 55 for q in questions)
    result["compared"] = len(verified)
    result["conflicts"] = sorted(conflicts)
    return result


def _extract(p, paths):
    from . import cet_questions
    with ThreadPoolExecutor(max_workers=3) as pool:
        nju = detail = None
        when = p["year"], p["month"]
        if (2023, 12) <= when <= (2026, 6):
            link = (f"https://eol.nju.edu.cn/cet{edition(p)[0]}/papers/"
                    f"{p['year']}{p['month']:02d}-{p['paper']}.html")
            nju = pool.submit(_fetch, link, 1_000_000)
        if when == (2026, 6) and p["subject"] == "英语四级":
            pdf = "https://eol.nju.edu.cn/cet4/papers/" + quote(
                f"2026年6月四级真题（第{p['paper']}套）答案解析.pdf")
            detail = pool.submit(_fetch, pdf, 4 * 1024**2)
        # The 2025-06 CET6 originals exceed our download limit or are image-only.
        if p["source"] == "cet-website" or (when == (2025, 6) and p["subject"] == "英语六级"):
            bank = MEDIA[edition(p)]["bank"]
            try:
                result = _assemble(p, _bank(_fetch(BANK + quote(bank), 1024**2), p), True)
            except (LookupError, TypeError, AttributeError) as exc:
                raise ValueError("备选题库不可用") from exc
            if not result["questions"]:
                raise ValueError("未收录")
        else:
            result = _paper(p, paths, pool)
    questions = result["questions"]
    if nju:
        try:
            doc = nju.result()
            if any(36 <= n <= 45 for n in result["missing"]):
                for row in cet_nju.supplement(doc, p, questions):
                    extra = _assemble(p, [row])["questions"][0]
                    extra.update(source="南京大学公开自测", url=link)
                    questions.append(extra)
                questions.sort(key=lambda q: q["position"])
                result["missing"] = sorted(set(range(1, 58)) - {q["position"] for q in questions})
            _crosscheck(result, p, doc)
            if any(n in result["missing"] for n in (56, 57)) or any(
                    q["position"] > 55 and not q["answer"] for q in questions):
                for row in cet_questions.parse_subjective(doc, p):
                    n = row["position"]
                    found = next((q for q in questions if q["position"] == n), None)
                    # A subject prompt and its model always come from the same document.
                    if found and (found["answer"] or not row["answer"]):
                        continue
                    if found:
                        questions.remove(found)
                    extra = _assemble(p, [row])["questions"][0]
                    extra.update(source="南京大学公开自测", url=link)
                    questions.append(extra)
                questions.sort(key=lambda q: q["position"])
                result["missing"] = sorted(set(range(1, 58)) - {q["position"] for q in questions})
        except OSError:
            pass
    if detail:
        try:
            refs = cet_nju.parse_pdf(detail.result(), p, questions)
            for q in questions:
                n = q["position"]
                if n not in refs or not q["answer"]:
                    continue
                if q["answer"] != refs[n]["answer"]:
                    result.setdefault("conflicts", []).append(n)
                    result.setdefault("conflict_sources", {})[str(n)] = "公开解析 PDF 比对"
                    result["graded"] -= 1
                    q.update(answer="", explanation="参考答案有冲突，本题不计分。")
                else:
                    q.update(explanation=refs[n]["explanation"], url=pdf)
        except OSError:
            pass
    return _quarantine(result, p)


def _quarantine(result, p):
    blocked = set(DISPUTES.get(edition(p), ())) | set(result.get("conflicts", ()))
    key = edition(p)
    counts = Counter(q["position"] for q in result["questions"])
    for q in result["questions"]:
        n = q["position"]
        if n > 55:
            continue
        options = [" ".join(value.split()) for value in q.get("options", [])]
        if n in blocked:
            reason = "公开资料的参考答案不一致"
            sources = ["cet_disputes.json"] if n in DISPUTES.get(key, ()) else []
            source = result.get("conflict_sources", {}).get(str(n))
            if source:
                sources.append(source)
            evidence = "、".join(sources) or "本次交叉比对"
        elif any(q.get(field, p[field]) != p[field] for field in ("subject", "year", "month", "paper")):
            reason, evidence = "题目与套次不符", "套次校验"
        elif counts[n] > 1:
            reason, evidence = "题号重复", "题号校验"
        elif len(set(options)) < len(options):
            reason, evidence = "选项文本重复", "选项校验"
        else:
            continue
        q.update(answer="", explanation=(
            f"{p['subject']} · {key} 第{n}题 · {reason}，暂不计分。证据：{evidence}，待复核。"
        ))
    result["conflicts"] = sorted(blocked)
    result["graded"] = sum(bool(q["answer"]) and q["position"] <= 55 for q in result["questions"])
    return result


def _paper(p, paths, pool):
    from . import cet_questions
    original = unquote(p["url"].split("/blob/main/", 1)[1])
    if original not in paths or not cet_catalog.MATCH.fullmatch(original):
        raise ValueError("目录不符")
    prefix = original.split("/真题PDF/")[0] + "/答案解析/"
    choices = [s for s in paths if s.startswith(prefix) and cet_catalog.MATCH.fullmatch(s)]
    files = [original, *cet_answers.choose(choices, p)]
    if p.get("combined"):
        raise ValueError("合卷尚不能可靠拆分")
    pending = {s: pool.submit(_fetch, f"https://raw.githubusercontent.com/{cet_catalog.REPO}/main/" + quote(s))
               for s in files}
    error = None
    try:
        data = pending.pop(original).result()
        questions = cet_questions.parse(data, p)
        answers = {}
        for s, job in pending.items():
            try:
                answers[s] = job.result()
            except OSError:
                pass  # embedded references may still be available
        refs = cet_answers.parse(answers, p, questions, original=data)
        result = _assemble(p, [{**q, **refs.get(q["position"], {})} for q in questions])
    except (ValueError, OSError) as exc:
        error, result = exc, _assemble(p, [])
    bank = MEDIA.get(edition(p), {}).get("bank")
    if bank and result["graded"] < 55:
        try:
            backup = _assemble(p, _bank(_fetch(BANK + quote(bank), 1024**2), p), True)
            if backup["graded"] > result["graded"]:
                # Retain the original writing and translation prompts independently.
                subjective = [q for q in result["questions"] if q["position"] > 55]
                backup["questions"].extend(subjective)
                backup["missing"] = sorted(set(backup["missing"]) - {q["position"] for q in subjective})
                # A more complete fallback is not evidence resolving a disagreement.
                backup["conflicts"] = sorted(set(backup["conflicts"]) | set(result["conflicts"]))
                backup["conflict_sources"].update(result["conflict_sources"])
                result = _quarantine(backup, p)
        except (OSError, ValueError, LookupError, AttributeError, TypeError):
            pass
    if not result["questions"]:
        raise error or ValueError("无可核验的试题")
    return result


def practice(root, key):
    if not re.fullmatch(r"[46]-20\d\d-(?:[1-9]|1[012])-[123]", key):
        raise LookupError(key)
    data, _ = cet_catalog.snapshot(root)
    papers = cet_catalog.catalog(data["paths"], datetime.now(cet_catalog.CST))
    annotate(papers)
    p = next((p for p in papers if edition(p) == key), None)
    if not p:
        raise LookupError(key)
    cache = root / "cet-practice" / (key + ".json")
    with LOCKS[hash(key) % len(LOCKS)]:
        stale = None
        try:
            stale = json.loads(cache.read_text("utf-8"))
            if not isinstance(stale, dict) or not isinstance(stale.get("questions"), list):
                stale = None
            elif time() - cache.stat().st_mtime < 21600:
                return _quarantine(stale, p)
        except (OSError, ValueError):
            pass
        try:
            result = _extract(p, data["paths"])
        except OSError:
            if stale:
                return _quarantine({**stale, "stale": True}, p)
            raise
        if stale and stale.get("conflicts"):
            # A later download may have lost one of the two sources. Only an
            # independent review can resolve a conflict in this edition.
            result["conflicts"] = sorted(set(stale["conflicts"]) | set(result.get("conflicts", ())))
            sources = result.setdefault("conflict_sources", {})
            for position, prior in stale.get("conflict_sources", {}).items():
                labels = [*prior.split("、"), *sources.get(position, "").split("、")]
                sources[position] = "、".join(dict.fromkeys(filter(None, labels)))
            _quarantine(result, p)
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix("." + uuid4().hex + ".tmp")
        try:
            tmp.write_text(json.dumps(result, ensure_ascii=False), "utf-8")
            tmp.replace(cache)
        finally:
            tmp.unlink(missing_ok=True)
        return result
