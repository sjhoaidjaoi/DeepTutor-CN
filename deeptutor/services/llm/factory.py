"""Unified services-layer LLM factory."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Mapping
import contextlib
from types import SimpleNamespace
from typing import Any, TypedDict

from deeptutor.config.settings import settings
from deeptutor.services.keypool import primary_api_key
from deeptutor.services.provider_registry import (
    PROVIDERS,
    canonical_provider_name,
    effective_backend,
    find_by_model,
    find_by_name,
    find_gateway,
)

from .capabilities import supports_response_format, supports_vision
from .config import LLMConfig, get_llm_config
from .error_mapping import map_error
from .failover import (
    call_with_failover,
    chain_configured,
    chain_from_config,
    current_owner,
)
from .multimodal import prepare_multimodal_messages
from .provider_core.base import LLMProvider
from .provider_factory import (
    acquire_runtime_provider,
    build_isolated_provider,
    get_runtime_provider,
)
from .types import StreamOutcome
from .utils import is_local_llm_server

DEFAULT_MAX_RETRIES = settings.retry.max_retries
DEFAULT_RETRY_DELAY = settings.retry.base_delay
DEFAULT_EXPONENTIAL_BACKOFF = settings.retry.exponential_backoff
DEFAULT_STREAM_COALESCE_CHARS = 64
DEFAULT_STREAM_COALESCE_SECONDS = 0.04
STREAM_CONTROL_TOKENS = {"<think>", "</think>"}

CallKwargs = dict[str, Any]


class ApiProviderPreset(TypedDict, total=False):
    """Typed representation of API provider presets."""

    name: str
    base_url: str
    requires_key: bool
    models: list[str]
    binding: str


class LocalProviderPreset(TypedDict, total=False):
    """Typed representation of local provider presets."""

    name: str
    base_url: str
    requires_key: bool
    default_key: str
    binding: str


ProviderPreset = ApiProviderPreset | LocalProviderPreset
ProviderPresetMap = Mapping[str, ProviderPreset]
ProviderPresetBundle = Mapping[str, ProviderPresetMap]


def _build_retry_delays(
    max_retries: int,
    retry_delay: float,
    exponential_backoff: bool,
) -> tuple[float, ...]:
    if max_retries <= 0:
        return ()
    delays: list[float] = []
    base = max(float(retry_delay), 0.0)
    for attempt in range(max_retries):
        delay = base * (2**attempt) if exponential_backoff else base
        delays.append(min(delay, 120.0))
    return tuple(delays)


def _resolve_provider_spec(
    *,
    binding: str | None,
    model: str,
    api_key: str | list[str],
    base_url: str | None,
    fallback: str | None,
):
    explicit = find_by_name(binding)
    gateway = find_gateway(
        provider_name=explicit.name if explicit else None,
        api_key=primary_api_key(api_key),
        api_base=base_url or None,
    )
    if explicit and gateway and explicit.name == "openai":
        return gateway
    if explicit:
        return explicit
    if gateway:
        return gateway

    model_spec = find_by_model(model)
    if model_spec:
        return model_spec

    if is_local_llm_server(base_url):
        if base_url and "11434" in base_url:
            return find_by_name("ollama") or find_by_name("vllm")
        return find_by_name("vllm") or find_by_name("ollama")

    return find_by_name(fallback) or find_by_name("openai")


def _url_matches_current(explicit_url: str | None, current: LLMConfig) -> bool:
    if explicit_url is None:
        return True
    return explicit_url in {
        url for url in (current.base_url, current.effective_url) if url is not None
    }


def _binding_matches_current(binding: str | None, current: LLMConfig) -> bool:
    if not binding:
        return True
    canonical = canonical_provider_name(binding) or binding
    return canonical in {current.binding, current.provider_name}


def _matching_current_config(
    *,
    model: str,
    api_key: str | list[str],
    base_url: str | None,
    api_version: str | None,
    binding: str | None,
) -> LLMConfig | None:
    """Return the active config when explicit call fields came from it.

    Several agent call sites pass model/api_key/base_url/binding explicitly
    after reading ``get_llm_config()``. Treat those fields as a partial
    override, not as a request to drop profile-only settings such as
    extra_headers or reasoning_effort.
    """
    with contextlib.suppress(Exception):
        current = get_llm_config()
        if (
            model == current.model
            and api_key == current.api_key
            and _url_matches_current(base_url, current)
            and (api_version is None or api_version == current.api_version)
            and _binding_matches_current(binding, current)
        ):
            return current
    return None


def _resolve_call_config(
    *,
    model: str | None,
    api_key: str | list[str] | None,
    base_url: str | None,
    api_version: str | None,
    binding: str | None,
    extra_headers: dict[str, str] | None,
    reasoning_effort: str | None,
) -> tuple[LLMConfig, Any]:
    if model and api_key is not None and (base_url is not None or binding is not None):
        current = _matching_current_config(
            model=model,
            api_key=api_key,
            base_url=base_url,
            api_version=api_version,
            binding=binding,
        )
        merged_headers = dict(current.extra_headers or {}) if current is not None else {}
        if extra_headers:
            merged_headers.update(extra_headers)
        resolved_reasoning_effort = (
            reasoning_effort
            if reasoning_effort is not None
            else current.reasoning_effort
            if current is not None
            else None
        )
        provider_spec = _resolve_provider_spec(
            binding=binding,
            model=model,
            api_key=api_key,
            base_url=base_url,
            fallback=binding or "openai",
        )
        provider_name = (
            provider_spec.name
            if provider_spec is not None
            else canonical_provider_name(binding) or binding or "openai"
        )
        provider_mode = provider_spec.mode if provider_spec is not None else "standard"
        config = LLMConfig(
            model=model,
            api_key=api_key,
            base_url=base_url,
            effective_url=base_url,
            binding=provider_name,
            provider_name=provider_name,
            provider_mode=provider_mode,
            api_version=api_version,
            extra_headers=merged_headers,
            wire_api=current.wire_api if current is not None else "auto",
            api_format=current.api_format if current is not None else "auto",
            reasoning_effort=resolved_reasoning_effort,
        )
        return config, provider_spec

    current = get_llm_config()
    merged_headers = dict(getattr(current, "extra_headers", None) or {})
    if extra_headers:
        merged_headers.update(extra_headers)

    resolved_model = model or current.model
    model_overridden = bool(model and model != current.model)
    binding_overridden = bool(binding and binding != (current.provider_name or current.binding))
    resolved_api_key = current.api_key if api_key is None else api_key
    resolved_base_url = base_url if base_url is not None else current.base_url
    resolved_effective_url = base_url if base_url is not None else current.effective_url
    resolved_api_version = api_version if api_version is not None else current.api_version
    binding_hint = binding or current.provider_name or current.binding
    provider_spec = _resolve_provider_spec(
        binding=binding_hint,
        model=resolved_model,
        api_key=resolved_api_key,
        base_url=resolved_effective_url,
        fallback=current.provider_name or current.binding,
    )
    provider_name = provider_spec.name if provider_spec is not None else current.provider_name
    provider_mode = provider_spec.mode if provider_spec is not None else current.provider_mode
    resolved_binding = provider_name or binding_hint or current.binding or "openai"

    config = current.model_copy(
        update={
            "model": resolved_model,
            "api_key": resolved_api_key,
            "base_url": resolved_base_url,
            "effective_url": resolved_effective_url,
            "binding": resolved_binding,
            "provider_name": provider_name or resolved_binding,
            "provider_mode": provider_mode,
            "api_version": resolved_api_version,
            "extra_headers": merged_headers,
            "wire_api": current.wire_api,
            "api_format": current.api_format,
            "reasoning_effort": (
                reasoning_effort if reasoning_effort is not None else current.reasoning_effort
            ),
            "profile_id": "" if binding_overridden else current.profile_id,
            "catalog_entry_id": "" if (model_overridden or binding_overridden) else current.catalog_entry_id,
            "canonical_model_key": (
                "" if (model_overridden or binding_overridden) else current.canonical_model_key
            ),
            "capabilities": (
                None if (model_overridden or binding_overridden) else current.capabilities
            ),
        }
    )
    return config, provider_spec


def _capability_binding(config: LLMConfig, provider_spec: Any) -> str:
    backend = effective_backend(provider_spec, config.api_format)
    if backend == "anthropic":
        return "anthropic"
    if backend == "azure_openai":
        return "azure_openai"
    return (
        getattr(provider_spec, "name", None) or config.provider_name or config.binding or "openai"
    )


def _build_messages(
    prompt: str,
    system_prompt: str,
    messages: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if messages is not None:
        return messages
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]


def _coerce_stream_coalesce_chars(value: Any) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return DEFAULT_STREAM_COALESCE_CHARS


def _coerce_stream_coalesce_seconds(value: Any) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return DEFAULT_STREAM_COALESCE_SECONDS


def _apply_inline_image_data(
    messages: list[dict[str, Any]],
    *,
    binding: str,
    model: str,
    image_data: str | None,
    image_mime_type: str = "image/png",
    image_filename: str = "image.png",
) -> list[dict[str, Any]]:
    if not image_data:
        return messages

    attachment = SimpleNamespace(
        type="image",
        base64=image_data,
        filename=image_filename,
        mime_type=image_mime_type,
    )
    result = prepare_multimodal_messages(messages, [attachment], binding=binding, model=model)
    return result.messages


def _sanitize_call_kwargs(
    *,
    binding: str,
    model: str,
    kwargs: dict[str, Any],
) -> CallKwargs:
    extra_kwargs = dict(kwargs)
    for key in (
        "messages",
        "image_data",
        "image_mime_type",
        "image_filename",
        "api_key",
        "base_url",
        "api_version",
        "binding",
        "effective_url",
        "extra_headers",
        "provider_mode",
        "provider_name",
        "reasoning_effort",
        "wire_api",
        "user_pinned_model_key",
        "forbidden_model_keys",
    ):
        extra_kwargs.pop(key, None)

    required_caps = {
        str(item).strip()
        for item in (extra_kwargs.get("required_capabilities") or ())
        if str(item or "").strip()
    }
    strict_preflight = bool(extra_kwargs.get("strict_capability_preflight"))
    if (
        "structured_json_output" not in required_caps
        and not strict_preflight
        and not supports_response_format(binding, model)
    ):
        extra_kwargs.pop("response_format", None)
    return extra_kwargs


def _build_fallback_validator(
    kwargs: dict[str, Any],
    *,
    messages: list[dict[str, Any]] | None = None,
    streaming: bool = False,
    candidates: Sequence[Any] | None = None,
):
    from .reliability.fallback_guard import FallbackCandidateOrigin, validate_fallback_candidate

    req_caps = tuple(
        str(c).strip() for c in (kwargs.get("required_capabilities") or ()) if str(c or "").strip()
    )
    strict_preflight = bool(kwargs.get("strict_capability_preflight"))
    require_verified = bool(kwargs.get("require_verified_capabilities"))
    pinned = kwargs.get("user_pinned_model_key")
    forbidden = tuple(kwargs.get("forbidden_model_keys") or ())
    response_format = kwargs.get("response_format")

    if not (req_caps or strict_preflight or require_verified or pinned or forbidden or response_format is not None):
        return None

    cand_list = list(candidates or ())

    def _policy_ok(candidate: Any) -> bool:
        return validate_fallback_candidate(
            candidate,
            origin=FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
            expected_service_type="llm",
            required_capabilities=(),
            require_verified_capabilities=False,
            strict_capability_preflight=False,
            user_pinned_model_key=pinned,
            forbidden_model_keys=forbidden,
            check_budget=False,
        ).allowed

    def _full_ok(candidate: Any) -> bool:
        return validate_fallback_candidate(
            candidate,
            origin=FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
            expected_service_type="llm",
            required_capabilities=req_caps,
            require_verified_capabilities=require_verified,
            strict_capability_preflight=strict_preflight,
            messages=messages,
            response_format=response_format,
            streaming=streaming,
            user_pinned_model_key=pinned,
            forbidden_model_keys=forbidden,
            check_budget=False,
        ).allowed

    def _validate(candidate: Any) -> bool:
        if not _policy_ok(candidate):
            return False
        if _full_ok(candidate):
            return True
        # Skip an incapable fallback only if a later candidate is capable; if none
        # remain, allow entering preflight so it raises UnsupportedModelCapabilityError
        # before any HTTP request is sent.
        try:
            idx = cand_list.index(candidate)
        except ValueError:
            idx = -1
        if idx >= 0:
            for later in cand_list[idx + 1 :]:
                if _full_ok(later):
                    return False
        return True

    return _validate


async def _complete_with_resolved_config(
    config: LLMConfig,
    provider_spec: Any,
    *,
    prompt: str,
    system_prompt: str,
    messages: list[dict[str, Any]] | None,
    max_retries: int,
    retry_delay: float,
    exponential_backoff: bool,
    allow_image_fallback: bool | None,
    image_data: str | None,
    image_mime_type: str,
    image_filename: str,
    kwargs: dict[str, Any],
    provider: LLMProvider | None = None,
) -> str:
    """Execute one completion from an already resolved configuration."""
    base_messages = _build_messages(prompt, system_prompt, messages)
    retry_delays = _build_retry_delays(max_retries, retry_delay, exponential_backoff)
    if chain_configured():
        # Waiting out the full 8x5s->120s schedule on a dead primary is exactly
        # the ten-minute silence in #2693: with a fallback available, one
        # attempt per candidate and then move on.
        retry_delays = retry_delays[:1]

    async def _attempt(active_config: LLMConfig) -> Any:
        active_spec = (
            provider_spec
            if active_config is config
            else _resolve_provider_spec(
                binding=active_config.provider_name or active_config.binding,
                model=active_config.model,
                api_key=active_config.api_key,
                base_url=active_config.effective_url or active_config.base_url,
                fallback=active_config.provider_name or active_config.binding,
            )
        )
        active_binding = _capability_binding(active_config, active_spec)
        attempt_messages = _apply_inline_image_data(
            base_messages,
            binding=active_binding,
            model=active_config.model,
            image_data=image_data,
            image_mime_type=str(image_mime_type or "image/png"),
            image_filename=str(image_filename or "image.png"),
        )
        attempt_extra_kwargs = _sanitize_call_kwargs(
            binding=active_binding, model=active_config.model, kwargs=kwargs
        )
        attempt_image_fallback = (
            not supports_vision(active_binding, active_config.model)
            if allow_image_fallback is None
            else allow_image_fallback
        )
        # Explicit-config callers own their isolated provider's lifecycle.
        lease = (
            contextlib.nullcontext(provider)
            if provider is not None
            else acquire_runtime_provider(active_config)
        )
        with lease as active_provider:
            return await active_provider.chat_with_retry(
                messages=attempt_messages,
                model=active_config.model,
                reasoning_effort=active_config.reasoning_effort,
                retry_delays=retry_delays,
                allow_image_fallback=attempt_image_fallback,
                **attempt_extra_kwargs,
            )

    try:
        if provider is None and chain_configured():
            # A declared chain turns this one-shot call into an ordered attempt
            # list starting from the config the caller resolved (which may be a
            # task model, not the catalog's active LLM) (#2693 P2).
            from .request_budget import mark_span_retry, model_call_scope

            async def _attempt_candidate(candidate: Any) -> Any:
                fallback = candidate.config.model != config.model or (
                    candidate.config.provider_name != config.provider_name
                )
                with model_call_scope(
                    provider_id=candidate.config.provider_name,
                    model_id=candidate.config.model,
                    profile_id=getattr(candidate.config, "profile_id", ""),
                    catalog_entry_id=getattr(candidate.config, "catalog_entry_id", ""),
                    canonical_model_key=getattr(candidate.config, "canonical_model_key", ""),
                    service_type=getattr(candidate.config, "service_type", "llm") or "llm",
                    source="services-fallback-chain",
                    fallback=fallback,
                ):
                    mark_span_retry(fallback=fallback)
                    candidate_response = await _attempt(candidate.config)
                    if candidate_response.finish_reason == "error":
                        raise map_error(
                            RuntimeError(candidate_response.content or "LLM request failed"),
                            provider=candidate.config.provider_name,
                        )
                    return candidate_response

            cand_chain = chain_from_config(config)
            response = await call_with_failover(
                _attempt_candidate,
                owner_id=current_owner(),
                candidates=cand_chain,
                candidate_validator=_build_fallback_validator(
                    kwargs, messages=base_messages, streaming=False, candidates=cand_chain
                ),
            )
        else:
            response = await _attempt(config)
    except Exception as exc:
        from .parameter_adapter import UnsupportedModelCapabilityError
        from .request_budget import budget_error_from

        if budget_err := budget_error_from(exc):
            raise budget_err from exc
        if isinstance(exc, UnsupportedModelCapabilityError):
            raise
        last_err = getattr(exc, "last_error", None)
        if isinstance(last_err, UnsupportedModelCapabilityError):
            raise last_err from exc
        raise map_error(exc, provider=config.provider_name) from exc

    if response.finish_reason == "error":
        raise map_error(
            RuntimeError(response.content or "LLM request failed"), provider=config.provider_name
        )
    # Provider adapters keep hidden reasoning in ``reasoning_content``.  A
    # few gateways duplicate that field into ``content`` when no visible
    # answer is present; never let that duplicate become user-facing text.
    if response.content and response.reasoning_content:
        if response.content == response.reasoning_content:
            return ""
    return response.content or ""


async def complete(
    prompt: str,
    system_prompt: str = "You are a helpful assistant.",
    model: str | None = None,
    api_key: str | list[str] | None = None,
    base_url: str | None = None,
    api_version: str | None = None,
    binding: str | None = None,
    messages: list[dict[str, Any]] | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY,
    exponential_backoff: bool = DEFAULT_EXPONENTIAL_BACKOFF,
    allow_image_fallback: bool | None = None,
    **kwargs: Any,
) -> str:
    caller_extra_headers = kwargs.pop("extra_headers", None)
    reasoning_effort = kwargs.pop("reasoning_effort", None)
    image_data = kwargs.pop("image_data", None)
    image_mime_type = kwargs.pop("image_mime_type", "image/png")
    image_filename = kwargs.pop("image_filename", "image.png")

    config, provider_spec = _resolve_call_config(
        model=model,
        api_key=api_key,
        base_url=base_url,
        api_version=api_version,
        binding=binding,
        extra_headers=caller_extra_headers,
        reasoning_effort=reasoning_effort,
    )
    return await _complete_with_resolved_config(
        config,
        provider_spec,
        prompt=prompt,
        system_prompt=system_prompt,
        messages=messages,
        max_retries=max_retries,
        retry_delay=retry_delay,
        exponential_backoff=exponential_backoff,
        allow_image_fallback=allow_image_fallback,
        image_data=image_data,
        image_mime_type=str(image_mime_type or "image/png"),
        image_filename=str(image_filename or "image.png"),
        kwargs=kwargs,
    )


async def complete_with_config(
    config: LLMConfig,
    prompt: str,
    system_prompt: str = "You are a helpful assistant.",
    messages: list[dict[str, Any]] | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY,
    exponential_backoff: bool = DEFAULT_EXPONENTIAL_BACKOFF,
    allow_image_fallback: bool | None = None,
    **kwargs: Any,
) -> str:
    """Complete using only the supplied, fully resolved configuration."""
    forbidden = {
        "model",
        "api_key",
        "base_url",
        "api_version",
        "binding",
        "effective_url",
        "extra_headers",
        "provider_mode",
        "provider_name",
        "reasoning_effort",
        "wire_api",
    }.intersection(kwargs)
    if forbidden:
        names = ", ".join(sorted(forbidden))
        raise TypeError(f"complete_with_config does not accept config overrides: {names}")

    image_data = kwargs.pop("image_data", None)
    image_mime_type = kwargs.pop("image_mime_type", "image/png")
    image_filename = kwargs.pop("image_filename", "image.png")
    provider_spec = _resolve_provider_spec(
        binding=config.provider_name or config.binding,
        model=config.model,
        api_key=config.api_key,
        base_url=config.effective_url or config.base_url,
        fallback=config.provider_name or config.binding,
    )
    provider = build_isolated_provider(config)
    try:
        return await _complete_with_resolved_config(
            config,
            provider_spec,
            prompt=prompt,
            system_prompt=system_prompt,
            messages=messages,
            max_retries=max_retries,
            retry_delay=retry_delay,
            exponential_backoff=exponential_backoff,
            allow_image_fallback=allow_image_fallback,
            image_data=image_data,
            image_mime_type=str(image_mime_type or "image/png"),
            image_filename=str(image_filename or "image.png"),
            kwargs=kwargs,
            provider=provider,
        )
    finally:
        await provider.aclose()


async def stream(
    prompt: str,
    system_prompt: str = "You are a helpful assistant.",
    model: str | None = None,
    api_key: str | list[str] | None = None,
    base_url: str | None = None,
    api_version: str | None = None,
    binding: str | None = None,
    messages: list[dict[str, Any]] | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY,
    exponential_backoff: bool = DEFAULT_EXPONENTIAL_BACKOFF,
    allow_image_fallback: bool | None = None,
    outcome: StreamOutcome | None = None,
    **kwargs: Any,
) -> AsyncGenerator[str, None]:
    """Stream a completion as text chunks.

    ``outcome``, when given, is filled with the provider's terminal reason and
    usage once the stream ends. A caller that parses the streamed text needs it
    to tell a complete response from one cut off at ``max_tokens`` (#1545).
    """
    caller_extra_headers = kwargs.pop("extra_headers", None)
    reasoning_effort = kwargs.pop("reasoning_effort", None)
    image_data = kwargs.pop("image_data", None)
    image_mime_type = kwargs.pop("image_mime_type", "image/png")
    image_filename = kwargs.pop("image_filename", "image.png")
    stream_coalesce_chars = _coerce_stream_coalesce_chars(
        kwargs.pop("stream_coalesce_chars", DEFAULT_STREAM_COALESCE_CHARS)
    )
    stream_coalesce_seconds = _coerce_stream_coalesce_seconds(
        kwargs.pop("stream_coalesce_seconds", DEFAULT_STREAM_COALESCE_SECONDS)
    )

    config, provider_spec = _resolve_call_config(
        model=model,
        api_key=api_key,
        base_url=base_url,
        api_version=api_version,
        binding=binding,
        extra_headers=caller_extra_headers,
        reasoning_effort=reasoning_effort,
    )
    base_messages = _build_messages(prompt, system_prompt, messages)
    retry_delays = _build_retry_delays(max_retries, retry_delay, exponential_backoff)
    if chain_configured():
        # Waiting out the full 8x5s->120s schedule on a dead primary is exactly
        # the ten-minute silence in #2693: with a fallback available, one
        # attempt per candidate and then move on.
        retry_delays = retry_delays[:1]

    queue: asyncio.Queue[str | BaseException | None] = asyncio.Queue()
    saw_output = False
    saw_content = False
    in_think_block = False

    async def _on_reasoning_delta(chunk: str) -> None:
        nonlocal saw_output, in_think_block
        if not chunk:
            return
        saw_output = True
        if not in_think_block:
            in_think_block = True
            await queue.put("<think>")
        await queue.put(chunk)

    async def _on_content_delta(chunk: str) -> None:
        nonlocal saw_output, saw_content, in_think_block
        if not chunk:
            return
        saw_output = True
        saw_content = True
        if in_think_block:
            in_think_block = False
            await queue.put("</think>")
        await queue.put(chunk)

    async def _runner() -> None:
        nonlocal saw_output, in_think_block

        async def _attempt(active_config: LLMConfig) -> Any:
            active_spec = (
                provider_spec
                if active_config is config
                else _resolve_provider_spec(
                    binding=active_config.provider_name or active_config.binding,
                    model=active_config.model,
                    api_key=active_config.api_key,
                    base_url=active_config.effective_url or active_config.base_url,
                    fallback=active_config.provider_name or active_config.binding,
                )
            )
            active_binding = _capability_binding(active_config, active_spec)
            attempt_messages = _apply_inline_image_data(
                base_messages,
                binding=active_binding,
                model=active_config.model,
                image_data=image_data,
                image_mime_type=str(image_mime_type or "image/png"),
                image_filename=str(image_filename or "image.png"),
            )
            attempt_extra_kwargs = _sanitize_call_kwargs(
                binding=active_binding, model=active_config.model, kwargs=kwargs
            )
            attempt_image_fallback = (
                not supports_vision(active_binding, active_config.model)
                if allow_image_fallback is None
                else allow_image_fallback
            )
            # The worker owns the lease, including cancellation by the reader.
            with acquire_runtime_provider(active_config) as provider:
                return await provider.chat_stream_with_retry(
                    messages=attempt_messages,
                    model=active_config.model,
                    reasoning_effort=active_config.reasoning_effort,
                    on_content_delta=_on_content_delta,
                    on_reasoning_delta=_on_reasoning_delta,
                    retry_delays=retry_delays,
                    allow_image_fallback=attempt_image_fallback,
                    **attempt_extra_kwargs,
                )

        try:
            if chain_configured():
                from .request_budget import mark_span_retry, model_call_scope

                async def _attempt_stream_candidate(candidate: Any) -> Any:
                    fallback = candidate.config.model != config.model or (
                        candidate.config.provider_name != config.provider_name
                    )
                    with model_call_scope(
                        provider_id=candidate.config.provider_name,
                        model_id=candidate.config.model,
                        profile_id=getattr(candidate.config, "profile_id", ""),
                        catalog_entry_id=getattr(candidate.config, "catalog_entry_id", ""),
                        canonical_model_key=getattr(candidate.config, "canonical_model_key", ""),
                        service_type=getattr(candidate.config, "service_type", "llm") or "llm",
                        source="services-fallback-stream-chain",
                        fallback=fallback,
                    ):
                        mark_span_retry(fallback=fallback)
                        candidate_response = await _attempt(candidate.config)
                        if candidate_response.finish_reason == "error" and not saw_output:
                            raise map_error(
                                RuntimeError(candidate_response.content or "LLM request failed"),
                                provider=candidate.config.provider_name,
                            )
                        return candidate_response

                # Switching is only safe before any delta escaped; the attempt
                # raises `partial_response=True` after output, which is not
                # switchable, so this cannot splice two answers (#2693 P2).
                stream_chain = chain_from_config(config)
                response = await call_with_failover(
                    _attempt_stream_candidate,
                    owner_id=current_owner(),
                    candidates=stream_chain,
                    candidate_validator=_build_fallback_validator(
                        kwargs, messages=base_messages, streaming=True, candidates=stream_chain
                    ),
                )
            else:
                response = await _attempt(config)
            if outcome is not None:
                outcome.finish_reason = str(response.finish_reason or "")
                outcome.usage = dict(response.usage or {})
            if in_think_block:
                in_think_block = False
                await queue.put("</think>")
            # Some providers synthesize a final response only after the stream.
            # Do not replay reasoning_content as user-visible answer text, and
            # never surface an error-shaped response's operator message as if
            # the model had written it: that case is raised below instead.
            if (
                response.finish_reason != "error"
                and not saw_content
                and response.content
                and response.content != response.reasoning_content
            ):
                saw_output = True
                await queue.put(response.content)
            if response.finish_reason == "error" and not saw_output:
                await queue.put(
                    map_error(
                        RuntimeError(response.content or "LLM request failed"),
                        provider=config.provider_name,
                    )
                )
        except Exception as exc:
            from .parameter_adapter import UnsupportedModelCapabilityError
            from .request_budget import budget_error_from

            if budget_err := budget_error_from(exc):
                await queue.put(budget_err)
            elif isinstance(exc, UnsupportedModelCapabilityError):
                await queue.put(exc)
            elif isinstance(getattr(exc, "last_error", None), UnsupportedModelCapabilityError):
                await queue.put(getattr(exc, "last_error"))
            else:
                await queue.put(map_error(exc, provider=config.provider_name))
        finally:
            await queue.put(None)

    task = asyncio.create_task(_runner())
    try:
        sent_first_text_chunk = False
        buffered_chunks: list[str] = []
        buffered_chars = 0

        def _flush_buffer() -> str:
            nonlocal buffered_chars
            text = "".join(buffered_chunks)
            buffered_chunks.clear()
            buffered_chars = 0
            return text

        async def _queue_get(timeout: float | None = None) -> str | BaseException | None:
            if timeout is None:
                return await queue.get()
            return await asyncio.wait_for(queue.get(), timeout=timeout)

        while True:
            item = await queue.get()
            if item is None:
                if buffered_chunks:
                    yield _flush_buffer()
                break
            if isinstance(item, BaseException):
                if buffered_chunks:
                    yield _flush_buffer()
                raise item
            if item in STREAM_CONTROL_TOKENS or stream_coalesce_seconds <= 0:
                if buffered_chunks:
                    yield _flush_buffer()
                yield item
                continue
            if not sent_first_text_chunk:
                sent_first_text_chunk = True
                yield item
                continue
            buffered_chunks.append(item)
            buffered_chars += len(item)
            deadline = asyncio.get_running_loop().time() + stream_coalesce_seconds
            while buffered_chunks and buffered_chars < stream_coalesce_chars:
                timeout = deadline - asyncio.get_running_loop().time()
                if timeout <= 0:
                    break
                try:
                    next_item = await _queue_get(timeout)
                except asyncio.TimeoutError:
                    break
                if next_item is None:
                    if buffered_chunks:
                        yield _flush_buffer()
                    await task
                    return
                if isinstance(next_item, BaseException):
                    if buffered_chunks:
                        yield _flush_buffer()
                    raise next_item
                if next_item in STREAM_CONTROL_TOKENS:
                    if buffered_chunks:
                        yield _flush_buffer()
                    yield next_item
                    break
                buffered_chunks.append(next_item)
                buffered_chars += len(next_item)
            if buffered_chunks:
                yield _flush_buffer()
        await task
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def fetch_models(
    binding: str,
    base_url: str = "",
    api_key: str | None = None,
    api_format: str = "auto",
) -> list[str]:
    from .request_budget import enforce_metadata_discovery_policy

    canonical = canonical_provider_name(binding)
    enforce_metadata_discovery_policy(
        base_url,
        opaque=canonical in {"github_copilot", "codebuddy", "claude_code"},
        service_type="model",
    )
    if canonical == "github_copilot":
        from deeptutor.services.github_copilot_auth import list_github_copilot_models

        return await list_github_copilot_models()

    if canonical == "codebuddy":
        from .provider_core.codebuddy_models import fetch_codebuddy_models

        return await fetch_codebuddy_models(api_key)

    if canonical == "claude_code":
        from .provider_core.claude_code_provider import fetch_claude_code_models

        return await fetch_claude_code_models()

    if is_local_llm_server(base_url):
        from . import local_provider

        return await local_provider.fetch_models(base_url, api_key)

    from . import cloud_provider

    return await cloud_provider.fetch_models(base_url, api_key, binding, api_format=api_format)


def _build_api_provider_presets() -> dict[str, ApiProviderPreset]:
    presets: dict[str, ApiProviderPreset] = {}
    for spec in PROVIDERS:
        if spec.is_local:
            continue
        presets[spec.name] = {
            "name": spec.label,
            "base_url": spec.default_api_base,
            "requires_key": not spec.is_oauth,
            "models": [],
            "binding": spec.name,
        }
    return presets


def _build_local_provider_presets() -> dict[str, LocalProviderPreset]:
    presets: dict[str, LocalProviderPreset] = {}
    for spec in PROVIDERS:
        if not spec.is_local:
            continue
        presets[spec.name] = {
            "name": spec.label,
            "base_url": spec.default_api_base,
            "requires_key": False,
            "default_key": "sk-no-key-required",
            "binding": spec.name,
        }
    return presets


API_PROVIDER_PRESETS: dict[str, ApiProviderPreset] = _build_api_provider_presets()
LOCAL_PROVIDER_PRESETS: dict[str, LocalProviderPreset] = _build_local_provider_presets()


def get_provider_presets() -> ProviderPresetBundle:
    return {
        "api": API_PROVIDER_PRESETS,
        "local": LOCAL_PROVIDER_PRESETS,
    }


__all__ = [
    "complete",
    "stream",
    "fetch_models",
    "get_provider_presets",
    "API_PROVIDER_PRESETS",
    "LOCAL_PROVIDER_PRESETS",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_RETRY_DELAY",
    "DEFAULT_EXPONENTIAL_BACKOFF",
    "LLMFactory",
]


class LLMFactory:
    """Compatibility factory for legacy integrations."""

    @staticmethod
    def get_provider(config: LLMConfig):
        return get_runtime_provider(config)
