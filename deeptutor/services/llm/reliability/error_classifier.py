"""Unified failure classification contract for LLM & embedding calls (Task 02.6.2).

Classifies provider, transport, budget, capability, stream, and cancellation
failures without relying naively on loose substrings like ``"429"`` or
``"timeout"`` alone, distinguishes transient HTTP 429 rate limiting from
quota exhaustion using structured error fields and headers, conservatively falls
back to ``UNKNOWN_ERROR`` when evidence is insufficient, and redacts any
credentials, request headers, or sensitive upstream payloads from safe messages.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import json
import re
from typing import Any, Mapping

import httpx

from deeptutor.services.llm.error_mapping import parse_retry_after_seconds, retry_after_seconds
from deeptutor.services.llm.exceptions import (
    LLMAPIError,
    LLMAuthenticationError,
    LLMCircuitBreakerError,
    LLMConfigError,
    LLMModelNotFoundError,
    LLMOperationPaused,
    LLMParseError,
    LLMProviderTransportError,
    LLMRateLimitError,
    LLMTimeoutError,
    ProviderContextWindowError,
    ProviderQuotaExceededError,
    RateLimitQueueFullError,
    TaskDeadlineExceeded,
)
from deeptutor.services.llm.parameter_adapter import UnsupportedModelCapabilityError
from deeptutor.services.llm.request_budget import (
    ModelBudgetCapabilityError,
    ModelBudgetError,
    budget_error_from,
)


class FailureCategory(str, Enum):
    """Canonical 18-category failure taxonomy for DeepTutor-CN Phase 02.6."""

    INVALID_REQUEST = "INVALID_REQUEST"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    RATE_LIMITED = "RATE_LIMITED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    CONNECTION_FAILED = "CONNECTION_FAILED"
    CONNECT_TIMEOUT = "CONNECT_TIMEOUT"
    READ_TIMEOUT = "READ_TIMEOUT"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_SERVER_ERROR = "PROVIDER_SERVER_ERROR"
    MALFORMED_RESPONSE = "MALFORMED_RESPONSE"
    STREAM_INTERRUPTED = "STREAM_INTERRUPTED"
    CAPABILITY_REJECTED = "CAPABILITY_REJECTED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    USER_CANCELLED = "USER_CANCELLED"
    DEADLINE_EXCEEDED = "DEADLINE_EXCEEDED"
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


@dataclass(frozen=True, slots=True)
class ClassifiedFailure:
    """Structured failure classification with billing, retry, and safety semantics."""

    category: FailureCategory
    retryable: bool
    fallback_allowed: bool
    network_sent: bool | None
    sent_evidence: str
    visible_output_emitted: bool
    may_have_been_billed: bool | None
    has_tool_side_effects: bool
    http_status: int | None
    retry_after_seconds: float | None
    recommended_user_action: str
    safe_error_message: str
    classification_basis: str
    counts_as_provider_failure: bool


_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{4,}")
_SK_TOKEN_RE = re.compile(r"\b(?:sk|rk|pk|ak|ghp|glpat|AIza)[A-Za-z0-9_\-]{6,}\b")
_HEADER_SECRET_RE = re.compile(
    r"(?i)\b(authorization|x-api-key|api-key|cookie|set-cookie|proxy-authorization)\s*[:=]\s*['\"]?[^\s,;'\"]+"
)
_QUERY_SECRET_RE = re.compile(r"(?i)([?&](?:api_key|key|token|secret|access_token)=)[^&\s]+")

_QUOTA_STRUCTURED_CODES = frozenset(
    {
        "insufficient_quota",
        "quota_exceeded",
        "billing_hard_limit_reached",
        "credit_balance_too_low",
        "arrearage",
        "account_arrears",
        "balance_not_enough",
        "free_tier_exhausted",
        "exceeded_quota",
    }
)
_QUOTA_PHRASES = (
    "insufficient_quota",
    "exceeded your current quota",
    "billing hard limit",
    "credit balance is too low",
    "account is in arrears",
    "arrearage",
    "quota exhausted",
    "monthly quota",
    "plan quota",
)
_RATE_LIMIT_STRUCTURED_CODES = frozenset(
    {
        "rate_limit_exceeded",
        "too_many_requests",
        "rpm_limit",
        "tpm_limit",
        "concurrency_limit",
        "requests_per_minute",
        "tokens_per_minute",
    }
)


def redact_sensitive_text(text: str, *, max_chars: int = 240) -> str:
    """Strip credentials, auth headers, and query tokens before user/log output."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    cleaned = _BEARER_RE.sub(r"\1 [REDACTED]", cleaned)
    cleaned = _HEADER_SECRET_RE.sub(r"\1=[REDACTED]", cleaned)
    cleaned = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _SK_TOKEN_RE.sub("[REDACTED_KEY]", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 3].rstrip() + "..."
    return cleaned


