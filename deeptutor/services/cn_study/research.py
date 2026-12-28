"""Deterministic offline research workbench: paper parsing, comparison matrix, and draft verification."""
from collections import Counter
import re
from typing import Any

MAX_TEXT_CHARS = 200_000
MAX_DRAFT_CHARS = 30_000
MAX_PAPERS = 6
MAX_PAGE_CHARS = 4_000
MAX_PAGES = 60

_STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "have", "has",
    "had", "not", "but", "can", "will", "into", "using", "used", "use", "our", "their", "which",
    "when", "where", "more", "most", "than", "also", "such", "both", "between", "based", "paper",
    "method", "approach", "model", "results", "result", "show", "shows", "proposed", "propose",
    "table", "figure", "section", "et", "al", "fig", "eq", "we", "in", "on", "of", "to", "a", "an",
    "is", "by", "as", "at", "be", "it", "or", "if",
    "研究", "本文", "方法", "模型", "实验", "结果", "通过", "基于", "进行", "可以", "以及", "提出",
    "分析", "问题", "数据", "使用", "提高", "改善", "相比", "我们", "主要", "其中", "对于", "具有",
}

_SECTION_RULES = {
    "problem": re.compile(
        r"(?:^|\n)\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:abstract|introduction|background|motivation|problem|"
        r"摘要|引言|背景|研究背景|问题定义|研究问题|研究目的)\b",
        re.I,
    ),
    "method": re.compile(
        r"(?:^|\n)\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:method(?:s|ology)?|approach|architecture|framework|algorithm|proposed|"
        r"方法|研究方法|核心方法|模型设计|算法|框架|技术路线)\b",
        re.I,
    ),
    "experiment": re.compile(
        r"(?:^|\n)\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:experiment(?:s|al)?|evaluation|dataset(?:s)?|setup|implementation|"
        r"实验|实验设定|实验设置|数据集|评估|评测|消融)\b",
        re.I,
    ),
    "limitations": re.compile(
        r"(?:^|\n)\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:limitation(?:s)?|future\s+work|threat(?:s)?\s+to\s+validity|discussion|conclusion|"
        r"局限|局限性|不足|未来工作|讨论|结论与展望)\b",
        re.I,
    ),
}

_SENTENCE_RULES = {
    "problem": re.compile(
        r"(?:aim(?:s)?\s+to|address(?:es)?|tackle(?:s)?|challenge|problem|motivat|bottleneck|"
        r"针对|旨在|为了解决|面临|挑战|痛点|问题在于|关键问题)",
        re.I,
    ),
    "method": re.compile(
        r"(?:propose(?:s|d)?|introduce(?:s|d)?|present(?:s|d)?|design(?:s|ed)?|framework|architecture|algorithm|"
        r"module|mechanism|formulate|提出|引入|设计|构建|采用|算法|架构|框架|机制|模块)",
        re.I,
    ),
    "experiment": re.compile(
        r"(?:dataset|benchmark|train(?:ed|ing)|hyperparameter|epoch|baseline|evaluate(?:d|s)?|conducted on|"
        r"数据集|基准|基线|训练集|测试集|验证集|超参数|对比实验|消融实验|实验表明)",
        re.I,
    ),
    "limitations": re.compile(
        r"(?:limitation|however|future\s+work|fail(?:s|ed)?\s+to|drawback|constraint|remain(?:s)?\s+open|only\s+evaluated|"
        r"局限|不足|尚需|未来|仍存在|仅在|受限于|尚未|有待|缺点|边界)",
        re.I,
    ),
}

_METRIC_RE = re.compile(
    r"(?P<name>Accuracy|Acc|F1(?:-score)?|Precision|Recall|AUC|ROC-AUC|BLEU(?:-\d)?|ROUGE(?:-[L12])?|"
    r"mAP|IoU|RMSE|MAE|MSE|R2|R\^2|Perplexity|PPL|Pass@1|EM|Exact\s*Match|Latency|Throughput|Speedup|"
    r"p[\s-]*value|准确率|精确率|召回率|误判率|误差|损失|吞吐量|延迟|提升|降低|达到|下降)"
    r"\s*(?:[:=≈~<>≤≥]|of\s+around|of|is\s+about|is|reach(?:es|ed)?|achieve(?:s|d)?|为|约|达|是|至|接近|高达|超过)?\s*"
    r"(?P<value>[-+]?\d+(?:\.\d+)?\s*(?:%|ms|s|x|倍|GFLOPs|M|B)?)",
    re.I,
)

