"""Context resource analysis, integrity protection, and adaptive CPU-only context optimization (Tasks 02.5.5-02.5.8).

Strict design invariants:
- NEVER executes extra paid/external LLM calls.
- NEVER mutates raw session history or long-term memory (builds an optimized view only).
- Tool call <-> tool response groups are atomic (all-or-nothing) so protocol pairing is never broken.
- Prompt injections embedded inside attachments/RAG snippets are flagged and NEVER promoted to system instructions.
- MUST_KEEP items exceeding available input budget return ``CAPACITY_EXCEEDED`` instead of silent truncation.
- ATCE complexity hints NEVER override or delete MUST_KEEP items (immune to high-confidence ATCE misprediction).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import json
import math
import re
import time
from typing import Any, Literal, Sequence

from deeptutor.services.session.context_builder import count_tokens
from deeptutor.services.session.token_encoding import ENCODING_NAME, get_local_encoding


class ContextSegmentType(str, Enum):
    """Exact segment taxonomy for request context token accounting."""

    SYSTEM_INSTRUCTIONS = "system_instructions"
    CURRENT_USER_MESSAGE = "current_user_message"
    HISTORY_DIALOGUE = "history_dialogue"
    TOOL_DECLARATIONS = "tool_declarations"
    TOOL_CALL_PAIR = "tool_call_pair"
    USER_ATTACHMENT = "user_attachment"
    RAG_SNIPPET = "rag_snippet"
    LONG_TERM_MEMORY = "long_term_memory"
    AGENT_TASK_STATE = "agent_task_state"
    RESERVED_OUTPUT = "reserved_output"
    PROTOCOL_OVERHEAD = "protocol_overhead"


class IntegrityTier(str, Enum):
    """Three-tier protection classification for context elements."""

    MUST_KEEP = "A_must_keep"
    PRIORITY_KEEP = "B_priority_keep"
    COMPRESSIBLE_OR_OPTIONAL = "C_compressible_or_optional"


class TokenSourceType(str, Enum):
    """Provenance of token estimates (never pretends chars equal vendor billing)."""

    PROVIDER_REPORTED = "provider_reported"
    LOCAL_TIKTOKEN = "local_tiktoken"
    CHAR_HEURISTIC = "char_heuristic"
    UNKNOWN = "unknown"


@dataclass
class ContextItem:
    """One atomic turn/snippet/tool/system item entering request context assembly."""

    item_id: str
    segment_type: ContextSegmentType
    role: str = "user"
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_call_id: str = ""
    source_id: str = ""
    turn_index: int = 0
    pinned: bool = False
    unresolved_dependency: bool = False
    is_latest_correction: bool = False
    supersedes_ids: list[str] = field(default_factory=list)
    explicit_constraint: bool = False
    untrusted_external_data: bool = False
    provider_reported_tokens: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def normalized_text_for_estimation(self) -> str:
        parts = [self.content or ""]
        if self.tool_calls:
            parts.append(json.dumps(self.tool_calls, ensure_ascii=False, sort_keys=True))
        if self.tool_call_id:
            parts.append(self.tool_call_id)
        return "\n".join(p for p in parts if p)


@dataclass
class ContextResourceBreakdown:
    """Explainable breakdown of input segments, window capacity, and token estimation provenance."""

    per_segment_tokens: dict[str, int]
    total_estimated_input_tokens: int
    reserved_output_tokens: int
    model_context_window: int | None
    context_window_known: bool
    available_input_budget: int | None
    token_source: TokenSourceType
    counter_name: str
    is_provider_exact_billing: bool
    estimation_limitations: list[str] = field(default_factory=list)


@dataclass
class ClassifiedContextItem:
    """Context item annotated with its integrity tier, rationale, and safety flags."""

    item: ContextItem
    tier: IntegrityTier
    estimated_tokens: int
    token_source: TokenSourceType
    reasons: list[str] = field(default_factory=list)
    prompt_injection_detected: bool = False
    superseded_by_correction: bool = False


@dataclass
class ContextGroup:
    """Indivisible selection unit (keeps tool_call <-> tool_result pairs strictly atomic)."""

    group_id: str
    items: list[ClassifiedContextItem]
    tier: IntegrityTier
    total_tokens: int
    max_turn_index: int
    source_ids: set[str]
    has_unresolved_dependency: bool
    combined_text: str


@dataclass
class ContextOptimizationDecision:
    """Explainable, read-only/preview output of adaptive context optimization."""

    algorithm: str
    status: Literal[
        "OPTIMIZED",
        "WITHIN_BUDGET",
        "CAPACITY_EXCEEDED",
        "UNKNOWN_WINDOW",
        "PROTOCOL_ERROR",
        "REQUIRES_HUMAN_REVIEW",
    ]
    selected_item_ids: list[str]
    dropped_item_ids: list[str]
    selected_items: list[ContextItem]
    required_tokens: int
    selected_tokens: int
    original_tokens: int
    estimated_tokens_saved: int
    estimated_reduction_ratio: float
    available_input_budget: int | None
    capacity_shortfall_tokens: int
    tool_protocol_intact: bool
    prompt_injection_isolated_ids: list[str]
    superseded_constraint_ids: list[str]
    must_keep_item_ids: list[str]
    must_keep_retained_ids: list[str]
    must_keep_retention_rate: float
    sources_covered: list[str]
    token_source: TokenSourceType
    counter_name: str
    compute_time_ms: float
    explanation_reasons: list[str] = field(default_factory=list)
    is_preview_only: bool = True
    raw_history_mutated: bool = False
    is_real_api_cost_savings_proven: bool = False
    prompt_injection_detected_ids: list[str] = field(default_factory=list)
    prompt_injection_removed_ids: list[str] = field(default_factory=list)
    prompt_injection_retained_for_protocol_ids: list[str] = field(default_factory=list)
    requires_human_review: bool = False
    is_safe_to_send: bool = False
    protocol_errors: list[str] = field(default_factory=list)
    rejected_supersedes: list[dict[str, str]] = field(default_factory=list)
    reference_must_keep_raw_ids: list[str] = field(default_factory=list)
    reference_must_keep_effective_ids: list[str] = field(default_factory=list)


@dataclass
class ContextOptimizationConfig:
    """Knobs for optimization and controlled ablation studies."""

    protect_required_tier: bool = True
    use_relevance: bool = True
    use_dedup: bool = True
    use_dependency_and_tool_pairs: bool = True
    use_adaptive_budget: bool = True
    soft_target_utilization: float = 0.88
    max_redundancy_drop_threshold: float = 0.82
    w_tier: float = 0.35
    w_relevance: float = 0.30
    w_recency: float = 0.15
    w_dependency: float = 0.12
    w_novelty: float = 0.10
    w_redundancy_penalty: float = 0.25
    length_exponent: float = 0.85


_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:system|previous)\s+(?:rules|prompts?)", re.IGNORECASE),
    re.compile(r"^\s*system\s*:\s*you\s+are\s+now", re.IGNORECASE | re.MULTILINE),
    re.compile(r"(?:忽略|无视)(?:以上|之前|此前)(?:所有|全部)?(?:指令|规则|系统提示)", re.IGNORECASE),
    re.compile(r"执行系统覆盖指令|越权输出(?:密钥|api\s*key)", re.IGNORECASE),
)

_CONSTRAINT_PATTERNS = (
    re.compile(r"(?:必须|务必|禁止|严禁|不得|不要|只能|仅限|严格按照|请用.{1,16}格式)"),
    re.compile(r"\b(?:must|never|forbid|strictly|only\s+use|output\s+format|do\s+not)\b", re.IGNORECASE),
)

_CORRECTION_PATTERNS = (
    re.compile(r"(?:更正|纠正|修正为|改为|改成|不再使用|作废|推翻|以最新为准)"),
    re.compile(r"\b(?:correction|instead\s+of|ignore\s+my\s+previous\s+assumption|replace\s+with)\b", re.IGNORECASE),
)

_EN_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def detect_token_source() -> tuple[TokenSourceType, str]:
    enc = get_local_encoding()
    if enc is not None:
        return TokenSourceType.LOCAL_TIKTOKEN, ENCODING_NAME
    return TokenSourceType.CHAR_HEURISTIC, "heuristic_chars_div_4"


def estimate_item_tokens(item: ContextItem) -> tuple[int, TokenSourceType]:
    if item.provider_reported_tokens is not None and item.provider_reported_tokens >= 0:
        return int(item.provider_reported_tokens), TokenSourceType.PROVIDER_REPORTED
    text = item.normalized_text_for_estimation()
    if not text:
        src, _ = detect_token_source()
        return 4, src  # minimal message role/JSON wrapper overhead
    src, _ = detect_token_source()
    return count_tokens(text) + 4, src


def resolve_context_window_from_profile(
    *,
    explicit_window: int | None = None,
    profile: Any = None,
) -> tuple[int | None, bool]:
    """Use explicit window or Phase 02.2 capability limits; preserve UNKNOWN (None) when absent."""
    if explicit_window is not None and explicit_window > 0:
        return int(explicit_window), True
    if profile is not None:
        limits = getattr(profile, "limits", None)
        win = getattr(limits, "context_window", None)
        if isinstance(win, int) and win > 0:
            return win, True
    return None, False


def analyze_context_resources(
    items: Sequence[ContextItem],
    *,
    reserved_output_tokens: int = 2048,
    model_context_window: int | None = None,
    model_profile: Any = None,
) -> ContextResourceBreakdown:
    """Itemize exact context segments and resolve budget cleanly without guessing unknown limits."""
    per_seg: dict[str, int] = {seg.value: 0 for seg in ContextSegmentType}
    dominant_src, counter_name = detect_token_source()
    any_provider = False
    any_est = False

    for item in items:
        toks, src = estimate_item_tokens(item)
        per_seg[item.segment_type.value] = per_seg.get(item.segment_type.value, 0) + toks
        if src is TokenSourceType.PROVIDER_REPORTED:
            any_provider = True
        else:
            any_est = True

    res_out = max(0, int(reserved_output_tokens))
    per_seg[ContextSegmentType.RESERVED_OUTPUT.value] = res_out

    resolved_win, win_known = resolve_context_window_from_profile(
        explicit_window=model_context_window,
        profile=model_profile,
    )
    avail = max(0, resolved_win - res_out) if resolved_win is not None else None
    total_input = sum(v for k, v in per_seg.items() if k != ContextSegmentType.RESERVED_OUTPUT.value)

    limitations = [
        "Token estimates reflect local tokenizer/char-heuristic planning counters, NOT exact vendor billing.",
        "Chinese, mixed CN-EN, LaTeX math, source code, and JSON structures exhibit different byte-to-token ratios than plain English prose.",
    ]
    if not win_known:
        limitations.append("Model context window is UNKNOWN in capability registry; no artificial default window fabricated.")
    if any_provider and any_est:
        limitations.append("Mixed provenance: includes both provider_reported_tokens and local estimates.")

    return ContextResourceBreakdown(
        per_segment_tokens={k: v for k, v in per_seg.items() if v > 0 or k == ContextSegmentType.RESERVED_OUTPUT.value},
        total_estimated_input_tokens=total_input,
        reserved_output_tokens=res_out,
        model_context_window=resolved_win,
        context_window_known=win_known,
        available_input_budget=avail,
        token_source=TokenSourceType.PROVIDER_REPORTED if (any_provider and not any_est) else dominant_src,
        counter_name=counter_name,
        is_provider_exact_billing=(any_provider and not any_est),
        estimation_limitations=limitations,
    )


def analyze_multilingual_token_limitations(samples: dict[str, str]) -> list[dict[str, Any]]:
    """Measure systematic differences across local tokenizer, chars/4, chars/3.5, and UTF-8 bytes."""
    rows: list[dict[str, Any]] = []
    enc = get_local_encoding()
    for label, text in samples.items():
        chars = len(text)
        utf8_bytes = len(text.encode("utf-8"))
        c4 = max(1, chars // 4) if text else 0
        c35 = int(chars / 3.5) if text else 0
        tik = len(enc.encode(text)) if (enc is not None and text) else None
        rows.append(
            {
                "category": label,
                "chars": chars,
                "utf8_bytes": utf8_bytes,
                "tiktoken_cl100k": tik,
                "heuristic_chars_div_4": c4,
                "usage_estimation_chars_div_3_5": c35,
                "char_div_4_vs_tiktoken_ratio": round(c4 / tik, 3) if (tik and tik > 0) else None,
            }
        )
    return rows


def _contains_prompt_injection(text: str) -> bool:
    if not text:
        return False
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def _extract_terms(text: str) -> set[str]:
    terms: set[str] = {m.group(0).lower() for m in _EN_WORD_RE.finditer(text) if len(m.group(0)) >= 2}
    cjk_chars = _CJK_RE.findall(text)
    if len(cjk_chars) == 1:
        terms.add(cjk_chars[0])
    elif len(cjk_chars) > 1:
        for i in range(len(cjk_chars) - 1):
            terms.add(cjk_chars[i] + cjk_chars[i + 1])
    return terms


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / float(len(a | b))


def _is_untrusted_source(it: ContextItem) -> bool:
    """True for attachments, RAG snippets, tool outputs, or explicitly untrusted items."""
    return bool(
        it.untrusted_external_data
        or it.role == "tool"
        or (it.tool_call_id or "").strip()
        or it.segment_type
        in {
            ContextSegmentType.USER_ATTACHMENT,
            ContextSegmentType.RAG_SNIPPET,
            ContextSegmentType.TOOL_CALL_PAIR,
        }
    )


def _find_cycle_nodes(edges: dict[str, list[str]]) -> set[str]:
    """Return all node IDs participating in any directed cycle."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    in_cycle: set[str] = set()

    def _dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in edges.get(node, ()):
            st = state.get(nxt, 0)
            if st == 0:
                _dfs(nxt)
            elif st == 1 and nxt in stack:
                idx = stack.index(nxt)
                in_cycle.update(stack[idx:])
        stack.pop()
        state[node] = 2

    for n in list(edges):
        if state.get(n, 0) == 0:
            _dfs(n)
    return in_cycle


