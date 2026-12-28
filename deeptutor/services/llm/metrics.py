"""Task-local turn accounting at the LLM transport boundaries.

No prompts, credentials or responses are retained. Parallel child tasks share
one collector; different turns/users get different ContextVar bindings.
"""

from __future__ import annotations

from contextvars import ContextVar
import logging
import time
from typing import Any
import uuid

from .usage_estimation import estimate_prompt_tokens
from .usage_frame import usage_breakdown


class TurnUsage:
    def __init__(
        self,
        *,
        session_id: str = "",
        turn_id: str = "",
        source: str = "",
        owner_id: str = "",
        user_id: str = "",
        task_id: str = "",
        correlation_id: str = "",
        task_kind: str = "",
        background: bool = False,
    ) -> None:
        self.session_id = session_id
        self.turn_id = turn_id or uuid.uuid4().hex
        self.source = source
        self.owner_id = owner_id
        self.user_id = user_id
        self.task_id = task_id or self.turn_id
        self.correlation_id = correlation_id
        self.task_kind = task_kind
        self.background = background
        self.calls: list[dict[str, Any]] = []

    def summary(self) -> dict[str, Any] | None:
        if not self.calls:
            return None
        calls = self.calls
        totals = {
            key: sum(c.get(key, 0) or 0 for c in calls)
            for key in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
                "reasoning_tokens",
                "duration_seconds",
            )
        }
        cache_calls = [c for c in calls if c.get("cache_read_input_tokens") is not None]
        cache_input = sum((c.get("prompt_tokens") or 0) for c in cache_calls)
        timed = [c for c in calls if c.get("ttft_seconds") is not None]
        generated = [c for c in calls if c.get("generation_seconds") and not c.get("estimated", False)]
        generation_seconds = sum((c.get("generation_seconds") or 0) for c in generated)
        return {
            **totals,
            "total_calls": len(calls),
            "sent_calls": sum(1 for c in calls if c.get("actually_sent") or c.get("sent_evidence") in {"exact_network_sent", "invocation_sent"}),
            "unknown_send_calls": sum(1 for c in calls if (c.get("sent_evidence") or "unknown") == "unknown" and not c.get("actually_sent")),
            "not_sent_calls": sum(1 for c in calls if c.get("sent_evidence") == "not_sent"),
            "retry_calls": sum(1 for c in calls if c.get("is_retry")),
            "fallback_calls": sum(1 for c in calls if c.get("is_fallback") or c.get("fallback")),
            "failed_calls": sum(1 for c in calls if c.get("status") in {"failed", "interrupted"}),
            "unknown_usage_calls": sum(1 for c in calls if c.get("token_usage_source") == "unknown"),
            "models_used": list(
                dict.fromkeys(
                    str(c.get("canonical_model_key") or c.get("model") or "")
                    for c in calls
                    if c.get("canonical_model_key") or c.get("model")
                )
            ),
            "estimated_cost_summary": _safe_turn_cost_summary(calls),
            "cache_reported_calls": len(cache_calls),
            "cache_input_tokens": cache_input,
            "cache_hit_rate": (
                totals["cache_read_input_tokens"] / cache_input if cache_input else None
            ),
            "ttft_seconds": (sum((c.get("ttft_seconds") or 0) for c in timed) / len(timed) if timed else None),
            "ttft_calls": len(timed),
            "generation_seconds": generation_seconds,
            "timed_completion_tokens": sum((c.get("completion_tokens") or 0) for c in generated),
            "tokens_per_second": (
                sum((c.get("completion_tokens") or 0) for c in generated) / generation_seconds
                if generation_seconds
                else None
            ),
            "estimated_calls": sum(int(bool(c.get("estimated", False))) for c in calls),
            "call_details": list(calls),
        }


def _safe_turn_cost_summary(calls: list[dict[str, Any]]) -> dict[str, Any] | None:
    try:
        from .cost_estimator import estimate_turn_costs

        summary = estimate_turn_costs(calls)
        return summary
    except Exception:
        return None


current_usage: ContextVar[TurnUsage | None] = ContextVar("llm_turn_usage", default=None)
# Prevent native adapter and factory instrumentation from counting the same call twice.
measurement_active: ContextVar[bool] = ContextVar("llm_measurement_active", default=False)