_METRIC_SYNONYMS = {
    "acc": "accuracy",
    "accuracy": "accuracy",
    "准确率": "accuracy",
    "f1": "f1",
    "f1-score": "f1",
    "precision": "precision",
    "精确率": "precision",
    "recall": "recall",
    "召回率": "recall",
    "auc": "auc",
    "roc-auc": "auc",
    "bleu": "bleu",
    "rouge": "rouge",
    "rmse": "rmse",
    "mae": "mae",
    "mse": "mse",
    "map": "map",
    "iou": "iou",
    "latency": "latency",
    "延迟": "latency",
    "speedup": "speedup",
    "提升": "gain",
    "降低": "drop",
    "下降": "drop",
    "达到": "reach",
}

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_BRACKET_CITE_RE = re.compile(r"\[(\d+(?:\s*[,，\-–]\s*\d+)*)\]")
_AUTHOR_YEAR_CITE_RE = re.compile(
    r"(?:\(([A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?(?:\s*(?:&|and)\s*[A-Z][A-Za-z\-]+)?),\s*((?:19|20)\d{2})[a-z]?\)"
    r"|([A-Z][A-Za-z\-]+)\s+et\s+al\.?\s*\(((?:19|20)\d{2})[a-z]?\))"
)

_UNIT_DIM = {
    "m": "L", "cm": "L", "mm": "L", "km": "L",
    "s": "T", "ms": "T", "min": "T", "h": "T",
    "kg": "M", "g": "M", "mg": "M",
    "n": "F", "kn": "F",
    "j": "E", "kj": "E", "ev": "E",
    "w": "P", "kw": "P",
    "v": "V", "mv": "V",
    "a": "I", "ma": "I",
    "m/s": "VEL", "km/h": "VEL",
    "m/s²": "ACC", "m/s^2": "ACC", "m/s2": "ACC",
    "pa": "PRESS", "kpa": "PRESS",
    "hz": "FREQ", "khz": "FREQ", "mhz": "FREQ",
}

_ADD_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(km/h|m/s²|m/s\^2|m/s2|m/s|kPa|Pa|kHz|MHz|Hz|kW|kJ|kN|eV|mV|mA|ms|cm|mm|km|kg|mg|min|[mMsSnNjJwWvVaAgGhH])\s*"
    r"([+\-−])\s*"
    r"(\d+(?:\.\d+)?)\s*(km/h|m/s²|m/s\^2|m/s2|m/s|kPa|Pa|kHz|MHz|Hz|kW|kJ|kN|eV|mV|mA|ms|cm|mm|km|kg|mg|min|[mMsSnNjJwWvVaAgGhH])"
    r"(?![A-Za-z²^0-9/])"
)

_QUANTITY_UNIT_RULES = [
    (re.compile(r"(?:速度|velocity|speed)\s*(?:为|是|=|:|≈)\s*[-+]?\d+(?:\.\d+)?\s*(m/s²|m/s\^2|m/s2|kg|N|J|s)(?![A-Za-z/])", re.I),
     "速度应使用 m/s 或 km/h"),
    (re.compile(r"(?:加速度|acceleration)\s*(?:为|是|=|:|≈)\s*[-+]?\d+(?:\.\d+)?\s*(m/s|kg|N|J|s)(?![A-Za-z/²^0-9])", re.I),
     "加速度应使用 m/s²"),
    (re.compile(r"(?:力|force|拉力|摩擦力|重力)\s*(?:为|是|=|:|≈)\s*[-+]?\d+(?:\.\d+)?\s*(J|m/s|kg|W|s)(?![A-Za-z/²^0-9])", re.I),
     "力的单位应为 N"),
    (re.compile(r"(?:动能|能量|功|energy|work)\s*(?:为|是|=|:|≈)\s*[-+]?\d+(?:\.\d+)?\s*(N|m/s|kg|W|m)(?![A-Za-z/²^0-9])", re.I),
     "能量或功的单位应为 J"),
    (re.compile(r"(?:功率|power)\s*(?:为|是|=|:|≈)\s*[-+]?\d+(?:\.\d+)?\s*(J|N|m/s|V|A)(?![A-Za-z/²^0-9])", re.I),
     "功率的单位应为 W 或 kW"),
]