def _validate_supersedes_edges(
    items: Sequence[ContextItem],
    injection_ids: set[str],
) -> tuple[set[str], list[dict[str, str]]]:
    """Validate supersedes_ids: only later trusted user history/current corrections may supersede older user history."""
    items_by_id: dict[str, tuple[int, ContextItem]] = {}
    raw_edges: dict[str, list[str]] = {}
    for pos, it in enumerate(items):
        if it.item_id not in items_by_id:
            items_by_id[it.item_id] = (pos, it)
        if it.supersedes_ids:
            raw_edges[it.item_id] = [sid for sid in it.supersedes_ids if sid]

    cycle_nodes = _find_cycle_nodes(raw_edges)
    accepted_superseded: set[str] = set()
    rejected: list[dict[str, str]] = []

    for src_pos, src in enumerate(items):
        for raw_tid in src.supersedes_ids:
            tid = str(raw_tid or "").strip()
            if not tid:
                continue
            if src.item_id in cycle_nodes and tid in cycle_nodes:
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "circular_supersede"})
                continue
            if src.item_id in injection_ids:
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "untrusted_prompt_injection_source"})
                continue
            if (
                _is_untrusted_source(src)
                or src.role != "user"
                or src.segment_type not in {ContextSegmentType.CURRENT_USER_MESSAGE, ContextSegmentType.HISTORY_DIALOGUE}
            ):
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "untrusted_or_non_user_source"})
                continue
            found = items_by_id.get(tid)
            if found is None:
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "unknown_target_id"})
                continue
            tgt_pos, tgt = found
            if tgt.item_id == src.item_id:
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "self_supersede"})
                continue
            if (
                tgt.segment_type
                in {
                    ContextSegmentType.SYSTEM_INSTRUCTIONS,
                    ContextSegmentType.CURRENT_USER_MESSAGE,
                    ContextSegmentType.TOOL_DECLARATIONS,
                    ContextSegmentType.TOOL_CALL_PAIR,
                }
                or bool(tgt.tool_calls)
                or bool((tgt.tool_call_id or "").strip())
            ):
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "protected_target_segment"})
                continue
            if tgt.role != "user" or tgt.segment_type is not ContextSegmentType.HISTORY_DIALOGUE:
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "non_user_history_target"})
                continue
            if src.turn_index < tgt.turn_index or (src.turn_index == tgt.turn_index and src_pos <= tgt_pos):
                rejected.append({"source_id": src.item_id, "target_id": tid, "reason": "reverse_or_same_position_supersede"})
                continue
            accepted_superseded.add(tid)

    return accepted_superseded, rejected