def _iter_exception_chain(exc: BaseException) -> list[BaseException]:
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    chain: list[BaseException] = []
    while pending:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        chain.append(current)
        nested = getattr(current, "exceptions", ())
        if isinstance(nested, tuple):
            pending.extend(item for item in nested if isinstance(item, BaseException))
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)
    return chain


def _extract_http_status(
    exc: BaseException, explicit_status: int | None
) -> int | None:
    if isinstance(explicit_status, int) and not isinstance(explicit_status, bool):
        if 100 <= explicit_status <= 599:
            return explicit_status
    for item in _iter_exception_chain(exc):
        for attr in ("status_code", "status"):
            val = getattr(item, attr, None)
            if isinstance(val, int) and not isinstance(val, bool) and 100 <= val <= 599:
                return val
        resp = getattr(item, "response", None)
        val = getattr(resp, "status_code", None)
        if isinstance(val, int) and not isinstance(val, bool) and 100 <= val <= 599:
            return val
    return None


def _extract_headers(
    exc: BaseException, explicit_headers: Mapping[str, Any] | None
) -> Mapping[str, Any] | None:
    if explicit_headers is not None:
        return explicit_headers
    for item in _iter_exception_chain(exc):
        resp = getattr(item, "response", None)
        headers = getattr(resp, "headers", None)
        if headers is not None:
            return headers
        direct_headers = getattr(item, "headers", None)
        if direct_headers is not None:
            return direct_headers
    return None


def _extract_structured_body(
    exc: BaseException, explicit_body: Any
) -> tuple[dict[str, Any] | None, str]:
    raw_candidates: list[Any] = []
    if explicit_body is not None:
        raw_candidates.append(explicit_body)
    for item in _iter_exception_chain(exc):
        for attr in ("body", "doc"):
            val = getattr(item, attr, None)
            if val is not None:
                raw_candidates.append(val)
        resp = getattr(item, "response", None)
        if resp is not None:
            resp_text = getattr(resp, "text", None)
            if isinstance(resp_text, str) and resp_text.strip():
                raw_candidates.append(resp_text)
        msg = getattr(item, "message", None)
        if isinstance(msg, str) and msg.strip():
            raw_candidates.append(msg)

    parsed_dict: dict[str, Any] | None = None
    text_parts: list[str] = []
    for cand in raw_candidates:
        if isinstance(cand, dict):
            if parsed_dict is None:
                parsed_dict = cand
            text_parts.append(json.dumps(cand, ensure_ascii=False))
        elif isinstance(cand, (bytes, bytearray)):
            decoded = cand.decode("utf-8", errors="replace")
            text_parts.append(decoded)
            if parsed_dict is None and decoded.lstrip().startswith("{"):
                try:
                    loaded = json.loads(decoded)
                    if isinstance(loaded, dict):
                        parsed_dict = loaded
                except Exception:
                    pass
        elif isinstance(cand, str):
            text_parts.append(cand)
            stripped = cand.strip()
            if parsed_dict is None and "{" in stripped:
                start = stripped.find("{")
                end = stripped.rfind("}")
                if end > start:
                    try:
                        loaded = json.loads(stripped[start : end + 1])
                        if isinstance(loaded, dict):
                            parsed_dict = loaded
                    except Exception:
                        pass
    if not text_parts:
        text_parts.append(str(exc))
    return parsed_dict, "\n".join(text_parts)