def _normalize_ws(text: str) -> str:
    return re.sub(r"[ \t\r]+", " ", text).strip()


def _split_pages(raw_text: str) -> list[dict[str, Any]]:
    cleaned = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []
    if "\f" in cleaned:
        chunks = [c.strip() for c in cleaned.split("\f") if c.strip()]
    else:
        paras = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
        chunks = []
        buf = ""
        for p in paras:
            if buf and len(buf) + len(p) + 2 > 1800:
                chunks.append(buf)
                buf = p
            else:
                buf = f"{buf}\n\n{p}" if buf else p
        if buf:
            chunks.append(buf)
    pages = []
    for idx, chunk in enumerate(chunks[:MAX_PAGES], 1):
        pages.append({"page": idx, "text": chunk[:MAX_PAGE_CHARS]})
    return pages


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？；!?;\.])\s+|\n+", text)
    out = []
    for p in parts:
        s = _normalize_ws(p)
        if len(s) >= 8:
            out.append(s)
    return out


def _extract_title(filename: str, first_page: str) -> str:
    lines = [_normalize_ws(x) for x in first_page.split("\n") if _normalize_ws(x)]
    for line in lines[:8]:
        if len(line) < 4 or len(line) > 160:
            continue
        if re.match(r"^(?:arXiv|doi|http|copyright|abstract|摘要|page\s*\d)", line, re.I):
            continue
        return line
    stem = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", filename.strip())
    return stem or "未命名文献"


def _extract_authors(first_page: str, title: str) -> list[str]:
    lines = [_normalize_ws(x) for x in first_page.split("\n") if _normalize_ws(x)]
    start = 0
    for i, line in enumerate(lines[:10]):
        if line == title:
            start = i + 1
            break
    for line in lines[start:start + 5]:
        if re.match(r"^(?:abstract|摘要|introduction|引言|keywords|关键词|1[\.\s])", line, re.I):
            break
        if re.search(r"(?:university|institute|college|school|department|lab|大学|学院|实验室|@|http|doi|arXiv)", line, re.I):
            continue
        if re.search(r"[,，、;；]|and\s", line) or (re.fullmatch(r"[\u4e00-\u9fff]{2,4}(?:\s+[\u4e00-\u9fff]{2,4})+", line)):
            tokens = re.split(r"\s*(?:,|，|、|;|；|\band\b)\s*", re.sub(r"[*†‡§\d]+", "", line))
            authors = [t.strip() for t in tokens if 2 <= len(t.strip()) <= 40]
            if authors:
                return authors[:8]
        elif 2 <= len(line) <= 30 and re.fullmatch(r"[A-Za-z\s.\-]+|[\u4e00-\u9fff·\s]+", line):
            return [line]
    return []


def _extract_venue(first_page: str) -> str:
    m = re.search(
        r"\b(NeurIPS|ICML|ICLR|CVPR|ICCV|ECCV|ACL|EMNLP|NAACL|KDD|AAAI|IJCAI|SIGIR|WWW|ICDE|IEEE|ACM|"
        r"Nature|Science|PNAS|arXiv:\d{4}\.\d{4,5}|计算机学报|软件学报|自动化学报|中国科学|电子学报)\b",
        first_page,
        re.I,
    )
    return m.group(1) if m else ""