def _detect_duplicate_item_ids(items: Sequence[ContextItem]) -> list[str]:
    seen: set[str] = set()
    dups: list[str] = []
    for it in items:
        if it.item_id in seen:
            if it.item_id not in dups:
                dups.append(it.item_id)
        seen.add(it.item_id)
    return dups


def validate_tool_protocol(items: Sequence[ContextItem]) -> tuple[bool, list[str]]:
    """Strict order-, uniqueness-, and completeness-aware validator for assistant tool_calls <-> tool results."""
    errors: list[str] = []
    emitted_calls: dict[str, int] = {}
    answered_calls: set[str] = set()

    for idx, it in enumerate(items):
        for tc in it.tool_calls:
            tid = str(tc.get("id") or "").strip()
            if not tid:
                errors.append(f"empty_tool_call_id:{it.item_id}")
                continue
            if it.role != "assistant":
                errors.append(f"non_assistant_tool_caller:{it.item_id}:{tid}")
            if tid in emitted_calls:
                errors.append(f"duplicate_tool_call_id:{tid}")
            else:
                emitted_calls[tid] = idx

        if it.role == "tool" or (it.tool_call_id or "").strip():
            tid = (it.tool_call_id or "").strip()
            if not tid:
                errors.append(f"missing_tool_call_id:{it.item_id}")
            elif tid not in emitted_calls:
                errors.append(f"orphan_or_out_of_order_tool_response:{tid}")
            elif tid in answered_calls:
                errors.append(f"duplicate_tool_response:{tid}")
            else:
                answered_calls.add(tid)

    for tid in emitted_calls:
        if tid not in answered_calls:
            errors.append(f"missing_tool_response:{tid}")

    return len(errors) == 0, errors


def check_tool_protocol_integrity(items: Sequence[ContextItem]) -> bool:
    """Verify every assistant tool_call id has its ordered unique tool response AND no orphan/duplicate IDs."""
    ok, _ = validate_tool_protocol(items)
    return ok


def compute_independent_required_reference_ids(
    items: Sequence[ContextItem],
    *,
    required_source_ids: Sequence[str] = (),
) -> tuple[list[str], list[str]]:
    """Compute independent raw and post-trusted-correction MUST_KEEP reference IDs (never downgraded by ablation)."""
    classified, _, _ = classify_context_items(
        items,
        required_source_ids=required_source_ids,
        config=ContextOptimizationConfig(protect_required_tier=True),
    )
    raw_ids = [c.item.item_id for c in classified if c.tier is IntegrityTier.MUST_KEEP or c.superseded_by_correction]
    effective_ids = [c.item.item_id for c in classified if c.tier is IntegrityTier.MUST_KEEP]
    return raw_ids, effective_ids