def _extract_error_fields(body_dict: dict[str, Any] | None) -> tuple[str, str, str]:
    if not isinstance(body_dict, dict):
        return "", "", ""
    err = body_dict.get("error")
    err_dict = err if isinstance(err, dict) else body_dict
    code = str(err_dict.get("code") or body_dict.get("code") or "").strip().lower()
    etype = str(err_dict.get("type") or body_dict.get("type") or "").strip().lower()
    emsg = str(
        err_dict.get("message")
        or err_dict.get("msg")
        or body_dict.get("message")
        or body_dict.get("detail")
        or ""
    ).strip().lower()
    return code, etype, emsg


def _classify_429(
    exc: BaseException,
    *,
    body_dict: dict[str, Any] | None,
    body_text: str,
    retry_after_s: float | None,
) -> tuple[FailureCategory, str]:
    if any(isinstance(item, ProviderQuotaExceededError) for item in _iter_exception_chain(exc)):
        return FailureCategory.QUOTA_EXHAUSTED, "exception_type_provider_quota_exceeded"
    code, etype, emsg = _extract_error_fields(body_dict)
    combined_structured = f"{code} {etype} {emsg}".strip()
    if code in _QUOTA_STRUCTURED_CODES or etype in _QUOTA_STRUCTURED_CODES:
        return FailureCategory.QUOTA_EXHAUSTED, f"structured_429_code:{code or etype}"
    if any(phrase in combined_structured for phrase in _QUOTA_PHRASES):
        return FailureCategory.QUOTA_EXHAUSTED, "structured_429_quota_message"
    if not body_dict and any(phrase in body_text.lower() for phrase in _QUOTA_PHRASES):
        return FailureCategory.QUOTA_EXHAUSTED, "http_429_quota_body"
    if code in _RATE_LIMIT_STRUCTURED_CODES or etype in _RATE_LIMIT_STRUCTURED_CODES:
        return FailureCategory.RATE_LIMITED, f"structured_429_rate_limit:{code or etype}"
    if retry_after_s is not None:
        return FailureCategory.RATE_LIMITED, "http_429_with_retry_after"
    return FailureCategory.RATE_LIMITED, "http_429_transient_default"


def _billing_estimate(
    network_sent: bool | None,
    *,
    unsent_category: bool = False,
) -> tuple[bool | None, bool | None, str]:
    if unsent_category or network_sent is False:
        return False, False, "not_sent"
    if network_sent is True:
        return True, True, "exact_network_sent"
    return None, None, "unknown"


