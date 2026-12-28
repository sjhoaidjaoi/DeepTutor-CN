from deeptutor.services.llm import config
from deeptutor.services.llm.metrics import current_usage

from .schema import ActualModelAttribution


def _sent(call, strict):
    if call.get("actually_sent") is False or call.get("sent_evidence") in ("none", "not_sent"):
        return False
    if call.get("status") in (
        "budget_rejected",
        "budget_exceeded",
        "preflight_rejected",
        "blocked",
        "not_sent",
    ):
        return False
    if call.get("actually_sent") is True or call.get("sent_evidence") in (
        "exact_network_sent",
        "invocation_sent",
    ):
        return True
    # Older TurnUsage records predate the send flags. Live reconciliation is strict.
    return (
        not strict
        and "sent_evidence" not in call
        and "actually_sent" not in call
        and call.get("status", "completed") == "completed"
    )


def resolve_actual_model_attribution(
    *, turn_usage=None, recommended_model_key=None, require_strict_send_evidence=False
):
    try:
        configured = config.get_llm_config().canonical_model_key or "UNKNOWN"
    except Exception:
        configured = "UNKNOWN"
    usage = turn_usage if turn_usage is not None else current_usage.get()
    calls = [c for c in getattr(usage, "calls", ()) if _sent(c, require_strict_send_evidence)]
    keys = [c.get("canonical_model_key") or "UNKNOWN" for c in calls]
    last = calls[-1] if calls else {}
    source = "no_actual_send_yet" if configured != "UNKNOWN" else "unknown"
    return ActualModelAttribution(
        configured_model_key=configured,
        recommended_model_key=recommended_model_key,
        actual_sent_model_key=keys[-1] if keys else "UNKNOWN",
        sent_call_count=len(calls),
        sent_model_keys=keys,
        fallback_used=any(c.get("fallback") for c in calls),
        task_kind=last.get("task_kind") or "",
        attribution_source="turn_usage_actual_send" if calls else source,
    )