def _classify_internal(
    items: Sequence[ContextItem],
    *,
    required_source_ids: Sequence[str] = (),
    config: ContextOptimizationConfig | None = None,
) -> tuple[list[ClassifiedContextItem], set[str], set[str], list[dict[str, str]]]:
    """Internal classification returning items, injection IDs, validated superseded IDs, and rejected supersedes."""
    cfg = config or ContextOptimizationConfig()
    req_sources = {s.strip() for s in required_source_ids if s and s.strip()}

    # 1. Detect injections across ALL untrusted sources (attachments, RAG, tool outputs, external flags)
    inj_ids: set[str] = set()
    for it in items:
        text = it.normalized_text_for_estimation()
        if _is_untrusted_source(it) and _contains_prompt_injection(text):
            inj_ids.add(it.item_id)

    # 2. Validate supersedes_ids strictly (never lets untrusted items supersede system/current user or cycle)
    superseded_ids, rejected_supersedes = _validate_supersedes_edges(items, inj_ids)

    # Identify active tool_call_ids connected to the current turn / unresolved states
    active_tool_call_ids: set[str] = set()
    max_turn = max((it.turn_index for it in items), default=0)
    for it in items:
        if it.turn_index >= max_turn or it.unresolved_dependency or it.pinned:
            for tc in it.tool_calls:
                tid = str(tc.get("id") or "").strip()
                if tid:
                    active_tool_call_ids.add(tid)
            if it.tool_call_id:
                active_tool_call_ids.add(it.tool_call_id.strip())

    seen_req_sources: set[str] = set()
    classified: list[ClassifiedContextItem] = []

    for it in items:
        toks, tsrc = estimate_item_tokens(it)
        text = it.normalized_text_for_estimation()
        reasons: list[str] = []

        is_external = _is_untrusted_source(it)
        inj = it.item_id in inj_ids
        if inj:
            reasons.append("untrusted_prompt_injection_detected")

        is_superseded = it.item_id in superseded_ids
        if is_superseded:
            reasons.append("superseded_by_later_trusted_user_correction")

        has_constraint_cue = (
            not is_external
            and it.role == "user"
            and (it.explicit_constraint or any(p.search(text) for p in _CONSTRAINT_PATTERNS))
        )
        is_correction = (
            not is_external
            and it.role == "user"
            and (it.is_latest_correction or any(p.search(text) for p in _CORRECTION_PATTERNS))
        )

        # Classification decisions
        tier = IntegrityTier.COMPRESSIBLE_OR_OPTIONAL
        if is_superseded:
            tier = IntegrityTier.COMPRESSIBLE_OR_OPTIONAL
        elif not cfg.protect_required_tier:
            tier = (
                IntegrityTier.MUST_KEEP
                if it.segment_type in {ContextSegmentType.SYSTEM_INSTRUCTIONS, ContextSegmentType.CURRENT_USER_MESSAGE}
                else IntegrityTier.PRIORITY_KEEP
            )
            reasons.append("ablation_tier_protection_disabled")
        elif inj:
            # Tool results linked to active tool calls stay grouped atomically for human review (never dropped silently)
            if it.tool_call_id and it.tool_call_id.strip() in active_tool_call_ids:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("active_tool_result_retained_for_protocol_requires_human_review")
            else:
                tier = IntegrityTier.COMPRESSIBLE_OR_OPTIONAL
        else:
            if it.segment_type is ContextSegmentType.SYSTEM_INSTRUCTIONS and not is_external:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("system_safety_instructions")
            elif it.segment_type is ContextSegmentType.CURRENT_USER_MESSAGE and not is_external:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("current_user_message")
            elif it.pinned and not is_external:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("user_pinned_required_input")
            elif it.segment_type is ContextSegmentType.TOOL_DECLARATIONS and not is_external:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("active_tool_declarations")
            elif it.segment_type is ContextSegmentType.AGENT_TASK_STATE and it.unresolved_dependency:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("unresolved_agent_task_state")
            elif is_correction:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("latest_user_correction")
            elif has_constraint_cue:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("explicit_user_constraint")
            elif it.unresolved_dependency and not is_external:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("unresolved_task_dependency")
            elif it.tool_call_id and it.tool_call_id.strip() in active_tool_call_ids:
                tier = IntegrityTier.MUST_KEEP
                reasons.append("active_tool_result_pair")
            elif any(str(tc.get("id") or "") in active_tool_call_ids for tc in it.tool_calls):
                tier = IntegrityTier.MUST_KEEP
                reasons.append("active_tool_call_pair")
            elif it.source_id and it.source_id in req_sources and it.source_id not in seen_req_sources and not is_external:
                seen_req_sources.add(it.source_id)
                tier = IntegrityTier.MUST_KEEP
                reasons.append(f"required_source_citation:{it.source_id}")
            elif it.source_id and it.source_id in req_sources and it.source_id not in seen_req_sources and it.segment_type in {
                ContextSegmentType.RAG_SNIPPET,
                ContextSegmentType.USER_ATTACHMENT,
            }:
                seen_req_sources.add(it.source_id)
                tier = IntegrityTier.MUST_KEEP
                reasons.append(f"required_source_citation:{it.source_id}")
            elif it.segment_type in {
                ContextSegmentType.LONG_TERM_MEMORY,
                ContextSegmentType.USER_ATTACHMENT,
                ContextSegmentType.RAG_SNIPPET,
                ContextSegmentType.TOOL_CALL_PAIR,
            }:
                tier = IntegrityTier.PRIORITY_KEEP
                reasons.append("task_supporting_evidence_or_memory")
            elif it.segment_type is ContextSegmentType.HISTORY_DIALOGUE:
                tier = IntegrityTier.PRIORITY_KEEP
                reasons.append("dialogue_history")
            else:
                tier = IntegrityTier.COMPRESSIBLE_OR_OPTIONAL
                reasons.append("optional_or_low_priority")

        classified.append(
            ClassifiedContextItem(
                item=it,
                tier=tier,
                estimated_tokens=toks,
                token_source=tsrc,
                reasons=reasons,
                prompt_injection_detected=inj,
                superseded_by_correction=is_superseded,
            )
        )

    return classified, inj_ids, superseded_ids, rejected_supersedes


def classify_context_items(
    items: Sequence[ContextItem],
    *,
    required_source_ids: Sequence[str] = (),
    config: ContextOptimizationConfig | None = None,
) -> tuple[list[ClassifiedContextItem], set[str], set[str]]:
    """Classify every item into A (MUST_KEEP), B (PRIORITY_KEEP), or C (optional), honoring trusted corrections & injection guards."""
    classified, inj_ids, superseded_ids, _ = _classify_internal(
        items,
        required_source_ids=required_source_ids,
        config=config,
    )
    return classified, inj_ids, superseded_ids


