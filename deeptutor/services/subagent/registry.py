"""Backend registry — the single place that knows which subagents exist.

Add a new subagent by writing a :class:`SubagentBackend` and listing it here;
the capability, API and UI all discover it through these helpers. Local-CLI
backends (Claude Code, Codex, Grok CLI, Antigravity CLI, Kimi CLI, opencode,
MiMo Code, Hermes Agent, OpenClaw, DeepSeek Harness, a configured ACP host),
configured remote backends, and the in-process partner backend live in the
same registry. ``local_cli`` and ``detectable`` control which backends
participate in connection discovery.
"""

from __future__ import annotations

import asyncio

from deeptutor.services.subagent.acp import AcpBackend
from deeptutor.services.subagent.antigravity import AntigravityBackend
from deeptutor.services.subagent.base import SubagentBackend
from deeptutor.services.subagent.claude_code import ClaudeCodeBackend
from deeptutor.services.subagent.codex import CodexBackend
from deeptutor.services.subagent.deepseek_harness import DeepSeekHarnessBackend
from deeptutor.services.subagent.grok import GrokBackend
from deeptutor.services.subagent.hermes import HermesBackend
from deeptutor.services.subagent.hermes_remote import HermesRemoteBackend
from deeptutor.services.subagent.kimi import KimiBackend
from deeptutor.services.subagent.openclaw import OpenClawBackend
from deeptutor.services.subagent.opencode_family import MimoBackend, OpencodeBackend
from deeptutor.services.subagent.types import DetectResult


def _govern_consult(backend: SubagentBackend) -> SubagentBackend:
    """Count one opaque external runtime invocation before it starts."""
    original = backend.consult

    async def consult(*args, **kwargs):
        from deeptutor.multi_user.campus import campus
        from deeptutor.services.llm.request_budget import governed_external_call

        if campus():
            raise PermissionError("External subagents are disabled in campus mode")

        config = kwargs.get("config")
        model_id = str(getattr(config, "model", "") or backend.kind)

        async def call():
            return await original(*args, **kwargs)

        return await governed_external_call(
            call,
            provider_id=f"subagent:{backend.kind}",
            model_id=model_id,
            service_type="llm",
            source="subagent-runtime",
        )

    backend.consult = consult
    return backend

_BACKENDS: dict[str, SubagentBackend] = {
    backend.kind: backend
    for backend in (
        _govern_consult(ClaudeCodeBackend()),
        _govern_consult(CodexBackend()),
        _govern_consult(GrokBackend()),
        _govern_consult(AntigravityBackend()),
        _govern_consult(KimiBackend()),
        _govern_consult(OpencodeBackend()),
        _govern_consult(MimoBackend()),
        _govern_consult(HermesBackend()),
        _govern_consult(HermesRemoteBackend()),
        _govern_consult(OpenClawBackend()),
        _govern_consult(DeepSeekHarnessBackend()),
        _govern_consult(AcpBackend()),
    )
}


def list_backend_kinds() -> list[str]:
    """Return every connectable local, remote, and Partner backend kind."""
    return list(_BACKENDS.keys())


def get_backend(kind: str) -> SubagentBackend | None:
    return _BACKENDS.get(str(kind or "").strip())


def _detectable_backends() -> list[SubagentBackend]:
    return [
        backend
        for backend in _BACKENDS.values()
        if getattr(backend, "local_cli", True) or getattr(backend, "detectable", False)
    ]


async def detect_all() -> list[DetectResult]:
    """Probe local CLIs and configured remote backends."""
    from deeptutor.multi_user.campus import campus

    if campus():
        return []
    backends = _detectable_backends()
    results = await asyncio.gather(
        *(backend.detect() for backend in backends),
        return_exceptions=True,
    )
    detections: list[DetectResult] = []
    for backend, result in zip(backends, results, strict=True):
        if isinstance(result, DetectResult):
            detections.append(result)
        else:
            detections.append(
                DetectResult(
                    kind=backend.kind,
                    display_name=backend.display_name,
                    available=False,
                    detail=str(result),
                )
            )
    return detections


__all__ = ["list_backend_kinds", "get_backend", "detect_all"]