class CallMeasurement:
    def __init__(
        self,
        *,
        model: str = "",
        provider: str = "",
        profile_id: str = "",
        catalog_entry_id: str = "",
        canonical_model_key: str = "",
        configured_model_key: str = "",
        service_type: str = "llm",
        messages: Any = None,
        budget_span: Any = None,
        test_simulated: bool = False,
    ):
        self.enabled = not measurement_active.get()
        self.collector = current_usage.get() if self.enabled else None
        self.call_id = uuid.uuid4().hex
        self.started_at = time.time()
        self.ledger = None
        if self.enabled:
            from .usage_ledger import ledger_path

            try:
                self.ledger = ledger_path()
            except Exception:
                logging.getLogger(__name__).exception("Unable to resolve usage ledger")
        self.model, self.provider = model, provider
        self.profile_id = str(profile_id or "")
        self.catalog_entry_id = str(catalog_entry_id or "")
        self.canonical_model_key = str(canonical_model_key or "")
        self.configured_model_key = str(configured_model_key or "")
        self.service_type = str(service_type or "llm")
        self.budget_span = budget_span
        self.test_simulated = bool(test_simulated)
        self._initial_sent_count = (
            len(getattr(budget_span, "sent_request_ids", ()) or ())
            if budget_span is not None
            else 0
        )
        self._initial_attempt_count = (
            len(getattr(budget_span, "attempt_ids", ()) or ())
            if budget_span is not None
            else 0
        )
        self._initial_last_request_id = (
            str(getattr(budget_span, "last_request_id", "") or "")
            if budget_span is not None
            else ""
        )
        self.budget_request_ids: list[str] = []
        self.budget_sent_request_ids: list[str] = []
        self.started = time.perf_counter()
        self.first: float | None = None
        self.last: float | None = None
        self.output_chars = 0
        # Estimate only when the API does not report usage; never persist message text.
        self.estimated_prompt_tokens = estimate_prompt_tokens(messages) if self.enabled else 0
        self.usage: Any = None
        self.finished = False

    def delta(self, value: Any) -> None:
        if not value:
            return
        now = time.perf_counter()
        if self.first is None:
            self.first = now
        self.last = now
        self.output_chars += len(str(value))

    def chunk(self, chunk: Any) -> None:
        if usage := usage_breakdown(getattr(chunk, "usage", None)):
            self.usage = usage
        for choice in getattr(chunk, "choices", []) or []:
            delta = getattr(choice, "delta", None)
            if delta is not None:
                self.delta(getattr(delta, "content", None))
                self.delta(
                    getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                )
                for tool in getattr(delta, "tool_calls", []) or []:
                    self.delta(getattr(getattr(tool, "function", None), "arguments", None))

    def finish(
        self,
        response: Any = None,
        *,
        status: str = "completed",
        failure_category: str = "",
        retry_delay: float | None = None,
        response_status: str = "",
        partial_response: bool = False,
        cancellation_status: str = "none",
        budget_rejection_reason: str = "",
    ) -> None:
        if self.finished or not self.enabled:
            return
        self.finished = True
        if response is not None:
            self.usage = getattr(response, "usage", None) or self.usage
        counts = usage_breakdown(self.usage)
        estimated = not bool(counts)
        is_failed_or_cancelled = status in {"failed", "interrupted", "cancelled", "cancelled_before_send", "cancelled_after_send", "budget_rejected", "preflight_rejected", "not_sent", "blocked", "rejected"}
        if estimated:
            response_text = getattr(response, "content", "") or ""
            if not response_text:
                for choice in getattr(response, "choices", []) or []:
                    message = getattr(choice, "message", None)
                    response_text += str(getattr(message, "content", "") or "")
                    response_text += str(getattr(message, "reasoning_content", "") or "")
            output = self.output_chars or len(response_text)
            if is_failed_or_cancelled:
                # Failed/interrupted requests without provider usage must NOT pretend to have known or zero billing.
                counts = {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                }
            else:
                counts = {
                    "prompt_tokens": self.estimated_prompt_tokens,
                    "completion_tokens": int(output / 3.5),
                }
                counts["total_tokens"] = sum(counts.values())
        duration = time.perf_counter() - self.started
        # Use last model delta, excluding usage-only trailers and UI rendering.
        generation = self.last - self.first if self.first is not None and self.last else 0
        span_sent_ids = (
            list(getattr(self.budget_span, "sent_request_ids", ()) or ())
            if self.budget_span is not None
            else []
        )
        span_attempt_ids = (
            list(getattr(self.budget_span, "attempt_ids", ()) or ())
            if self.budget_span is not None
            else []
        )
        # Prefer task-local meter attribution; fall back to index slicing only
        # for callers that append IDs to the span directly (legacy tests).
        own_sent_ids = list(self.budget_sent_request_ids) or span_sent_ids[self._initial_sent_count :]
        own_attempt_ids = list(self.budget_request_ids) or span_attempt_ids[
            self._initial_attempt_count :
        ]
        if own_attempt_ids:
            request_id = str(own_attempt_ids[-1])
        elif own_sent_ids:
            request_id = str(own_sent_ids[-1])
        else:
            request_id = ""
        budget_context = (
            self.budget_span.context
            if self.budget_span is not None
            else None
        )
        budget_precision = (
            getattr(budget_context, "budget_precision", "unknown")
            if budget_context is not None
            else "unknown"
        )
        non_sent_statuses = {
            "budget_rejected",
            "preflight_rejected",
            "not_sent",
            "cancelled_before_send",
            "blocked",
        }
        if status in non_sent_statuses:
            sent_evidence = "not_sent"
        elif own_sent_ids:
            if budget_precision == "invocation_only":
                sent_evidence = "invocation_sent"
            elif budget_precision == "exact_network":
                sent_evidence = "exact_network_sent"
            else:
                # A local send attempt with unknown observability precision must
                # not be reported as an exact network send.
                sent_evidence = "unknown"
        elif (
            # A provider-side "rejected" answer can arrive after the request was
            # actually sent; it must not retroactively erase the send fact.
            status == "rejected"
            and self.budget_span is not None
            and str(getattr(self.budget_span, "last_sent_evidence", "unknown"))
            in {"exact_network_sent", "invocation_sent"}
        ):
            sent_evidence = str(self.budget_span.last_sent_evidence)
        elif (
            self.budget_span is not None
            and (own_attempt_ids or request_id)
            and getattr(self.budget_span, "last_sent_evidence", "unknown")
            in {"exact_network_sent", "invocation_sent", "not_sent"}
        ):
            sent_evidence = str(self.budget_span.last_sent_evidence)
        else:
            # Never inherit sent_evidence from other calls in self.collector.calls.
            sent_evidence = "unknown"

        token_usage_source = (
            ("test_simulated" if self.test_simulated else "provider")
            if not estimated
            else ("not_sent" if sent_evidence == "not_sent" else ("unknown" if is_failed_or_cancelled else "estimated"))
        )
        attempt_index = int(getattr(budget_context, "attempt_index", 0) or 0) if budget_context is not None else 0
        is_retry = bool(getattr(budget_context, "retry", False)) if budget_context is not None else False
        is_fallback = bool(getattr(budget_context, "fallback", False)) if budget_context is not None else False
        correlation_id = (
            str(getattr(budget_context, "correlation_id", "") or "")
            if budget_context is not None
            else ""
        ) or (str(getattr(self.collector, "correlation_id", "") or "") if self.collector is not None else "")
        task_kind = (
            str(getattr(budget_context, "task_kind", "") or "")
            if budget_context is not None
            else ""
        ) or (str(getattr(self.collector, "task_kind", "") or "") if self.collector is not None else "")
        eff_failure_cat = failure_category or (
            str(getattr(self.budget_span, "last_failure_category", "") or "")
            if self.budget_span is not None
            else ""
        )
        eff_rejection_reason = budget_rejection_reason or (
            str(getattr(self.budget_span, "last_budget_rejection_reason", "") or "")
            if self.budget_span is not None
            else ""
        )
        eff_response_status = response_status or (
            f"http_{self.budget_span.last_http_status}"
            if self.budget_span is not None and getattr(self.budget_span, "last_http_status", None) is not None
            else status
        )
        record = {
            "call_id": self.call_id,
            "attempt_id": request_id or self.call_id,
            "started_at": self.started_at,
            **counts,
            "model": self.model,
            "provider": self.provider,
            "profile_id": (
                self.profile_id
                or (getattr(budget_context, "profile_id", "") if budget_context is not None else "")
            ),
            "catalog_entry_id": (
                self.catalog_entry_id
                or (
                    getattr(budget_context, "catalog_entry_id", "")
                    if budget_context is not None
                    else ""
                )
            ),
            "canonical_model_key": (
                self.canonical_model_key
                or (
                    getattr(budget_context, "canonical_model_key", "")
                    if budget_context is not None
                    else ""
                )
            ),
            "configured_model_key": self.configured_model_key,
            "service_type": (
                budget_context.service_type
                if budget_context is not None
                else (self.service_type or "llm")
            ),
            "request_id": request_id,
            "attempt_ids": own_attempt_ids,
            "sent_request_ids": own_sent_ids,
            "logical_request_id": (
                budget_context.logical_request_id if budget_context is not None else ""
            ),
            "parent_request_id": (
                budget_context.parent_request_id if budget_context is not None else ""
            ),
            "correlation_id": correlation_id,
            "task_kind": task_kind,
            "attempt_index": attempt_index,
            "is_retry": is_retry,
            "is_fallback": is_fallback,
            "fallback": is_fallback,
            "failure_category": eff_failure_cat,
            "sent_evidence": sent_evidence,
            "actually_sent": sent_evidence in {"exact_network_sent", "invocation_sent"},
            "budget_precision": budget_precision,
            "token_usage_source": token_usage_source,
            "runtime_mode": (
                str(getattr(budget_context, "runtime_mode", "") or "")
                if budget_context is not None
                else ""
            ),
            "test_mode": (
                bool(getattr(budget_context, "test_mode", False))
                if budget_context is not None
                else False
            ),
            "test_run_id": (
                str(getattr(budget_context, "test_run_id", "") or "")
                if budget_context is not None
                else ""
            ),
            "background": (
                bool(getattr(budget_context, "background", False))
                if budget_context is not None
                else bool(getattr(self.collector, "background", False))
            ),
            "retry_delay": retry_delay,
            "response_status": eff_response_status,
            "total_elapsed": duration,
            "partial_response": bool(partial_response),
            "cancellation_status": cancellation_status,
            "budget_rejection_reason": eff_rejection_reason,
            "status": status,
            "estimated": estimated,
            "usage_source": token_usage_source if token_usage_source in {"provider", "estimated"} else "unknown",
            "duration_seconds": duration,
            "ttft_seconds": self.first - self.started if self.first is not None else None,
            "generation_seconds": generation if generation > 0 else None,
            "tokens_per_second": (
                counts["completion_tokens"] / generation
                if generation > 0 and not estimated
                else None
            ),
            "cache_hit_rate": (
                counts["cache_read_input_tokens"] / counts["prompt_tokens"]
                if "cache_read_input_tokens" in counts and counts["prompt_tokens"]
                else None
            ),
        }
        if self.collector is not None:
            self.collector.calls.append(record)
        if self.ledger is not None:
            from .usage_ledger import record_call
            from .request_budget import settle_usage

            try:
                record_call(
                    self.ledger,
                    {**record, "request_id": request_id or self.call_id},
                    started_at=self.started_at,
                    session_id=self.collector.session_id if self.collector else "",
                    turn_id=self.collector.turn_id if self.collector else "",
                    source=self.collector.source if self.collector else "",
                    owner_id=self.collector.owner_id if self.collector else "",
                    task_id=self.collector.task_id if self.collector else "",
                    request_status=status,
                )
                if request_id:
                    settle_usage(
                        request_id,
                        {
                            **record,
                            "usage_source": token_usage_source if token_usage_source in {"provider", "estimated"} else "unknown",
                        },
                        status=status,
                    )
            except Exception:
                logging.getLogger(__name__).exception("Unable to persist LLM usage")