def _extract_dimension(pages: list[dict[str, Any]], key: str) -> dict[str, Any]:
    sec_re = _SECTION_RULES[key]
    sent_re = _SENTENCE_RULES[key]
    best = None
    fallback = None
    for p in pages:
        text = p["text"]
        m = sec_re.search(text)
        if m:
            tail = text[m.end():]
            # Look inside the matched section first
            candidates = _split_sentences(tail[:1500])
            chosen = next((s for s in candidates if len(s) >= 20), "")
            if chosen:
                best = {"page": p["page"], "quote": chosen[:320]}
                break
        if fallback is None:
            for s in _split_sentences(text):
                if len(s) >= 18 and sent_re.search(s):
                    fallback = {"page": p["page"], "quote": s[:320]}
                    break
    return best or fallback or {"page": None, "quote": ""}


def _extract_metrics(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    metrics = []
    for p in pages:
        for s in _split_sentences(p["text"]):
            for m in _METRIC_RE.finditer(s):
                name = m.group("name").strip()
                value = _normalize_ws(m.group("value"))
                sig = (name.lower(), value.replace(" ", "").lower())
                if sig in seen:
                    continue
                seen.add(sig)
                metrics.append({
                    "name": name,
                    "value": value,
                    "page": p["page"],
                    "quote": s[:280],
                })
                if len(metrics) >= 16:
                    return metrics
    return metrics


def _cite_key(title: str, authors: list[str], year: str) -> str:
    base_author = ""
    if authors:
        ascii_parts = re.findall(r"[A-Za-z]+", authors[0])
        base_author = ascii_parts[-1].lower() if ascii_parts else "paper"
    else:
        ascii_parts = re.findall(r"[A-Za-z]+", title)
        base_author = ascii_parts[0].lower() if ascii_parts else "paper"
    return f"{base_author}{year or 'nd'}"


def _build_citations(title: str, authors: list[str], year: str, venue: str, doi: str) -> tuple[str, str]:
    key = _cite_key(title, authors, year)
    author_bib = " and ".join(authors) if authors else "Unknown"
    venue_field = f"  booktitle = {{{venue}}},\n" if venue else ""
    year_field = f"  year = {{{year}}},\n" if year else ""
    doi_field = f"  doi = {{{doi}}},\n" if doi else ""
    bibtex = (
        f"@article{{{key},\n"
        f"  title = {{{title}}},\n"
        f"  author = {{{author_bib}}},\n"
        f"{venue_field}{year_field}{doi_field}"
        f"}}"
    )
    author_gb = ", ".join(authors[:3]) + (" 等" if len(authors) > 3 else "") if authors else "佚名"
    year_gb = year or "出版年不详"
    venue_gb = venue or "未注明刊物或会议"
    doi_gb = f" DOI:{doi}." if doi else ""
    gbt7714 = f"{author_gb}. {title}[J/OL]. {venue_gb}, {year_gb}.{doi_gb}"
    return bibtex, gbt7714


def _paper_keywords(text: str) -> list[str]:
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}|[\u4e00-\u9fff]{2,4}", text)]
    counts = Counter(w for w in words if w not in _STOP_WORDS and not w.isdigit())
    return [w for w, _ in counts.most_common(12)]


def parse_paper(filename: str, raw_text: str) -> dict[str, Any]:
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("请提供可读取的论文文本")
    if len(raw_text) > MAX_TEXT_CHARS:
        raise ValueError("单篇论文文本请控制在 200,000 字以内")
    clean_name = _normalize_ws(filename or "paper.txt")[:160]
    pages = _split_pages(raw_text)
    if not pages:
        raise ValueError("未能提取有效段落")
    first = pages[0]["text"]
    title = _extract_title(clean_name, first)
    authors = _extract_authors(first, title)
    year_m = _YEAR_RE.search(first[:2000])
    year = year_m.group(1) if year_m else ""
    venue = _extract_venue(first[:2500])
    doi_m = _DOI_RE.search("\n".join(p["text"] for p in pages[:2]))
    doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""
    problem = _extract_dimension(pages, "problem")
    method = _extract_dimension(pages, "method")
    experiment = _extract_dimension(pages, "experiment")
    limitations = _extract_dimension(pages, "limitations")
    metrics = _extract_metrics(pages)
    bibtex, gbt7714 = _build_citations(title, authors, year, venue, doi)
    kw_source = " ".join([title, problem["quote"], method["quote"], experiment["quote"]])
    return {
        "filename": clean_name,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi,
        "pageCount": len(pages),
        "pages": pages,
        "problem": problem,
        "method": method,
        "experiment": experiment,
        "limitations": limitations,
        "metrics": metrics,
        "keywords": _paper_keywords(kw_source),
        "bibtex": bibtex,
        "gbt7714": gbt7714,
    }