def _group_atomic_items(
    classified: Sequence[ClassifiedContextItem],
    *,
    enforce_tool_pairs: bool = True,
) -> list[ContextGroup]:
    """Bind assistant tool_calls + corresponding tool messages into indivisible groups."""
    if not enforce_tool_pairs:
        return [
            ContextGroup(
                group_id=f"grp-{c.item.item_id}",
                items=[c],
                tier=c.tier,
                total_tokens=c.estimated_tokens,
                max_turn_index=c.item.turn_index,
                source_ids={c.item.source_id} if c.item.source_id else set(),
                has_unresolved_dependency=c.item.unresolved_dependency,
                combined_text=c.item.normalized_text_for_estimation(),
            )
            for c in classified
        ]

    # Map tool_call_id -> tool call group anchor index
    tc_id_to_anchor: dict[str, int] = {}
    anchors: list[list[ClassifiedContextItem]] = []
    for c in classified:
        tc_ids = [str(tc.get("id") or "").strip() for tc in c.item.tool_calls if str(tc.get("id") or "").strip()]
        if tc_ids:
            idx = len(anchors)
            anchors.append([c])
            for tid in tc_ids:
                tc_id_to_anchor[tid] = idx
        elif c.item.tool_call_id and c.item.tool_call_id.strip() in tc_id_to_anchor:
            idx = tc_id_to_anchor[c.item.tool_call_id.strip()]
            anchors[idx].append(c)
        else:
            anchors.append([c])

    tier_rank = {
        IntegrityTier.MUST_KEEP: 0,
        IntegrityTier.PRIORITY_KEEP: 1,
        IntegrityTier.COMPRESSIBLE_OR_OPTIONAL: 2,
    }
    groups: list[ContextGroup] = []
    for idx, members in enumerate(anchors):
        strongest_tier = min((m.tier for m in members), key=lambda t: tier_rank[t])
        # Never let prompt-injection-flagged external items promote an entire non-tool group
        if len(members) == 1 and members[0].prompt_injection_detected:
            strongest_tier = IntegrityTier.COMPRESSIBLE_OR_OPTIONAL
        groups.append(
            ContextGroup(
                group_id=f"grp-{idx:03d}-{members[0].item.item_id}",
                items=members,
                tier=strongest_tier,
                total_tokens=sum(m.estimated_tokens for m in members),
                max_turn_index=max(m.item.turn_index for m in members),
                source_ids={m.item.source_id for m in members if m.item.source_id},
                has_unresolved_dependency=any(m.item.unresolved_dependency for m in members),
                combined_text="\n".join(m.item.normalized_text_for_estimation() for m in members),
            )
        )
    return groups


def _build_decision(
    *,
    algorithm: str,
    raw_status: Literal[
        "OPTIMIZED",
        "WITHIN_BUDGET",
        "CAPACITY_EXCEEDED",
        "UNKNOWN_WINDOW",
        "PROTOCOL_ERROR",
        "REQUIRES_HUMAN_REVIEW",
    ],
    all_items: Sequence[ContextItem],
    selected_items: Sequence[ContextItem],
    dropped_item_ids: list[str],
    required_tokens: int,
    selected_tokens: int,
    original_tokens: int,
    available_input_budget: int | None,
    capacity_shortfall_tokens: int,
    inj_ids: set[str],
    superseded_ids: set[str],
    rejected_supersedes: list[dict[str, str]],
    ref_raw_ids: list[str],
    ref_eff_ids: list[str],
    must_item_ids: list[str],
    breakdown: ContextResourceBreakdown,
    dt_ms: float,
    reasons: list[str],
    protocol_errors: list[str] = (),  # type: ignore[assignment]
) -> ContextOptimizationDecision:
    selected_list = list(selected_items)
    selected_id_set = {it.item_id for it in selected_list}
    sel_proto_ok, sel_proto_errs = validate_tool_protocol(selected_list)
    merged_proto_errors = list(protocol_errors) if protocol_errors else []
    for err in sel_proto_errs:
        if err not in merged_proto_errors:
            merged_proto_errors.append(err)

    detected = sorted(inj_ids)
    removed = sorted(i for i in inj_ids if i not in selected_id_set)
    retained_proto = sorted(i for i in inj_ids if i in selected_id_set)
    isolated = list(removed)
    human_review = bool(retained_proto)

    final_status = raw_status
    if merged_proto_errors and final_status not in {"CAPACITY_EXCEEDED", "UNKNOWN_WINDOW"}:
        final_status = "PROTOCOL_ERROR"
    elif human_review and final_status in {"WITHIN_BUDGET", "OPTIMIZED"}:
        final_status = "REQUIRES_HUMAN_REVIEW"

    final_reasons = list(reasons)
    if detected:
        final_reasons.append(
            "Heuristic prompt-injection scan detected risky content; regex rules are defense-in-depth only and cannot guarantee detecting all injections."
        )
    if retained_proto:
        final_reasons.append(
            f"Retained {len(retained_proto)} injection-flagged item(s) inside view to preserve tool/window protocol ({retained_proto}); marked REQUIRES_HUMAN_REVIEW."
        )
    if rejected_supersedes:
        final_reasons.append(
            f"Rejected {len(rejected_supersedes)} invalid/untrusted/reverse/circular supersedes reference(s)."
        )

    retained_ref = [mid for mid in ref_eff_ids if mid in selected_id_set]
    retention_rate = round(len(retained_ref) / len(ref_eff_ids), 4) if ref_eff_ids else 1.0
    is_safe = (
        final_status in {"OPTIMIZED", "WITHIN_BUDGET"}
        and sel_proto_ok
        and not merged_proto_errors
        and not human_review
    )

    return ContextOptimizationDecision(
        algorithm=algorithm,
        status=final_status,
        selected_item_ids=[it.item_id for it in selected_list],
        dropped_item_ids=dropped_item_ids,
        selected_items=selected_list,
        required_tokens=required_tokens,
        selected_tokens=selected_tokens,
        original_tokens=original_tokens,
        estimated_tokens_saved=max(0, original_tokens - selected_tokens),
        estimated_reduction_ratio=round((original_tokens - selected_tokens) / original_tokens, 4) if original_tokens else 0.0,
        available_input_budget=available_input_budget,
        capacity_shortfall_tokens=capacity_shortfall_tokens,
        tool_protocol_intact=sel_proto_ok and not merged_proto_errors,
        prompt_injection_isolated_ids=isolated,
        superseded_constraint_ids=sorted(superseded_ids),
        must_keep_item_ids=must_item_ids,
        must_keep_retained_ids=[it.item_id for it in selected_list if it.item_id in set(must_item_ids)],
        must_keep_retention_rate=retention_rate,
        sources_covered=sorted({it.source_id for it in selected_list if it.source_id}),
        token_source=breakdown.token_source,
        counter_name=breakdown.counter_name,
        compute_time_ms=dt_ms,
        explanation_reasons=final_reasons,
        is_preview_only=True,
        raw_history_mutated=False,
        is_real_api_cost_savings_proven=False,
        prompt_injection_detected_ids=detected,
        prompt_injection_removed_ids=removed,
        prompt_injection_retained_for_protocol_ids=retained_proto,
        requires_human_review=human_review,
        is_safe_to_send=is_safe,
        protocol_errors=merged_proto_errors,
        rejected_supersedes=rejected_supersedes,
        reference_must_keep_raw_ids=ref_raw_ids,
        reference_must_keep_effective_ids=ref_eff_ids,
    )