async def measure_provider_call(
    call: Any,
    *,
    provider: str = "",
    profile_id: str = "",
    catalog_entry_id: str = "",
    canonical_model_key: str = "",
    service_type: str = "llm",
    **kwargs: Any,
) -> Any:
    """Measure each provider attempt, before callbacks are buffered by the factory."""
    from .request_budget import (
        ModelBudgetError,
        bind_measurement_meter,
        budget_error_from,
        model_call_scope,
        reset_measurement_meter,
    )

    with model_call_scope(
        provider_id=provider,
        model_id=kwargs.get("model") or "",
        profile_id=profile_id,
        catalog_entry_id=catalog_entry_id,
        canonical_model_key=canonical_model_key,
        service_type=service_type or "llm",
        source="llm-provider",
    ) as span:
        meter = CallMeasurement(
            model=kwargs.get("model") or "",
            provider=provider,
            profile_id=span.context.profile_id or profile_id,
            catalog_entry_id=span.context.catalog_entry_id or catalog_entry_id,
            canonical_model_key=span.context.canonical_model_key or canonical_model_key,
            service_type=span.context.service_type or service_type or "llm",
            messages=kwargs.get("messages"),
            budget_span=span,
        )
        for key in ("on_content_delta", "on_reasoning_delta", "on_tool_args_delta"):
            callback = kwargs.get(key)
            if callback is not None:

                def wrap(original: Any) -> Any:
                    async def measured(*args: Any, **kw: Any) -> Any:
                        meter.delta(args[-1] if args else None)
                        return await original(*args, **kw)

                    return measured

                kwargs[key] = wrap(callback)
        token = measurement_active.set(True)
        meter_token = bind_measurement_meter(meter) if meter.enabled else None
        try:
            response = await call(**kwargs)
            meter.finish(
                response,
                status="failed" if response.finish_reason == "error" else "completed",
            )
            return response
        except ModelBudgetError:
            raise
        except BaseException as exc:
            from .parameter_adapter import UnsupportedModelCapabilityError

            if isinstance(exc, UnsupportedModelCapabilityError):
                raise
            if budget_error := budget_error_from(exc):
                raise budget_error from exc
            from .reliability.error_classifier import classify_failure

            classified = classify_failure(exc, network_sent=bool(span.sent_request_ids))
            meter.finish(
                status="interrupted",
                failure_category=classified.category.value,
                partial_response=classified.visible_output_emitted,
                cancellation_status="cancelled" if classified.category.value == "USER_CANCELLED" else "none",
            )
            raise
        finally:
            if meter_token is not None:
                reset_measurement_meter(meter_token)
            measurement_active.reset(token)