def _metric_summary(paper: dict[str, Any]) -> str:
    ms = paper.get("metrics") or []
    if not ms:
        return "原文未提取到明确数值指标"
    return "；".join(f"{m['name']} {m['value']} (P{m['page']})" for m in ms[:4])


def _dim_cell(paper: dict[str, Any], key: str) -> str:
    item = paper.get(key) or {}
    quote = item.get("quote") or ""
    page = item.get("page")
    if not quote:
        return "原文未显式分段"
    prefix = f"[P{page}] " if page else ""
    return prefix + quote


def compare_papers(papers: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(papers, list) or len(papers) < 2 or len(papers) > MAX_PAPERS:
        raise ValueError("请选择 2 至 6 篇已解析的论文进行对比")
    columns = [
        {"id": p.get("id") or str(i + 1), "title": p.get("title") or p.get("filename") or f"文献 {i + 1}",
         "year": p.get("year") or "", "venue": p.get("venue") or ""}
        for i, p in enumerate(papers)
    ]
    rows = [
        {"dimension": "研究问题", "cells": [_dim_cell(p, "problem") for p in papers]},
        {"dimension": "核心方法", "cells": [_dim_cell(p, "method") for p in papers]},
        {"dimension": "实验设定", "cells": [_dim_cell(p, "experiment") for p in papers]},
        {"dimension": "关键指标", "cells": [_metric_summary(p) for p in papers]},
        {"dimension": "局限性", "cells": [_dim_cell(p, "limitations") for p in papers]},
    ]
    kw_counts: Counter[str] = Counter()
    for p in papers:
        kws = p.get("keywords") or []
        for k in set(kws):
            kw_counts[k] += 1
    common = [k for k, c in kw_counts.most_common(10) if c >= 2]
    highlights = []
    if common:
        highlights.append(f"共性关键词：{'、'.join(common[:6])}")
    else:
        highlights.append("各篇论文的高频关键词重叠较少，属于互补视角。")
    with_metrics = [p for p in papers if p.get("metrics")]
    if len(with_metrics) >= 2:
        highlights.append(f"共 {len(with_metrics)} / {len(papers)} 篇文献提取到量化指标，可对照上表核验实验口径。")
    missing_limits = [c["title"] for c, p in zip(columns, papers) if not (p.get("limitations") or {}).get("quote")]
    if missing_limits:
        highlights.append(f"以下文献未显式写明局限性，综述中需人工补核：{'；'.join(missing_limits[:3])}")

    md_lines = [
        "# 跨文献对比矩阵",
        "",
        "| 对比维度 | " + " | ".join(c["title"].replace("|", "／") for c in columns) + " |",
        "| --- | " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows:
        escaped = [cell.replace("|", "／").replace("\n", " ") for cell in row["cells"]]
        md_lines.append(f"| {row['dimension']} | " + " | ".join(escaped) + " |")
    md_lines.extend(["", "## 共性与差异摘要", ""])
    md_lines.extend(f"- {h}" for h in highlights)
    md_lines.extend(["", "## 参考文献（GB/T 7714）", ""])
    for i, p in enumerate(papers, 1):
        md_lines.append(f"{i}. {p.get('gbt7714') or p.get('title') or '未命名文献'}")

    return {
        "columns": columns,
        "rows": rows,
        "commonKeywords": common,
        "highlights": highlights,
        "markdown": "\n".join(md_lines),
    }


def _expand_citation_indices(spec: str) -> list[int]:
    out = []
    for part in re.split(r"[,，]", spec):
        part = part.strip()
        if not part:
            continue
        rng = re.split(r"[\-–]", part)
        if len(rng) == 2 and rng[0].strip().isdigit() and rng[1].strip().isdigit():
            a, b = int(rng[0]), int(rng[1])
            if 1 <= a <= b <= 50 and b - a <= 20:
                out.extend(range(a, b + 1))
        elif part.isdigit():
            out.append(int(part))
    return out


def _canon_metric(name: str) -> str:
    return _METRIC_SYNONYMS.get(name.lower().strip(), name.lower().strip())


def _parse_number(value: str) -> tuple[float | None, str]:
    m = re.match(r"([-+]?\d+(?:\.\d+)?)\s*(%|ms|s|x|倍|GFLOPs|M|B)?", value.strip(), re.I)
    if not m:
        return None, ""
    return float(m.group(1)), (m.group(2) or "").lower()


def _check_dimensions(claim: str) -> list[str]:
    issues = []
    for m in _ADD_UNIT_RE.finditer(claim):
        u1 = m.group(2).lower().replace("^2", "²").replace("2", "²" if m.group(2).lower().endswith("s2") else "2")
        u2 = m.group(5).lower().replace("^2", "²").replace("2", "²" if m.group(5).lower().endswith("s2") else "2")
        d1 = _UNIT_DIM.get(u1)
        d2 = _UNIT_DIM.get(u2)
        if d1 and d2 and d1 != d2:
            issues.append(f"量纲不一致：{m.group(1)}{m.group(2)} 与 {m.group(4)}{m.group(5)} 不能直接相加减")
    for rx, msg in _QUANTITY_UNIT_RULES:
        if rx.search(claim):
            issues.append(f"单位可疑：{msg}")
    return issues


def _paper_metric_index(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries = []
    for p_idx, p in enumerate(papers, 1):
        title = p.get("title") or p.get("filename") or f"文献 {p_idx}"
        for m in p.get("metrics") or []:
            num, unit = _parse_number(m.get("value", ""))
            if num is None:
                continue
            entries.append({
                "paperIndex": p_idx,
                "paperTitle": title,
                "canon": _canon_metric(m.get("name", "")),
                "name": m.get("name", ""),
                "rawValue": m.get("value", ""),
                "num": num,
                "unit": unit,
                "page": m.get("page"),
                "quote": m.get("quote", ""),
            })
        # Also scan raw page text for metrics not in the top 16 summary
        for pg in p.get("pages") or []:
            for s in _split_sentences(pg.get("text", "")):
                for m in _METRIC_RE.finditer(s):
                    num, unit = _parse_number(m.group("value"))
                    if num is None:
                        continue
                    entries.append({
                        "paperIndex": p_idx,
                        "paperTitle": title,
                        "canon": _canon_metric(m.group("name")),
                        "name": m.group("name"),
                        "rawValue": _normalize_ws(m.group("value")),
                        "num": num,
                        "unit": unit,
                        "page": pg.get("page"),
                        "quote": s[:260],
                    })
    return entries


def verify_draft(draft: str, papers: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(draft, str) or not draft.strip():
        raise ValueError("请先输入待核验的草稿内容")
    if len(draft) > MAX_DRAFT_CHARS:
        raise ValueError("待核验草稿请控制在 30,000 字以内")
    papers = papers if isinstance(papers, list) else []
    metric_index = _paper_metric_index(papers)
    raw_claims = [c for c in _split_sentences(draft) if not re.match(r"^#{1,6}\s+", c)]

    items = []
    counts = {
        "total": 0,
        "verified": 0,
        "mismatch": 0,
        "unverified": 0,
        "citation_issues": 0,
        "dimension_issues": 0,
    }

    for claim in raw_claims[:120]:
        counts["total"] += 1
        citation_issues = []
        target_indices: set[int] = set()

        for bm in _BRACKET_CITE_RE.finditer(claim):
            for idx in _expand_citation_indices(bm.group(1)):
                if 1 <= idx <= len(papers):
                    target_indices.add(idx)
                else:
                    citation_issues.append(f"引用 [{idx}] 不在已选 {len(papers)} 篇文献范围内")

        for am in _AUTHOR_YEAR_CITE_RE.finditer(claim):
            author = (am.group(1) or am.group(3) or "").split()[0].lower()
            year = am.group(2) or am.group(4) or ""
            matched = False
            for p_idx, p in enumerate(papers, 1):
                auth_text = " ".join(p.get("authors") or []).lower()
                if author and author in auth_text and (not p.get("year") or str(p.get("year")) == year):
                    target_indices.add(p_idx)
                    matched = True
            if not matched:
                citation_issues.append(f"引用 ({author.title()}, {year}) 未在已选文献中匹配到")

        dimension_issues = _check_dimensions(claim)
        if citation_issues:
            counts["citation_issues"] += len(citation_issues)
        if dimension_issues:
            counts["dimension_issues"] += len(dimension_issues)

        claim_metrics = list(_METRIC_RE.finditer(claim))
        status = "unverified"
        evidence = None
        note = ""

        if claim_metrics:
            pool = [e for e in metric_index if not target_indices or e["paperIndex"] in target_indices]
            matched_exact = None
            matched_conflict = None
            for cm in claim_metrics:
                c_canon = _canon_metric(cm.group("name"))
                c_val_raw = _normalize_ws(cm.group("value"))
                c_num, c_unit = _parse_number(c_val_raw)
                if c_num is None:
                    continue
                same_metric = [e for e in pool if e["canon"] == c_canon]
                exact = next(
                    (e for e in same_metric if abs(e["num"] - c_num) < 1e-6 and (not c_unit or not e["unit"] or c_unit == e["unit"])),
                    None,
                )
                if exact:
                    matched_exact = exact
                    break
                elif same_metric:
                    matched_conflict = (cm.group("name"), c_val_raw, same_metric[0])
            if matched_conflict and not matched_exact:
                status = "mismatch"
                cname, cval, ref = matched_conflict
                evidence = {
                    "paper": ref["paperTitle"],
                    "page": ref["page"],
                    "quote": ref["quote"],
                }
                note = f"草稿称 {cname} 为 {cval}，但原文记录为 {ref['rawValue']}（P{ref['page']}）"
            elif matched_exact:
                status = "verified"
                evidence = {
                    "paper": matched_exact["paperTitle"],
                    "page": matched_exact["page"],
                    "quote": matched_exact["quote"],
                }
                note = f"与原文一致：{matched_exact['name']} {matched_exact['rawValue']}（P{matched_exact['page']}）"
            else:
                status = "unverified"
                note = "已选文献中未找到该指标的直接数值依据"
        else:
            # Check keyword overlap with referenced or all papers
            search_indices = sorted(target_indices) if target_indices else list(range(1, len(papers) + 1))
            claim_terms = set(_paper_keywords(claim))
            best_hit = None
            best_score = 0
            for p_idx in search_indices:
                p = papers[p_idx - 1]
                title = p.get("title") or p.get("filename") or f"文献 {p_idx}"
                for pg in p.get("pages") or []:
                    for s in _split_sentences(pg.get("text", "")):
                        overlap = len(claim_terms & set(_paper_keywords(s)))
                        if overlap > best_score:
                            best_score = overlap
                            best_hit = {"paper": title, "page": pg.get("page"), "quote": s[:260]}
            if best_hit and best_score >= 3:
                status = "verified"
                evidence = best_hit
                note = f"在原文中找到相近表述（匹配 {best_score} 个关键词），建议复核语义细节"
            elif target_indices and not citation_issues:
                status = "unverified"
                note = "引用序号存在，但未定位到足够相似的原句，请人工核对"
            else:
                status = "unverified"
                note = "原文未提及或缺乏足够关键词匹配"

        counts[status] += 1
        items.append({
            "claim": claim,
            "status": status,
            "note": note,
            "evidence": evidence,
            "citationIssues": citation_issues,
            "dimensionIssues": dimension_issues,
        })

    return {"summary": counts, "items": items}