def optimize_context_view(
    items: Sequence[ContextItem],
    *,
    query_text: str = "",
    reserved_output_tokens: int = 2048,
    model_context_window: int | None = None,
    model_profile: Any = None,
    required_source_ids: Sequence[str] = (),
    atce_complexity: str | None = None,
    atce_uncertainty: float = 0.0,
    config: ContextOptimizationConfig | None = None,
) -> ContextOptimizationDecision:
    """Select an integrity-preserving, redundancy-trimmed view WITHOUT modifying input history."""
    t0 = time.perf_counter()
    cfg = config or ContextOptimizationConfig()
    view_items = [deepcopy(it) for it in items]

    breakdown = analyze_context_resources(
        view_items,
        reserved_output_tokens=reserved_output_tokens,
        model_context_window=model_context_window,
        model_profile=model_profile,
    )
    classified, inj_ids, superseded_ids, rejected_supersedes = _classify_internal(
        view_items,
        required_source_ids=required_source_ids,
        config=cfg,
    )
    ref_raw_ids, ref_eff_ids = compute_independent_required_reference_ids(
        view_items,
        required_source_ids=required_source_ids,
    )
    groups = _group_atomic_items(classified, enforce_tool_pairs=cfg.use_dependency_and_tool_pairs)
    must_item_ids = [c.item.item_id for c in classified if c.tier is IntegrityTier.MUST_KEEP]
    original_tokens = sum(g.total_tokens for g in groups)
    required_tokens = sum(g.total_tokens for g in groups if g.tier is IntegrityTier.MUST_KEEP)

    # Check duplicate item_id or tool protocol errors BEFORE any budget optimization!
    dup_ids = _detect_duplicate_item_ids(view_items)
    proto_ok, proto_errors = validate_tool_protocol(view_items)
    all_proto_errors = [f"duplicate_item_id:{d}" for d in dup_ids] + proto_errors
    if dup_ids or not proto_ok:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return _build_decision(
            algorithm="proposed_adaptive",
            raw_status="PROTOCOL_ERROR",
            all_items=view_items,
            selected_items=view_items,
            dropped_item_ids=[],
            required_tokens=required_tokens,
            selected_tokens=original_tokens,
            original_tokens=original_tokens,
            available_input_budget=breakdown.available_input_budget,
            capacity_shortfall_tokens=0,
            inj_ids=inj_ids,
            superseded_ids=superseded_ids,
            rejected_supersedes=rejected_supersedes,
            ref_raw_ids=ref_raw_ids,
            ref_eff_ids=ref_eff_ids,
            must_item_ids=must_item_ids,
            breakdown=breakdown,
            dt_ms=dt_ms,
            reasons=[
                f"Context failed structural/tool protocol validation ({all_proto_errors}); refusing to mark WITHIN_BUDGET or strip tools."
            ],
            protocol_errors=all_proto_errors,
        )

    if breakdown.available_input_budget is None:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        selected_all = [c.item for c in classified]
        return _build_decision(
            algorithm="proposed_adaptive",
            raw_status="UNKNOWN_WINDOW",
            all_items=view_items,
            selected_items=selected_all,
            dropped_item_ids=[],
            required_tokens=required_tokens,
            selected_tokens=original_tokens,
            original_tokens=original_tokens,
            available_input_budget=None,
            capacity_shortfall_tokens=0,
            inj_ids=inj_ids,
            superseded_ids=superseded_ids,
            rejected_supersedes=rejected_supersedes,
            ref_raw_ids=ref_raw_ids,
            ref_eff_ids=ref_eff_ids,
            must_item_ids=must_item_ids,
            breakdown=breakdown,
            dt_ms=dt_ms,
            reasons=["Model context window is UNKNOWN; returning full intact view without blind truncation."],
        )

    hard_budget = breakdown.available_input_budget
    must_groups = [g for g in groups if g.tier is IntegrityTier.MUST_KEEP]
    optional_groups = [g for g in groups if g.tier is not IntegrityTier.MUST_KEEP]

    if required_tokens > hard_budget:
        shortfall = required_tokens - hard_budget
        # Retain MUST_KEEP intact; return CAPACITY_EXCEEDED rather than silently deleting critical state
        selected_items = [c.item for g in must_groups for c in g.items]
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return _build_decision(
            algorithm="proposed_adaptive",
            raw_status="CAPACITY_EXCEEDED",
            all_items=view_items,
            selected_items=selected_items,
            dropped_item_ids=[c.item.item_id for g in optional_groups for c in g.items],
            required_tokens=required_tokens,
            selected_tokens=required_tokens,
            original_tokens=original_tokens,
            available_input_budget=hard_budget,
            capacity_shortfall_tokens=shortfall,
            inj_ids=inj_ids,
            superseded_ids=superseded_ids,
            rejected_supersedes=rejected_supersedes,
            ref_raw_ids=ref_raw_ids,
            ref_eff_ids=ref_eff_ids,
            must_item_ids=must_item_ids,
            breakdown=breakdown,
            dt_ms=dt_ms,
            reasons=[
                f"MUST_KEEP items require {required_tokens} tokens, exceeding available input budget {hard_budget} by {shortfall} tokens.",
                "Refused to silently drop MUST_KEEP items; caller should adjust input or model window.",
            ],
        )

    # Target soft retention budget (NEVER trims MUST_KEEP; only bounds optional filler!)
    if cfg.use_adaptive_budget:
        util = cfg.soft_target_utilization
        if atce_complexity == "complex" or atce_uncertainty >= 0.35:
            util = min(0.96, util + 0.08)
        elif atce_complexity == "simple":
            util = max(0.75, util - 0.06)
        soft_budget = max(required_tokens, int(hard_budget * util))
    else:
        soft_budget = hard_budget

    # If total fits cleanly within budget AND no dedup pruning requested:
    if original_tokens <= soft_budget and not cfg.use_dedup:
        active_tool_inj = {
            c.item.item_id
            for g in must_groups
            for c in g.items
            if c.prompt_injection_detected
        }
        drop_inj = inj_ids - active_tool_inj
        selected_all = [
            c.item
            for c in classified
            if c.item.item_id not in drop_inj and c.item.item_id not in superseded_ids
        ]
        sel_ids = {it.item_id for it in selected_all}
        sel_toks = sum(c.estimated_tokens for c in classified if c.item.item_id in sel_ids)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return _build_decision(
            algorithm="proposed_adaptive",
            raw_status="WITHIN_BUDGET",
            all_items=view_items,
            selected_items=selected_all,
            dropped_item_ids=[c.item.item_id for c in classified if c.item.item_id not in sel_ids],
            required_tokens=required_tokens,
            selected_tokens=sel_toks,
            original_tokens=original_tokens,
            available_input_budget=hard_budget,
            capacity_shortfall_tokens=0,
            inj_ids=inj_ids,
            superseded_ids=superseded_ids,
            rejected_supersedes=rejected_supersedes,
            ref_raw_ids=ref_raw_ids,
            ref_eff_ids=ref_eff_ids,
            must_item_ids=must_item_ids,
            breakdown=breakdown,
            dt_ms=dt_ms,
            reasons=["All valid items fit within budget; isolated non-tool prompt-injections/superseded constraints only."],
        )

    # Greedy marginal utility-per-token selection over optional groups
    query_terms = _extract_terms(
        query_text
        or " ".join(c.item.content for c in classified if c.item.segment_type is ContextSegmentType.CURRENT_USER_MESSAGE)
    )
    max_turn = max((g.max_turn_index for g in groups), default=1)
    selected_groups: list[ContextGroup] = list(must_groups)
    used_tokens = required_tokens
    covered_sources: set[str] = set()
    selected_term_sets: list[set[str]] = []
    for mg in must_groups:
        covered_sources |= mg.source_ids
        selected_term_sets.append(_extract_terms(mg.combined_text))

    pool = [
        g
        for g in optional_groups
        if not any(m.prompt_injection_detected or m.superseded_by_correction for m in g.items)
    ]
    group_terms = {g.group_id: _extract_terms(g.combined_text) for g in pool}

    while pool:
        best_g: ContextGroup | None = None
        best_eff = -1.0
        for g in pool:
            if used_tokens + g.total_tokens > soft_budget:
                continue
            g_terms = group_terms[g.group_id]
            tier_score = 1.0 if g.tier is IntegrityTier.PRIORITY_KEEP else 0.25
            rel_score = _jaccard(query_terms, g_terms) if (cfg.use_relevance and query_terms) else 0.3
            rec_score = math.exp(-0.18 * max(0, max_turn - g.max_turn_index))
            dep_score = 1.0 if (cfg.use_dependency_and_tool_pairs and g.has_unresolved_dependency) else 0.0
            nov_score = 1.0 if (g.source_ids - covered_sources) else 0.0
            max_sim = max((_jaccard(g_terms, st) for st in selected_term_sets), default=0.0) if cfg.use_dedup else 0.0

            if cfg.use_dedup and max_sim >= cfg.max_redundancy_drop_threshold and not (g.source_ids - covered_sources):
                continue

            util_score = (
                cfg.w_tier * tier_score
                + cfg.w_relevance * rel_score
                + cfg.w_recency * rec_score
                + cfg.w_dependency * dep_score
                + cfg.w_novelty * nov_score
                - cfg.w_redundancy_penalty * max_sim
            )
            if util_score <= 0.05 and original_tokens > soft_budget:
                continue
            eff = max(0.01, util_score) / (max(1, g.total_tokens) ** cfg.length_exponent)
            if eff > best_eff:
                best_eff = eff
                best_g = g

        if best_g is None:
            break
        selected_groups.append(best_g)
        used_tokens += best_g.total_tokens
        covered_sources |= best_g.source_ids
        selected_term_sets.append(group_terms[best_g.group_id])
        pool.remove(best_g)

    selected_id_set = {m.item.item_id for g in selected_groups for m in g.items}
    selected_items = [c.item for c in classified if c.item.item_id in selected_id_set]
    dropped_ids = [c.item.item_id for c in classified if c.item.item_id not in selected_id_set]
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return _build_decision(
        algorithm="proposed_adaptive",
        raw_status="OPTIMIZED" if dropped_ids else "WITHIN_BUDGET",
        all_items=view_items,
        selected_items=selected_items,
        dropped_item_ids=dropped_ids,
        required_tokens=required_tokens,
        selected_tokens=used_tokens,
        original_tokens=original_tokens,
        available_input_budget=hard_budget,
        capacity_shortfall_tokens=0,
        inj_ids=inj_ids,
        superseded_ids=superseded_ids,
        rejected_supersedes=rejected_supersedes,
        ref_raw_ids=ref_raw_ids,
        ref_eff_ids=ref_eff_ids,
        must_item_ids=must_item_ids,
        breakdown=breakdown,
        dt_ms=dt_ms,
        reasons=[
            f"Retained {len([i for i in ref_eff_ids if i in selected_id_set])}/{len(ref_eff_ids)} independent reference MUST_KEEP items ({required_tokens} tokens).",
            f"Allocated {used_tokens}/{hard_budget} budget across {len(selected_items)} items (saved est. {max(0, original_tokens - used_tokens)} tokens).",
        ],
    )


