"""Phase 02.6 tests: unified 18-category failure classification & secret redaction (Task 02.6.2)."""

from __future__ import annotations

import asyncio

import httpx

from deeptutor.services.llm.exceptions import (
    LLMAuthenticationError,
    LLMConfigError,
    LLMModelNotFoundError,
    LLMOperationPaused,
    LLMParseError,
    LLMProviderTransportError,
    LLMRateLimitError,
    LLMTimeoutError,
    ProviderQuotaExceededError,
    TaskDeadlineExceeded,
)
from deeptutor.services.llm.parameter_adapter import UnsupportedModelCapabilityError
from deeptutor.services.llm.reliability.error_classifier import (
    FailureCategory,
    classify_failure,
    redact_sensitive_text,
)
from deeptutor.services.llm.request_budget import ModelBudgetExceeded


def test_all_18_failure_categories_and_semantics() -> None:
    req = httpx.Request("POST", "http://127.0.0.1:8080/v1/chat/completions")

    cases = [
        # 1. INVALID_REQUEST
        (
            RuntimeError("bad payload"),
            {"http_status": 400, "network_sent": True},
            FailureCategory.INVALID_REQUEST,
            False,
            False,
            False,
        ),
        # 2. AUTHENTICATION_FAILED
        (
            LLMAuthenticationError("invalid api key"),
            {"http_status": 401, "network_sent": True},
            FailureCategory.AUTHENTICATION_FAILED,
            False,
            True,
            True,
        ),
        # 3. PERMISSION_DENIED
        (
            RuntimeError("forbidden"),
            {"http_status": 403, "network_sent": True},
            FailureCategory.PERMISSION_DENIED,
            False,
            True,
            True,
        ),
        # 4. MODEL_NOT_FOUND
        (
            LLMModelNotFoundError("no such model"),
            {"http_status": 404, "network_sent": True},
            FailureCategory.MODEL_NOT_FOUND,
            False,
            True,
            True,
        ),
        # 5. RATE_LIMITED (transient 429 with Retry-After)
        (
            LLMRateLimitError("slow down"),
            {
                "http_status": 429,
                "response_headers": {"Retry-After": "1.5"},
                "response_body": {"error": {"code": "rate_limit_exceeded"}},
                "network_sent": True,
            },
            FailureCategory.RATE_LIMITED,
            True,
            True,
            True,
        ),
        # 6. QUOTA_EXHAUSTED (non-retryable 429 quota)
        (
            ProviderQuotaExceededError("insufficient_quota"),
            {
                "http_status": 429,
                "response_body": {"error": {"code": "insufficient_quota", "type": "insufficient_quota"}},
                "network_sent": True,
            },
            FailureCategory.QUOTA_EXHAUSTED,
            False,
            True,
            True,
        ),
        # 7. CONNECTION_FAILED
        (
            httpx.ConnectError("refused", request=req),
            {"network_sent": True},
            FailureCategory.CONNECTION_FAILED,
            True,
            True,
            True,
        ),
        # 8. CONNECT_TIMEOUT
        (
            httpx.ConnectTimeout("connect timed out", request=req),
            {"network_sent": False},
            FailureCategory.CONNECT_TIMEOUT,
            True,
            True,
            True,
        ),
        # 9. READ_TIMEOUT
        (
            httpx.ReadTimeout("read timed out", request=req),
            {"network_sent": True},
            FailureCategory.READ_TIMEOUT,
            True,
            True,
            True,
        ),
        # 10. PROVIDER_UNAVAILABLE
        (
            LLMProviderTransportError("service unavailable"),
            {"http_status": 503, "network_sent": True},
            FailureCategory.PROVIDER_UNAVAILABLE,
            True,
            True,
            True,
        ),
        # 11. PROVIDER_SERVER_ERROR
        (
            LLMProviderTransportError("internal error"),
            {"http_status": 502, "network_sent": True},
            FailureCategory.PROVIDER_SERVER_ERROR,
            True,
            True,
            True,
        ),
        # 12. MALFORMED_RESPONSE
        (
            LLMParseError("invalid json"),
            {"network_sent": True},
            FailureCategory.MALFORMED_RESPONSE,
            False,
            True,
            True,
        ),
        # 13. STREAM_INTERRUPTED
        (
            LLMProviderTransportError("stream drop", partial_response=True),
            {"visible_output_emitted": True, "network_sent": True},
            FailureCategory.STREAM_INTERRUPTED,
            False,
            False,
            True,
        ),
        # 14. CAPABILITY_REJECTED
        (
            UnsupportedModelCapabilityError(
                "image_input unsupported",
                provider_id="openai",
                model_id="text-only",
                missing_capabilities=("image_input",),
                reasons=("capability_declared_false",),
            ),
            {"network_sent": False},
            FailureCategory.CAPABILITY_REJECTED,
            False,
            True,
            False,
        ),
        # 15. BUDGET_EXHAUSTED
        (
            ModelBudgetExceeded(
                "budget exceeded",
                reason="task_limit_exceeded",
                limit=2,
                used=2,
                service_type="llm",
            ),
            {"network_sent": False},
            FailureCategory.BUDGET_EXHAUSTED,
            False,
            False,
            False,
        ),
        # 16. USER_CANCELLED
        (
            asyncio.CancelledError(),
            {"network_sent": False},
            FailureCategory.USER_CANCELLED,
            False,
            False,
            False,
        ),
        # 17. DEADLINE_EXCEEDED
        (
            TaskDeadlineExceeded("deadline expired"),
            {"network_sent": False},
            FailureCategory.DEADLINE_EXCEEDED,
            False,
            False,
            False,
        ),
        # 18. UNKNOWN_ERROR
        (
            ValueError("unexpected opaque bug"),
            {},
            FailureCategory.UNKNOWN_ERROR,
            False,
            False,
            False,
        ),
    ]

    seen: set[FailureCategory] = set()
    for exc, kwargs, expected_cat, exp_retry, exp_fb, exp_counts_failure in cases:
        cf = classify_failure(exc, **kwargs)
        seen.add(cf.category)
        assert cf.category is expected_cat, f"Expected {expected_cat}, got {cf.category} for {exc!r}"
        assert cf.retryable is exp_retry, f"Retryable mismatch on {expected_cat}"
        assert cf.fallback_allowed is exp_fb, f"Fallback mismatch on {expected_cat}"
        assert cf.counts_as_provider_failure is exp_counts_failure
        if kwargs.get("network_sent") is True:
            # Sent requests NEVER guarantee zero billing even on timeout/5xx/429
            assert cf.may_have_been_billed is True
        if expected_cat in {FailureCategory.BUDGET_EXHAUSTED, FailureCategory.CAPABILITY_REJECTED}:
            assert cf.network_sent is False
            assert cf.may_have_been_billed is False

    assert len(seen) == 18