def classify_failure(
    exc: BaseException,
    *,
    http_status: int | None = None,
    response_headers: Mapping[str, Any] | None = None,
    response_body: Any = None,
    network_sent: bool | None = None,
    sent_evidence: str = "unknown",
    visible_output_emitted: bool = False,
    has_tool_side_effects: bool = False,
    now: datetime | None = None,
) -> ClassifiedFailure:
    """Classify an exception/HTTP failure into the unified 18-category contract."""
    chain = _iter_exception_chain(exc)
    resolved_status = _extract_http_status(exc, http_status)
    headers = _extract_headers(exc, response_headers)
    retry_after_s: float | None = None
    if headers is not None:
        get_hdr = getattr(headers, "get", None)
        raw_ra = None
        if callable(get_hdr):
            raw_ra = get_hdr("Retry-After")
            if raw_ra is None:
                raw_ra = get_hdr("retry-after")
        elif isinstance(headers, Mapping):
            raw_ra = headers.get("Retry-After") or headers.get("retry-after")
        retry_after_s = parse_retry_after_seconds(raw_ra, now=now)
    if retry_after_s is None and isinstance(exc, Exception):
        retry_after_s = retry_after_seconds(exc, now=now)

    body_dict, body_text = _extract_structured_body(exc, response_body)
    eff_evidence = sent_evidence
    if eff_evidence == "unknown":
        if network_sent is True:
            eff_evidence = "exact_network_sent"
        elif network_sent is False:
            eff_evidence = "not_sent"

    def _build(
        category: FailureCategory,
        *,
        retryable: bool,
        fallback_allowed: bool,
        action: str,
        safe_msg: str,
        basis: str,
        counts_as_provider_failure: bool = True,
        force_unsent: bool = False,
        force_billed: bool | None = None,
    ) -> ClassifiedFailure:
        ns, billed, default_ev = _billing_estimate(
            network_sent, unsent_category=force_unsent
        )
        if force_billed is not None:
            billed = force_billed
        if force_unsent:
            ev = "not_sent"
            ns = False
        else:
            ev = eff_evidence if eff_evidence != "unknown" else default_ev
        if visible_output_emitted and category != FailureCategory.USER_CANCELLED:
            # Never allow replay/fallback after partial visible output escaped
            retryable = False
            fallback_allowed = False
        return ClassifiedFailure(
            category=category,
            retryable=retryable,
            fallback_allowed=fallback_allowed,
            network_sent=ns,
            sent_evidence=ev,
            visible_output_emitted=visible_output_emitted,
            may_have_been_billed=billed,
            has_tool_side_effects=has_tool_side_effects,
            http_status=resolved_status,
            retry_after_seconds=retry_after_s,
            recommended_user_action=action,
            safe_error_message=redact_sensitive_text(safe_msg),
            classification_basis=basis,
            counts_as_provider_failure=counts_as_provider_failure,
        )

    # 1. Explicit user/caller cancellation (never masked by TaskDeadlineExceeded if
    # CancelledError itself is the outermost signal).
    if isinstance(exc, asyncio.CancelledError):
        return _build(
            FailureCategory.USER_CANCELLED,
            retryable=False,
            fallback_allowed=False,
            action="操作已取消；如需继续请重新发起请求。",
            safe_msg="请求已被用户取消。",
            basis="exception_type:CancelledError",
            counts_as_provider_failure=False,
            force_unsent=(network_sent is False),
            force_billed=(True if network_sent is True else (False if network_sent is False else None)),
        )

    # 2. Deadline exceeded (checked before chained Python 3.11+ asyncio.wait_for
    # internal CancelledError __context__).
    if any(isinstance(item, TaskDeadlineExceeded) for item in chain):
        return _build(
            FailureCategory.DEADLINE_EXCEEDED,
            retryable=False,
            fallback_allowed=False,
            action="请求已超过任务截止时间，请缩小输入或稍后重试。",
            safe_msg="请求已超过任务截止时间，已停止后续重试。",
            basis="exception_type:TaskDeadlineExceeded",
            counts_as_provider_failure=False,
            force_unsent=(network_sent is False),
            force_billed=(True if network_sent is True else (False if network_sent is False else None)),
        )

    # 2b. Chained caller cancellation that is NOT an internal asyncio.wait_for
    # timeout __context__.
    for _item in chain:
        if isinstance(_item, (TimeoutError, httpx.TimeoutException, LLMTimeoutError)) or (
            type(_item).__module__.startswith(("openai", "httpcore"))
            and "Timeout" in type(_item).__name__
        ):
            break
        if isinstance(_item, asyncio.CancelledError):
            return _build(
                FailureCategory.USER_CANCELLED,
                retryable=False,
                fallback_allowed=False,
                action="操作已取消；如需继续请重新发起请求。",
                safe_msg="请求已被用户取消。",
                basis="exception_type:CancelledError",
                counts_as_provider_failure=False,
                force_unsent=(network_sent is False),
                force_billed=(True if network_sent is True else (False if network_sent is False else None)),
            )

    # 3. Budget / Capability preflight rejections
    budget_err = budget_error_from(exc)
    if budget_err is not None:
        if isinstance(budget_err, ModelBudgetCapabilityError):
            return _build(
                FailureCategory.CAPABILITY_REJECTED,
                retryable=False,
                fallback_allowed=True,
                action="当前模式要求可观测网络预算，请切换至支持 exact_network 的供应商。",
                safe_msg=f"预算精度策略拒绝不透明调用: {redact_sensitive_text(str(budget_err))}",
                basis=f"exception_type:{type(budget_err).__name__}",
                counts_as_provider_failure=False,
                force_unsent=True,
            )
        return _build(
            FailureCategory.BUDGET_EXHAUSTED,
            retryable=False,
            fallback_allowed=False,
            action="已达到请求预算上限，请检查模型调用预算配置。",
            safe_msg=f"模型请求预算已耗尽，未发起网络请求。",
            basis=f"exception_type:{type(budget_err).__name__}",
            counts_as_provider_failure=False,
            force_unsent=True,
        )

    if any(isinstance(item, UnsupportedModelCapabilityError) for item in chain):
        return _build(
            FailureCategory.CAPABILITY_REJECTED,
            retryable=False,
            fallback_allowed=True,
            action="当前模型不支持所需能力（如视觉、工具或结构化输出），请更换满足能力的模型。",
            safe_msg="所选模型不满足任务必需能力要求，已阻止发送。",
            basis="exception_type:UnsupportedModelCapabilityError",
            counts_as_provider_failure=False,
            force_unsent=True,
        )

    # 4. Local rate-limit queue saturation
    if any(isinstance(item, RateLimitQueueFullError) for item in chain):
        return _build(
            FailureCategory.RATE_LIMITED,
            retryable=True,
            fallback_allowed=True,
            action="本地并发排队已满，请稍后重试或降低并发任务数。",
            safe_msg="本地限流等待队列已满，请求被保护性拒绝。",
            basis="exception_type:RateLimitQueueFullError",
            counts_as_provider_failure=False,
            force_unsent=True,
        )

    # 5. Stream interruption / partial output already emitted
    partial_flag = visible_output_emitted or any(
        isinstance(item, LLMOperationPaused) or bool(getattr(item, "partial_response", False))
        for item in chain
    )
    if partial_flag:
        return _build(
            FailureCategory.STREAM_INTERRUPTED,
            retryable=False,
            fallback_allowed=False,
            action="流式输出在生成过程中中断，已保留部分内容；请确认后手动重试。",
            safe_msg="流式响应中途中断，已保留已接收的部分输出（未自动重放拼接）。",
            basis="partial_response_or_paused",
            force_billed=True,
        )

    # 6. Circuit breaker open
    if any(isinstance(item, LLMCircuitBreakerError) for item in chain):
        return _build(
            FailureCategory.PROVIDER_UNAVAILABLE,
            retryable=False,
            fallback_allowed=True,
            action="当前模型服务处于熔断冷却期，请等待恢复或切换备用模型。",
            safe_msg="模型服务当前处于熔断冷却状态，已跳过请求。",
            basis="exception_type:LLMCircuitBreakerError",
            counts_as_provider_failure=False,
            force_unsent=True,
        )

    # 7. Config error
    if any(isinstance(item, LLMConfigError) for item in chain):
        return _build(
            FailureCategory.INVALID_REQUEST,
            retryable=False,
            fallback_allowed=False,
            action="请检查模型配置、端点 URL 与参数设置。",
            safe_msg=f"模型配置错误: {redact_sensitive_text(str(exc))}",
            basis="exception_type:LLMConfigError",
            counts_as_provider_failure=False,
            force_unsent=True,
        )

    # 8. Malformed JSON / response parse error
    if any(isinstance(item, (LLMParseError, json.JSONDecodeError)) for item in chain):
        return _build(
            FailureCategory.MALFORMED_RESPONSE,
            retryable=False,
            fallback_allowed=True,
            action="模型返回了无法解析的响应格式，请重试或切换备用模型。",
            safe_msg="上游响应格式异常（JSON 解析失败或字段损坏）。",
            basis="exception_type:MalformedResponse",
            force_billed=(True if network_sent is True else None),
        )

    # 9. Transport & Timeout exceptions (checked via real exception types, not substring)
    if any(isinstance(item, httpx.ConnectTimeout) for item in chain) or any(
        type(item).__name__ == "ConnectTimeout" for item in chain
    ):
        return _build(
            FailureCategory.CONNECT_TIMEOUT,
            retryable=True,
            fallback_allowed=True,
            action="连接模型服务超时，请检查网络或切换备用服务。",
            safe_msg="连接模型服务端超时。",
            basis="exception_type:ConnectTimeout",
            force_billed=None,
        )

    if any(
        isinstance(
            item,
            (
                httpx.ReadTimeout,
                httpx.WriteTimeout,
                httpx.PoolTimeout,
                LLMTimeoutError,
                TimeoutError,
            ),
        )
        or (
            type(item).__module__.startswith(("openai", "httpcore"))
            and type(item).__name__ in {"APITimeoutError", "ReadTimeout", "WriteTimeout", "PoolTimeout"}
        )
        for item in chain
    ):
        # Note: Read timeout after request was sent may have been billed!
        return _build(
            FailureCategory.READ_TIMEOUT,
            retryable=True,
            fallback_allowed=True,
            action="等待模型响应超时（上游可能已处理并计费），可重试或切换备用模型。",
            safe_msg="等待模型服务响应超时。",
            basis="exception_type:ReadTimeout",
            force_billed=(True if network_sent is True else None),
        )

    if resolved_status is None and any(
        isinstance(item, (httpx.ConnectError, httpx.RemoteProtocolError, httpx.TransportError, ConnectionError, LLMProviderTransportError))
        or (
            type(item).__module__.startswith(("openai", "httpcore"))
            and type(item).__name__ in {"APIConnectionError", "ConnectError", "RemoteProtocolError", "ReadError", "WriteError"}
        )
        for item in chain
    ):
        return _build(
            FailureCategory.CONNECTION_FAILED,
            retryable=True,
            fallback_allowed=True,
            action="与模型服务网络连接失败，请检查端点地址与网络连通性。",
            safe_msg="与模型服务建立或维持网络连接失败。",
            basis="exception_type:TransportOrConnectionError",
            force_billed=(True if network_sent is True else None),
        )

    # 10. Trusted HTTP Status Codes + Exception Types
    if resolved_status in {400, 422} or any(
        isinstance(item, ProviderContextWindowError) for item in chain
    ):
        return _build(
            FailureCategory.INVALID_REQUEST,
            retryable=False,
            fallback_allowed=False,
            action="请求参数或上下文长度不合法，请精简输入或检查请求参数。",
            safe_msg=f"请求被模型服务拒绝（HTTP {resolved_status or 400}）。",
            basis=f"http_status:{resolved_status or 'context_window'}",
            counts_as_provider_failure=False,
        )

    if resolved_status == 401 or any(
        isinstance(item, LLMAuthenticationError)
        or type(item).__name__ in {"AuthenticationError", "AuthenticationStatusError"}
        for item in chain
    ):
        return _build(
            FailureCategory.AUTHENTICATION_FAILED,
            retryable=False,
            fallback_allowed=True,
            action="API Key 无效或已过期，请在设置中更新凭证。",
            safe_msg="模型服务鉴权失败（HTTP 401），请检查 API Key 配置。",
            basis=f"http_status:{resolved_status or 401}",
        )

    if resolved_status == 403 or any(
        type(item).__name__ == "PermissionDeniedError" for item in chain
    ):
        return _build(
            FailureCategory.PERMISSION_DENIED,
            retryable=False,
            fallback_allowed=True,
            action="当前账号无权访问该模型或接口，请检查权限与账户状态。",
            safe_msg="模型服务拒绝访问（HTTP 403），无操作权限。",
            basis=f"http_status:{resolved_status or 403}",
        )

    if resolved_status == 404 or any(
        isinstance(item, LLMModelNotFoundError)
        or type(item).__name__ == "NotFoundError"
        for item in chain
    ):
        return _build(
            FailureCategory.MODEL_NOT_FOUND,
            retryable=False,
            fallback_allowed=True,
            action="指定模型不存在或当前端点未部署，请核对模型名称或路由配置。",
            safe_msg="目标模型或端点不存在（HTTP 404）。",
            basis=f"http_status:{resolved_status or 404}",
        )

    if resolved_status == 429 or any(
        isinstance(item, LLMRateLimitError)
        or type(item).__name__ == "RateLimitError"
        for item in chain
    ):
        cat, basis = _classify_429(
            exc,
            body_dict=body_dict,
            body_text=body_text,
            retry_after_s=retry_after_s,
        )
        if cat is FailureCategory.QUOTA_EXHAUSTED:
            return _build(
                FailureCategory.QUOTA_EXHAUSTED,
                retryable=False,
                fallback_allowed=True,
                action="当前账户额度已耗尽或欠费，请充值、更换账号或使用合法备用模型。",
                safe_msg="模型服务账户额度已耗尽（HTTP 429）。",
                basis=basis,
            )
        return _build(
            FailureCategory.RATE_LIMITED,
            retryable=True,
            fallback_allowed=True,
            action="触发模型服务并发或速率限制，系统将按退避策略重试或切换备用模型。",
            safe_msg="模型服务触发临时限流（HTTP 429）。",
            basis=basis,
        )

    if resolved_status in {503, 529}:
        return _build(
            FailureCategory.PROVIDER_UNAVAILABLE,
            retryable=True,
            fallback_allowed=True,
            action="模型服务暂时不可用或过载，请稍后重试或切换备用模型。",
            safe_msg=f"模型服务暂时不可用（HTTP {resolved_status}）。",
            basis=f"http_status:{resolved_status}",
        )

    if resolved_status is not None and 500 <= resolved_status <= 599:
        return _build(
            FailureCategory.PROVIDER_SERVER_ERROR,
            retryable=True,
            fallback_allowed=True,
            action="模型服务内部错误，请稍后重试或切换备用模型。",
            safe_msg=f"模型服务返回服务端错误（HTTP {resolved_status}）。",
            basis=f"http_status:{resolved_status}",
        )

    if resolved_status is not None and 400 <= resolved_status < 500:
        return _build(
            FailureCategory.INVALID_REQUEST,
            retryable=False,
            fallback_allowed=False,
            action="请求不符合上游接口要求，请检查模型配置或请求内容。",
            safe_msg=f"请求返回客户端错误（HTTP {resolved_status}）。",
            basis=f"http_status:{resolved_status}",
            counts_as_provider_failure=False,
        )

    # 11. Conservative UNKNOWN_ERROR — never guess from loose keywords in raw error strings
    return _build(
        FailureCategory.UNKNOWN_ERROR,
        retryable=False,
        fallback_allowed=False,
        action="发生未明原因的调用错误，请查看脱敏诊断日志后重试。",
        safe_msg=f"模型调用失败（原因未知: {type(exc).__name__}）。",
        basis=f"conservative_unknown:{type(exc).__name__}",
        counts_as_provider_failure=False,
    )


__all__ = [
    "ClassifiedFailure",
    "FailureCategory",
    "classify_failure",
    "redact_sensitive_text",
]