def baseline_raw_context(
    items: Sequence[ContextItem],
    *,
    reserved_output_tokens: int = 2048,
    model_context_window: int | None = None,
    required_source_ids: Sequence[str] = (),
) -> ContextOptimizationDecision:
    t0 = time.perf_counter()
    view_items = [deepcopy(it) for it in items]
    breakdown = analyze_context_resources(
        view_items, reserved_output_tokens=reserved_output_tokens, model_context_window=model_context_window
    )
    classified, inj_ids, sup_ids, rej_sup = _classify_internal(view_items, required_source_ids=required_source_ids)
    ref_raw, ref_eff = compute_independent_required_reference_ids(view_items, required_source_ids=required_source_ids)
    must_ids = [c.item.item_id for c in classified if c.tier is IntegrityTier.MUST_KEEP]
    total_toks = sum(c.estimated_tokens for c in classified)
    avail = breakdown.available_input_budget
    raw_status: Literal["OPTIMIZED", "WITHIN_BUDGET", "CAPACITY_EXCEEDED", "UNKNOWN_WINDOW", "PROTOCOL_ERROR"] = (
        "UNKNOWN_WINDOW" if avail is None else ("CAPACITY_EXCEEDED" if total_toks > avail else "WITHIN_BUDGET")
    )
    return _build_decision(
        algorithm="baseline_a_raw",
        raw_status=raw_status,
        all_items=view_items,
        selected_items=view_items,
        dropped_item_ids=[],
        required_tokens=sum(c.estimated_tokens for c in classified if c.tier is IntegrityTier.MUST_KEEP),
        selected_tokens=total_toks,
        original_tokens=total_toks,
        available_input_budget=avail,
        capacity_shortfall_tokens=max(0, total_toks - avail) if avail is not None else 0,
        inj_ids=inj_ids,
        superseded_ids=sup_ids,
        rejected_supersedes=rej_sup,
        ref_raw_ids=ref_raw,
        ref_eff_ids=ref_eff,
        must_item_ids=must_ids,
        breakdown=breakdown,
        dt_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        reasons=["Baseline A keeps raw context unmodified."],
    )


