"""Opt-in retrieval over the published LlamaIndex document and vector stores."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
import re
import unicodedata
from typing import Any

from llama_index.core.schema import NodeWithScore

TOKENIZER_VERSION = "academic-lexical-1"
PREVIEW_MODES = ("keyword", "semantic", "hybrid", "cahr")
MAX_QUERY_CHARS = 2000
_HAN = (
    "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    "\U00020000-\U000323af"
)
_HAN_RUN = re.compile(f"[{_HAN}]+")
_ATOM = re.compile(
    rf"[a-z][a-z0-9_]*(?:(?:[./:][a-z0-9_]+)+|\+\+?|\#)?"
    rf"|\d+(?:\.\d+)*|[{_HAN}]+|[α-ω]|[∑∫√∂∞≤≥≠=<>^+*/_-]|[₀-₉⁰¹²³⁴-⁹]"
)
_COURSE_TERMS = (
    "操作系统", "虚拟内存", "缺页中断", "时间复杂度", "二叉树", "传输控制协议",
    "数据库", "事务隔离", "软件工程", "回归测试", "极限", "泰勒展开",
    "特征值", "特征向量", "线性无关", "条件概率", "中心极限定理",
    "角动量", "电磁感应", "形成性评价", "认知负荷", "工作记忆", "社会促进",
)
_TERM_PATTERN = re.compile("|".join(sorted(_COURSE_TERMS, key=len, reverse=True)))


def normalize(text: str) -> str:
    """Fold ASCII width and case while preserving formula subscripts."""
    text = unicodedata.normalize("NFC", text)
    return "".join(
        chr(ord(char) - 0xFEE0) if "！" <= char <= "～" else char
        for char in text
    ).replace("　", " ").casefold()


def tokenize(text: str, *, terminology: bool = True) -> list[str]:
    normalized = normalize(text)
    tokens: list[str] = []
    for match in _ATOM.finditer(normalized):
        atom = match.group()
        if not _HAN_RUN.fullmatch(atom):
            tokens.append(atom)
            continue
        tokens.extend(atom)
        tokens.extend(atom[i : i + 2] for i in range(len(atom) - 1))
    if terminology:
        tokens.extend(match.group() for match in _TERM_PATTERN.finditer(normalized))
    return tokens


@dataclass(frozen=True)
class QueryFeatures:
    technical_tokens: tuple[str, ...]
    academic_terms: tuple[str, ...]
    keyword_weight: float
    vector_weight: float


def analyze_query(query: str) -> QueryFeatures:
    normalized = normalize(query)
    technical = tuple(dict.fromkeys(
        match.group() for match in _ATOM.finditer(normalized)
        if not _HAN_RUN.fullmatch(match.group())
    ))
    terms = tuple(dict.fromkeys(_TERM_PATTERN.findall(normalized)))
    keyword_weight = min(0.8, 0.45 + 0.10 * len(technical) + 0.05 * len(terms))
    return QueryFeatures(technical, terms, keyword_weight, 1 - keyword_weight)


class AcademicBM25:
    """Reuse BM25S with pre-tokenized text and deterministic positive-only hits."""

    def __init__(self, nodes: list[Any], *, k1: float = 1.2, b: float = 0.75,
                 terminology: bool = True,
                 tokenizer: Callable[[str], list[str]] | None = None) -> None:
        import bm25s

        self.tokenizer = tokenizer or (lambda text: tokenize(text, terminology=terminology))
        unique: dict[str, Any] = {}
        for node in sorted(nodes, key=lambda item: item.node_id):
            content = normalize(node.text).strip()
            if content and node.metadata.get("page_status") in (None, "searchable"):
                unique.setdefault(content, node)
        corpus = [(node, self.tokenizer(node.text)) for node in unique.values()]
        corpus = [(node, terms) for node, terms in corpus if terms]
        self.nodes = [node for node, _ in corpus]
        self.engine = bm25s.BM25(k1=k1, b=b, method="lucene")
        if corpus:
            self.engine.index([terms for _, terms in corpus], show_progress=False)

    def retrieve(self, query: str, top_k: int) -> list[NodeWithScore]:
        terms = list(dict.fromkeys(self.tokenizer(query)))
        if not self.nodes or not terms or top_k <= 0:
            return []
        scores = self.engine.get_scores(terms)
        ranked = sorted(
            (i for i, score in enumerate(scores) if score > 0),
            key=lambda i: (-scores[i], self.nodes[i].node_id),
        )
        return [NodeWithScore(node=self.nodes[i], score=float(scores[i])) for i in ranked[:top_k]]


def fuse(
    query: str,
    keyword: list[NodeWithScore],
    semantic: list[NodeWithScore],
    *,
    top_k: int,
    enhanced: bool,
) -> tuple[list[NodeWithScore], dict[str, Any]]:
    """Combine rankings, then score exact academic evidence for CAHR preview."""
    features = analyze_query(query)
    weights = (features.keyword_weight, features.vector_weight) if enhanced else (0.5, 0.5)
    scores: Counter = Counter()
    nodes = {}
    paths: dict[str, dict[str, int]] = {}
    for name, weight, hits in zip(("keyword", "semantic"), weights, (keyword, semantic)):
        for rank, hit in enumerate(hits, 1):
            node_id = hit.node.node_id
            if name in paths.setdefault(node_id, {}):
                continue
            paths[node_id][name] = rank
            scores[node_id] += weight / (60 + rank)
            nodes[node_id] = hit.node
    anchors = set(features.technical_tokens + features.academic_terms)
    if enhanced and anchors:
        for node_id, node in nodes.items():
            # The bonus is bounded to avoid overwhelming dual-path support.
            coverage = len(anchors.intersection(tokenize(node.text))) / len(anchors)
            scores[node_id] += 0.002 * coverage
    selected = []
    seen = set()
    for node_id in sorted(nodes, key=lambda key: (-scores[key], key)):
        node = nodes[node_id]
        content = normalize(node.text).strip()
        if content in seen:
            continue
        selected.append(NodeWithScore(node=node, score=scores[node_id]))
        seen.add(content)
        if len(selected) >= top_k:
            break
    return selected, {
        "features": asdict(features),
        "weights": dict(zip(("keyword", "semantic"), weights)),
        "paths": paths,
    }


def sufficiency(
    query: str, hits: list[NodeWithScore], *, keyword_available: bool, semantic_available: bool
) -> str:
    if not keyword_available and not semantic_available:
        return "RETRIEVAL_UNAVAILABLE"
    if not hits:
        return "INSUFFICIENT"
    features = analyze_query(query)
    anchors = set(features.academic_terms + features.technical_tokens)
    terms = anchors or {term for term in tokenize(query) if len(term) > 1}
    if not terms:
        return "UNKNOWN"
    coverage = max(len(terms.intersection(tokenize(hit.node.text))) / len(terms) for hit in hits)
    if coverage >= 0.75 and (anchors or len(terms) >= 3):
        return "SUFFICIENT"
    if coverage > 0:
        return "PARTIAL"
    return "UNKNOWN" if semantic_available else "INSUFFICIENT"


def live_source(node: Any, raw_root: Path) -> str | None:
    """Limit preview evidence to a current file under the same KB raw root."""
    metadata = node.metadata
    key = metadata.get("document_key")
    source = metadata.get("file_path")
    if not key and not source:
        return None
    try:
        root = raw_root.resolve()
        target = (root / (key or source)).resolve()
        relative = target.relative_to(root)
        if target.is_file():
            return relative.as_posix()
    except (ValueError, OSError, RuntimeError):
        pass
    return None