def test_429_rate_limit_vs_quota_and_no_naive_substring_guessing() -> None:
    # Loose mention of '429' or 'timeout' in generic RuntimeError without HTTP/type evidence
    # MUST fall back conservatively to UNKNOWN_ERROR rather than guessing.
    loose_429 = classify_failure(RuntimeError("user prompt mentioned error 429 timeout in text"))
    assert loose_429.category is FailureCategory.UNKNOWN_ERROR
    assert loose_429.retryable is False

    # 429 with structured quota error code -> QUOTA_EXHAUSTED (not retried blindly)
    quota_429 = classify_failure(
        RuntimeError("429 too many requests"),
        http_status=429,
        response_body={"error": {"code": "Arrearage", "message": "account overdue"}},
        network_sent=True,
    )
    assert quota_429.category is FailureCategory.QUOTA_EXHAUSTED
    assert quota_429.retryable is False
    assert quota_429.fallback_allowed is True

    # 429 with Retry-After -> RATE_LIMITED
    rate_429 = classify_failure(
        RuntimeError("too fast"),
        http_status=429,
        response_headers={"Retry-After": "3"},
        response_body={"error": {"code": "rate_limit_exceeded"}},
        network_sent=True,
    )
    assert rate_429.category is FailureCategory.RATE_LIMITED
    assert rate_429.retryable is True
    assert rate_429.retry_after_seconds == 3.0

    # Paused maps to interrupted partial state cleanly (non-retryable)
    paused = classify_failure(LLMOperationPaused("paused by user"), network_sent=False)
    assert paused.category is FailureCategory.STREAM_INTERRUPTED
    assert paused.retryable is False

    # Timeout without connect evidence conservatively preserves unknown network_sent or billed=True
    generic_to = classify_failure(LLMTimeoutError("upstream request timed out"), network_sent=True)
    assert generic_to.category is FailureCategory.READ_TIMEOUT
    assert generic_to.may_have_been_billed is True


def test_secret_redaction_strips_credentials_headers_and_tokens() -> None:
    fake_sk = "sk-" + "synthetic1234567890abcd"
    fake_bearer = "tok-secret-" + "demo-987654"
    auth_hdr = "Authorization" + ": " + "Bearer " + fake_bearer
    raw = (
        f"{auth_hdr} failed at "
        "https://example.invalid/v1?api_key=demo_query_secret_value "
        f"with key {fake_sk} and Cookie: session=abc"
    )
    safe = redact_sensitive_text(raw)
    assert fake_bearer not in safe
    assert "demo_query_secret_value" not in safe
    assert fake_sk not in safe
    assert "session=abc" not in safe

    cf = classify_failure(RuntimeError(raw), http_status=401, network_sent=True)
    assert fake_bearer not in cf.safe_error_message
    assert fake_sk not in cf.safe_error_message
