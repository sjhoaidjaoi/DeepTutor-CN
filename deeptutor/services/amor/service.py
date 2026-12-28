"""Offline recommendations and optional, non-blocking shadow evaluation."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import inspect
from uuid import uuid4

from deeptutor.services.atce import (
    TaskEvaluationInput,
    evaluate_task,
    to_task_capability_requirements,
)
from deeptutor.services.llm.candidate_filter import filter_model_candidates
from deeptutor.services.llm.catalog_profiles import resolve_catalog_profiles_for_filter
from deeptutor.services.resource_governance.background import (
    BackgroundTaskClass,
    BoundedBackgroundGovernor,
    TaskExecutionState,
)

from .attribution import resolve_actual_model_attribution
from .router import enforce_production_auto_routing_gate, rank_candidates, read_budget
from .schema import (
    BudgetAvailabilityStatus,
    DecisionMode,
    DecisionStatus,
    RoutingDecision,
    RoutingRequest,
    ShadowEvaluationResult,
    SufficiencyReport,
    SufficiencyStatus,
)


def load_catalog_candidate_profiles(
    include_unconfigured=False, *, service_type="llm", use_draft=False
):
    return resolve_catalog_profiles_for_filter(
        service_type=service_type,
        use_draft=use_draft,
        include_discovered_unconfigured=include_unconfigured,
    )


def recommend_from_catalog(
    task_input,
    *,
    trusted_task_id=None,
    requested_auto_routing=False,
    decision_mode=DecisionMode.READ_ONLY_RECOMMEND,
    **options,
):
    enforce_production_auto_routing_gate(
        decision_mode=decision_mode,
        requested_auto_routing=requested_auto_routing,
    )
    request = RoutingRequest(decision_mode=decision_mode, **options)
    task = TaskEvaluationInput(task_text=task_input) if isinstance(task_input, str) else task_input
    assessment = evaluate_task(task, algorithm=request.algorithm)
    req = to_task_capability_requirements(assessment.candidate_filter_requirements)
    mode, scope, budget = read_budget(req.service_type, request.task_id, trusted_task_id)
    eligible_count = unknown_count = 0
    keys = []
    reasons = []
    if budget.availability_status == BudgetAvailabilityStatus.EXHAUSTED:
        status = DecisionStatus.BUDGET_UNAVAILABLE
        reasons.append("budget_exhausted")
    elif not budget.is_available:
        status = DecisionStatus.BUDGET_STATUS_UNKNOWN
        reasons.append("budget_unknown")
    elif assessment.clarification_requirements:
        status = DecisionStatus.NEEDS_CLARIFICATION
        reasons.append("missing_task_context")
    else:
        profiles = load_catalog_candidate_profiles(
            service_type=req.service_type, use_draft=request.use_draft
        )
        result = filter_model_candidates(profiles, req)
        eligible_count, unknown_count = len(result.eligible), len(result.unknown)
        keys, reasons = rank_candidates(result.eligible, request, assessment, task.constraints)
        if keys:
            status = DecisionStatus.RECOMMEND
        elif unknown_count or any("unavailable" in r for r in reasons):
            status = DecisionStatus.INSUFFICIENT_EVIDENCE
        else:
            status = DecisionStatus.NO_ELIGIBLE_MODEL
    return RoutingDecision(
        task_id=request.task_id or scope or "",
        decision_mode=request.decision_mode,
        decision_status=status,
        atce_algorithm_version=assessment.algorithm_version,
        budget_scope_mode=mode,
        budget_scope_id=scope,
        trusted_task_id=scope,
        budget_constraints=budget,
        recommended_model_key=keys[0] if keys else None,
        fallback_model_keys=keys[1:],
        decision_reasons=reasons,
        quality_floor_used=request.min_quality_floor,
        sufficiency_report=SufficiencyReport(
            status=SufficiencyStatus.READY if keys else SufficiencyStatus.INSUFFICIENT,
            eligible_count=eligible_count,
            unknown_count=unknown_count,
        ),
        uncertainty=assessment.uncertainty,
        clarification_requirements=assessment.clarification_requirements,
        task_assessment_summary=assessment.model_dump(
            include={"scenario", "complexity_level", "reasons"}
        ),
    )


@dataclass(frozen=True)
class _ShadowInput:
    user_message: str
    active_capability: str | None
    trusted_task_id: str | None


def run_shadow_evaluation(context, *, actual_model_key=None, enabled=False):
    if not enabled:
        return None
    text = context.user_message
    decision = recommend_from_catalog(
        TaskEvaluationInput(task_text=text, active_capability=context.active_capability),
        decision_mode=DecisionMode.SHADOW_MODE,
        trusted_task_id=getattr(context, "trusted_task_id", None),
    )
    summary = decision.task_assessment_summary
    return ShadowEvaluationResult(
        decision_id=decision.decision_id,
        task_hash=sha256(text.encode()).hexdigest(),
        decision_status=decision.decision_status.value,
        recommended_model_key=decision.recommended_model_key,
        actual_model_key=actual_model_key or "UNKNOWN",
        sufficiency_status=decision.sufficiency_report.status.value,
        complexity_level=summary["complexity_level"],
        scenario=summary["scenario"],
        uncertainty=decision.uncertainty,
    )


@dataclass
class _Entry:
    session_id: str
    turn_id: str
    actual: str
    summary: dict | None = None


class ShadowExecutionManager:
    """Workers evaluate snapshots. Only the event loop publishes or reconciles summaries."""

    def __init__(self, max_concurrent=2, max_pending=16, default_timeout_seconds=2.0):
        self.governor = BoundedBackgroundGovernor(
            max_concurrent=max_concurrent, max_pending=max_pending
        )
        self.timeout = default_timeout_seconds
        self.tasks = set()
        self.entries = OrderedDict()
        self._runner = None

    def schedule(
        self,
        context,
        *,
        actual_model_key=None,
        timeout_seconds=None,
        correlation_id=None,
        account_id=None,
        trusted_task_id=None,
    ):
        loop = asyncio.get_running_loop()
        account = account_id or "anonymous"
        key = (account, correlation_id or uuid4().hex)
        if key in self.entries:
            return None
        entry = _Entry(
            context.session_id, context.metadata.get("turn_id") or "", actual_model_key or "UNKNOWN"
        )
        snapshot = _ShadowInput(context.user_message, context.active_capability, trusted_task_id)
        runner = self._runner or run_shadow_evaluation

        def work():
            result = runner(snapshot, actual_model_key=actual_model_key, enabled=True)
            return asyncio.run(result) if inspect.iscoroutine(result) else result

        handle = self.governor.submit(
            work, account_id=account, task_class=BackgroundTaskClass.DISCARDABLE_RESEARCH
        )
        if handle.state in (
            TaskExecutionState.REJECTED_CLOSED,
            TaskExecutionState.REJECTED_SATURATED,
        ):
            return None
        self.entries[key] = entry
        while len(self.entries) > 256:
            self.entries.popitem(last=False)

        async def watch():
            await self.governor.wait_async(
                handle, timeout=self.timeout if timeout_seconds is None else timeout_seconds
            )
            if handle.state is TaskExecutionState.COMPLETED and handle.result is not None:
                result = handle.result
                fields = (
                    result.model_dump()
                    if isinstance(result, ShadowEvaluationResult)
                    else {
                        k: v for k, v in result.items() if k in ShadowEvaluationResult.model_fields
                    }
                )
                entry.summary = {
                    **fields,
                    "actual_model_key": entry.actual,
                    "correlation_id": key[1],
                }

        def finish(task):
            self.tasks.discard(task)
            if task.cancelled():
                self.governor.cancel(handle.job_id)
            if entry.summary is None and self.entries.get(key) is entry:
                del self.entries[key]

        task = loop.create_task(watch())
        self.tasks.add(task)
        task.add_done_callback(finish)
        return task

    def reconcile_actual_model(
        self,
        correlation_id,
        *,
        account_id,
        turn_usage,
        session_id=None,
        turn_id=None,
        trusted_task_id=None,
    ):
        entry = self.entries.get((account_id or "anonymous", correlation_id))
        if not entry or turn_usage.correlation_id != correlation_id:
            return
        if turn_usage.owner_id and turn_usage.owner_id != account_id:
            return
        if entry.session_id != turn_usage.session_id or (
            session_id and session_id != entry.session_id
        ):
            return
        if any(t and t != turn_usage.turn_id for t in (entry.turn_id, turn_id)):
            return
        if trusted_task_id and trusted_task_id != turn_usage.task_id:
            return
        attr = resolve_actual_model_attribution(
            turn_usage=turn_usage, require_strict_send_evidence=True
        )
        entry.actual = attr.actual_sent_model_key
        if entry.summary is not None:
            entry.summary["actual_model_key"] = entry.actual

    def recent_summaries(self, *, account_id=None):
        return [
            dict(e.summary)
            for (owner, _), e in self.entries.items()
            if e.summary is not None and (account_id is None or account_id == owner)
        ]

    def active_handle_count(self):
        return len(self.tasks)

    def active_running_workers(self):
        return self.governor.snapshot_metrics()["active_running_workers"]

    def shadow_runtime_metrics(self):
        return {**self.governor.snapshot_metrics(), "active_handles": self.active_handle_count()}

    async def drain(self, timeout=2.0):
        if self.tasks:
            await asyncio.wait(tuple(self.tasks), timeout=timeout)

    async def shutdown(self, timeout=1.5, cancel_immediately=False):
        if cancel_immediately:
            for task in self.tasks:
                task.cancel()
        report = await asyncio.to_thread(self.governor.shutdown, timeout=timeout)
        await self.drain(timeout)
        return report


_manager = ShadowExecutionManager()


def reinitialize_shadow_manager():
    global _manager
    _manager.governor.shutdown(timeout=0)
    _manager = ShadowExecutionManager()


def reset_shadow_manager_for_tests():
    reinitialize_shadow_manager()


def schedule_shadow_evaluation(context, **kwargs):
    return _manager.schedule(context, **kwargs)


def reconcile_shadow_actual_model(correlation_id, **kwargs):
    _manager.reconcile_actual_model(correlation_id, **kwargs)


def get_shadow_runtime_metrics():
    return _manager.shadow_runtime_metrics()


def get_recent_shadow_summaries(**kwargs):
    return _manager.recent_summaries(**kwargs)


def clear_shadow_summaries():
    _manager.entries.clear()


def active_shadow_task_count():
    return _manager.active_handle_count()


async def drain_shadow_tasks(timeout=2.0):
    await _manager.drain(timeout)


async def shutdown_shadow_tasks(**kwargs):
    return await _manager.shutdown(**kwargs)