class MeasuredStream:
    def __init__(self, stream: Any, meter: CallMeasurement):
        self.stream, self.meter = stream, meter
        self.iterator: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)

    def __aiter__(self) -> Any:
        return self

    async def __anext__(self) -> Any:
        token = measurement_active.set(True)
        try:
            if self.iterator is None:
                self.iterator = self.stream.__aiter__()
            chunk = await self.iterator.__anext__()
            self.meter.chunk(chunk)
            return chunk
        except StopAsyncIteration:
            self.meter.finish()
            raise
        except BaseException:
            self.meter.finish(status="interrupted")
            raise
        finally:
            measurement_active.reset(token)

    async def close(self) -> None:
        self.meter.finish(status="interrupted")
        close = getattr(self.stream, "close", None) or getattr(self.stream, "aclose", None)
        if close:
            await close()

    async def aclose(self) -> None:
        await self.close()

    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()


def instrument_client(
    client: Any,
    *,
    model: str = "",
    provider: str = "",
    profile_id: str = "",
    catalog_entry_id: str = "",
    canonical_model_key: str = "",
    service_type: str = "llm",
) -> Any:
    create = client.chat.completions.create

    async def measured_create(**kwargs: Any) -> Any:
        from .request_budget import (
            ModelBudgetError,
            bind_measurement_meter,
            budget_error_from,
            model_call_scope,
            reset_measurement_meter,
        )

        requested_model = kwargs.get("model") or model
        with model_call_scope(
            provider_id=provider,
            model_id=requested_model,
            profile_id=profile_id,
            catalog_entry_id=catalog_entry_id if requested_model == model else "",
            canonical_model_key=canonical_model_key if requested_model == model else "",
            service_type=service_type,
            source="agentic-client",
        ) as span:
            meter = CallMeasurement(
                model=kwargs.get("model") or model,
                provider=provider,
                messages=kwargs.get("messages"),
                budget_span=span,
            )
            token = measurement_active.set(True)
            meter_token = bind_measurement_meter(meter) if meter.enabled else None
            try:
                result = await create(**kwargs)
                if kwargs.get("stream"):
                    return MeasuredStream(result, meter)
                meter.finish(result)
                return result
            except ModelBudgetError:
                raise
            except BaseException as exc:
                if budget_error := budget_error_from(exc):
                    raise budget_error from exc
                from .reliability.error_classifier import classify_failure

                classified = classify_failure(exc, network_sent=bool(span.sent_request_ids))
                meter.finish(
                    status="cancelled" if classified.category.value == "USER_CANCELLED" else "failed",
                    failure_category=classified.category.value,
                    partial_response=classified.visible_output_emitted,
                    cancellation_status="cancelled" if classified.category.value == "USER_CANCELLED" else "none",
                )
                raise
            finally:
                if meter_token is not None:
                    reset_measurement_meter(meter_token)
                measurement_active.reset(token)

    client.chat.completions.create = measured_create
    return client