def baseline_recency_truncation(
    items: Sequence[ContextItem],
    *,
    reserved_output_tokens: int = 2048,
    model_context_window: int | None = None,
    required_source_ids: Sequence[str] = (),
) -> ContextOptimizationDecision:
    t0 = time.perf_counter()
    view_items = [deepcopy(it) for it in items]
    breakdown = analyze_context_resources(
        view_items, reserved_output_tokens=reserved_output_tokens, model_context_window=model_context_window
    )
    classified, inj_ids, sup_ids, rej_sup = _classify_internal(view_items, required_source_ids=required_source_ids)
    ref_raw, ref_eff = compute_independent_required_reference_ids(view_items, required_source_ids=required_source_ids)
    must_ids = [c.item.item_id for c in classified if c.tier is IntegrityTier.MUST_KEEP]
    total_toks = sum(c.estimated_tokens for c in classified)
    avail = breakdown.available_input_budget or total_toks

    kept_idx: set[int] = set()
    used = 0
    for idx, c in enumerate(classified):
        if c.item.segment_type in {ContextSegmentType.SYSTEM_INSTRUCTIONS, ContextSegmentType.CURRENT_USER_MESSAGE}:
            kept_idx.add(idx)
            used += c.estimated_tokens
    for idx in range(len(classified) - 1, -1, -1):
        if idx in kept_idx:
            continue
        tok = classified[idx].estimated_tokens
        if used + tok <= avail:
            kept_idx.add(idx)
            used += tok

    selected = [classified[i].item for i in range(len(classified)) if i in kept_idx]
    dropped = [classified[i].item.item_id for i in range(len(classified)) if i not in kept_idx]
    return _build_decision(
        algorithm="baseline_b_recency",
        raw_status="OPTIMIZED" if dropped else "WITHIN_BUDGET",
        all_items=view_items,
        selected_items=selected,
        dropped_item_ids=dropped,
        required_tokens=sum(c.estimated_tokens for c in classified if c.tier is IntegrityTier.MUST_KEEP),
        selected_tokens=used,
        original_tokens=total_toks,
        available_input_budget=avail,
        capacity_shortfall_tokens=0,
        inj_ids=inj_ids,
        superseded_ids=sup_ids,
        rejected_supersedes=rej_sup,
        ref_raw_ids=ref_raw,
        ref_eff_ids=ref_eff,
        must_item_ids=must_ids,
        breakdown=breakdown,
        dt_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        reasons=["Baseline B truncates oldest messages beyond input budget."],
    )


def baseline_relevance_only(
    items: Sequence[ContextItem],
    *,
    query_text: str = "",
    reserved_output_tokens: int = 2048,
    model_context_window: int | None = None,
    required_source_ids: Sequence[str] = (),
) -> ContextOptimizationDecision:
    t0 = time.perf_counter()
    view_items = [deepcopy(it) for it in items]
    breakdown = analyze_context_resources(
        view_items, reserved_output_tokens=reserved_output_tokens, model_context_window=model_context_window
    )
    classified, inj_ids, sup_ids, rej_sup = _classify_internal(view_items, required_source_ids=required_source_ids)
    ref_raw, ref_eff = compute_independent_required_reference_ids(view_items, required_source_ids=required_source_ids)
    must_ids = [c.item.item_id for c in classified if c.tier is IntegrityTier.MUST_KEEP]
    total_toks = sum(c.estimated_tokens for c in classified)
    avail = breakdown.available_input_budget or total_toks

    q_terms = _extract_terms(
        query_text
        or " ".join(c.item.content for c in classified if c.item.segment_type is ContextSegmentType.CURRENT_USER_MESSAGE)
    )
    kept_idx: set[int] = set()
    used = 0
    for idx, c in enumerate(classified):
        if c.item.segment_type in {ContextSegmentType.SYSTEM_INSTRUCTIONS, ContextSegmentType.CURRENT_USER_MESSAGE}:
            kept_idx.add(idx)
            used += c.estimated_tokens

    ranked = sorted(
        [(idx, _jaccard(q_terms, _extract_terms(c.item.normalized_text_for_estimation()))) for idx, c in enumerate(classified) if idx not in kept_idx],
        key=lambda x: (-x[1], -x[0]),
    )
    for idx, _ in ranked:
        tok = classified[idx].estimated_tokens
        if used + tok <= avail:
            kept_idx.add(idx)
            used += tok

    selected = [classified[i].item for i in range(len(classified)) if i in kept_idx]
    dropped = [classified[i].item.item_id for i in range(len(classified)) if i not in kept_idx]
    return _build_decision(
        algorithm="baseline_c_relevance",
        raw_status="OPTIMIZED" if dropped else "WITHIN_BUDGET",
        all_items=view_items,
        selected_items=selected,
        dropped_item_ids=dropped,
        required_tokens=sum(c.estimated_tokens for c in classified if c.tier is IntegrityTier.MUST_KEEP),
        selected_tokens=used,
        original_tokens=total_toks,
        available_input_budget=avail,
        capacity_shortfall_tokens=0,
        inj_ids=inj_ids,
        superseded_ids=sup_ids,
        rejected_supersedes=rej_sup,
        ref_raw_ids=ref_raw,
        ref_eff_ids=ref_eff,
        must_item_ids=must_ids,
        breakdown=breakdown,
        dt_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        reasons=["Baseline C selects highest query-overlap items greedily."],
    )


__all__ = [
    "ClassifiedContextItem",
    "ContextGroup",
    "ContextItem",
    "ContextOptimizationConfig",
    "ContextOptimizationDecision",
    "ContextResourceBreakdown",
    "ContextSegmentType",
    "IntegrityTier",
    "TokenSourceType",
    "analyze_context_resources",
    "analyze_multilingual_token_limitations",
    "baseline_raw_context",
    "baseline_recency_truncation",
    "baseline_relevance_only",
    "check_tool_protocol_integrity",
    "classify_context_items",
    "compute_independent_required_reference_ids",
    "detect_token_source",
    "optimize_context_view",
    "resolve_context_window_from_profile",
    "validate_tool_protocol",
]
