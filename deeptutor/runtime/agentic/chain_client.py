"""OpenAI-shaped client over an ordered provider chain (issue #2693 P1).

The agent loop streams through an OpenAI-compatible facade, and a streaming
failure surfaces during iteration — after the loop has already decided it can
retry because nothing was emitted. So this wrapper does not try to fail over
inside ``create``: it exposes :meth:`advance`, which the loop calls in its
existing "failed before output, retrying" branch. That keeps the switch on the
one path that already knows no output escaped, and needs no change to how a
stream is consumed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Sequence

from deeptutor.runtime.agentic.client import LLMClientConfig, build_openai_client
from deeptutor.services.llm import failover


_INTERNAL_ROUTING_CONTROL_KEYS: tuple[str, ...] = (
    "required_capabilities",
    "strict_capability_preflight",
    "require_verified_capabilities",
    "amor_decision_id",
    "amor_routing_metadata",
)


def _client_config(candidate: failover.Candidate, *, template: LLMClientConfig) -> LLMClientConfig:
    """Per-candidate client config, inheriting the turn's transport and constraint settings."""
    config = candidate.config
    is_template = config is template
    profile_id = str(getattr(config, "profile_id", "") or ("" if is_template else candidate.profile_id) or "")
    raw_caps = getattr(config, "capabilities", None)
    return LLMClientConfig(
        binding=getattr(config, "provider_name", None) or template.binding,
        model=getattr(config, "model", None) or template.model,
        api_key=getattr(config, "api_key", None) or template.api_key,
        base_url=getattr(config, "base_url", None) or template.base_url,
        api_version=getattr(config, "api_version", None) or template.api_version,
        extra_headers=getattr(config, "extra_headers", None) or template.extra_headers,
        reasoning_effort=(getattr(config, "reasoning_effort", None) or template.reasoning_effort),
        wire_api=getattr(config, "wire_api", None) or template.wire_api,
        api_format=getattr(config, "api_format", None) or template.api_format,
        profile_id=profile_id,
        catalog_entry_id=str(getattr(config, "catalog_entry_id", "") or ""),
        canonical_model_key=str(getattr(config, "canonical_model_key", "") or ""),
        service_type=str(getattr(config, "service_type", "llm") or "llm"),
        capabilities=dict(raw_caps) if isinstance(raw_caps, dict) else None,
        required_capabilities=tuple(getattr(template, "required_capabilities", ()) or ()),
        strict_capability_preflight=bool(getattr(template, "strict_capability_preflight", False)),
        require_verified_capabilities=bool(getattr(template, "require_verified_capabilities", False)),
    )


class ChainClient:
    """OpenAI facade that can move to the next healthy candidate on demand."""

    def __init__(
        self,
        candidates: Sequence[failover.Candidate],
        clients: Sequence[Any],
        *,
        owner_id: str,
        required_capabilities: Sequence[str] = (),
        strict_capability_preflight: bool = False,
        require_verified_capabilities: bool = False,
        user_pinned_model_key: str | None = None,
        forbidden_model_keys: Sequence[str] = (),
        allow_fallback_from_pinned: bool = False,
    ) -> None:
        self._candidates = list(candidates)
        self._clients = list(clients)
        self._owner_id = owner_id
        self._index = 0
        self._required_capabilities = tuple(
            str(c).strip() for c in required_capabilities if str(c or "").strip()
        )
        self._strict_capability_preflight = bool(strict_capability_preflight)
        self._require_verified_capabilities = bool(require_verified_capabilities)
        self._user_pinned_model_key = (
            str(user_pinned_model_key).strip() if user_pinned_model_key else None
        )
        self._forbidden_model_keys = tuple(
            str(k).strip() for k in forbidden_model_keys if str(k or "").strip()
        )
        self._allow_fallback_from_pinned = bool(allow_fallback_from_pinned)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    @property
    def current(self) -> failover.Candidate:
        return self._candidates[self._index]

    @property
    def remaining(self) -> int:
        return len(self._candidates) - self._index - 1

    async def _create(self, **kwargs: Any) -> Any:
        # Strip internal scheduling/preflight control fields before wire submission
        call_raw_caps = kwargs.pop("required_capabilities", None)
        call_strict = bool(kwargs.pop("strict_capability_preflight", False))
        call_require_verified = bool(kwargs.pop("require_verified_capabilities", False))
        kwargs.pop("amor_decision_id", None)
        kwargs.pop("amor_routing_metadata", None)

        merged_required: list[str] = []
        for cap in (*self._required_capabilities, *(call_raw_caps or ())):
            norm = str(cap or "").strip()
            if norm and norm not in merged_required:
                merged_required.append(norm)
        effective_strict = self._strict_capability_preflight or call_strict
        effective_require_verified = self._require_verified_capabilities or call_require_verified

        # The request carries the primary's model name; after a switch the
        # candidate's own model must be used, or the backup would be asked for a
        # model it does not serve.
        model = getattr(self.current.config, "model", "") or kwargs.get("model")
        if model:
            kwargs["model"] = model
        if self._index > 0 and isinstance(kwargs.get("messages"), list):
            # Another provider's private replay state must not reach this one.
            kwargs["messages"] = failover.drop_foreign_message_state(kwargs["messages"])
        from deeptutor.services.llm.request_budget import (
            ModelBudgetCapabilityError,
            mark_span_retry,
            model_call_scope,
            strict_network_budget_required,
        )

        active_client = self._clients[self._index]
        provider_id = str(
            getattr(self.current.config, "provider_name", "")
            or getattr(self.current.config, "binding", "")
            or ""
        )
        model_id = str(getattr(self.current.config, "model", "") or model or "")
        profile_id = str(getattr(self.current.config, "profile_id", "") or "")
        base_url = str(
            getattr(self.current.config, "effective_url", None)
            or getattr(self.current.config, "base_url", None)
            or ""
        )
        raw_caps = getattr(self.current.config, "capabilities", None)

        if merged_required or effective_strict or effective_require_verified:
            from deeptutor.services.llm.parameter_adapter import validate_required_capabilities

            raw_model: dict[str, Any] | None = None
            if profile_id or isinstance(raw_caps, dict):
                raw_model = {
                    "id": str(getattr(self.current.config, "catalog_entry_id", "") or model_id),
                    "model": model_id,
                    **({"capabilities": dict(raw_caps)} if isinstance(raw_caps, dict) else {}),
                }
            validate_required_capabilities(
                provider_id=provider_id or "openai",
                model_id=model_id,
                messages=kwargs.get("messages") if isinstance(kwargs.get("messages"), Sequence) else None,
                tools=kwargs.get("tools") if isinstance(kwargs.get("tools"), Sequence) else None,
                tool_choice=kwargs.get("tool_choice"),
                response_format=kwargs.get("response_format"),
                streaming=bool(kwargs.get("stream", False)),
                required_capabilities=merged_required,
                require_verified=effective_require_verified,
                enforce_implicit_modalities=bool(merged_required or effective_strict),
                profile_id=profile_id,
                base_url=base_url,
                raw_model=raw_model,
            )

        if (
            self._index > 0
            and getattr(active_client, "_is_opaque_budget_transport", False)
            and strict_network_budget_required()
        ):
            raise ModelBudgetCapabilityError(
                f"Strict exact_network model budget refuses fallback to opaque "
                f"provider '{provider_id or self.current.profile_id}'.",
                reason="fallback_to_opaque_provider_blocked",
                provider_id=provider_id or self.current.profile_id,
                model_id=model_id or self.current.model_id,
                service_type="llm",
                source="agentic-fallback-chain",
            )

        with model_call_scope(
            provider_id=provider_id,
            model_id=model_id,
            profile_id=profile_id,
            catalog_entry_id=str(getattr(self.current.config, "catalog_entry_id", "") or ""),
            canonical_model_key=str(getattr(self.current.config, "canonical_model_key", "") or ""),
            service_type=str(getattr(self.current.config, "service_type", "llm") or "llm"),
            source="agentic-fallback-chain",
            fallback=self._index > 0,
        ):
            mark_span_retry(fallback=self._index > 0)
            response = await active_client.chat.completions.create(**kwargs)
        # Reaching a provider successfully clears its failure ladder, so the
        # cooldown does not escalate after a recovered blip.
        self.record_success()
        return response

    def advance(self) -> failover.Candidate | None:
        """Switch to the next healthy & policy-eligible candidate."""
        if self._user_pinned_model_key and not self._allow_fallback_from_pinned:
            return None
        from deeptutor.services.llm.reliability.fallback_guard import (
            FallbackCandidateOrigin,
            validate_fallback_candidate,
        )

        has_cap_guard = bool(
            self._required_capabilities
            or self._strict_capability_preflight
            or self._require_verified_capabilities
        )
        first_policy_eligible_index: int | None = None
        for index in range(self._index + 1, len(self._candidates)):
            candidate = self._candidates[index]
            if not failover.REGISTRY.is_available(self._owner_id, candidate):
                continue
            # Always check policy constraints (pinning + forbidden) first without
            # hiding capability errors when no capable fallback exists.
            policy_decision = validate_fallback_candidate(
                candidate,
                origin=FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
                expected_service_type="llm",
                required_capabilities=(),
                require_verified_capabilities=False,
                strict_capability_preflight=False,
                user_pinned_model_key=self._user_pinned_model_key,
                allow_fallback_from_pinned=self._allow_fallback_from_pinned,
                forbidden_model_keys=self._forbidden_model_keys,
                health_registry=failover.REGISTRY,
                owner_id=self._owner_id,
                check_budget=False,
            )
            if not policy_decision.allowed:
                continue
            if first_policy_eligible_index is None:
                first_policy_eligible_index = index
            if not has_cap_guard:
                self._index = index
                return candidate
            cap_decision = validate_fallback_candidate(
                candidate,
                origin=FallbackCandidateOrigin.UPSTREAM_DECLARED_FALLBACK,
                expected_service_type="llm",
                required_capabilities=self._required_capabilities,
                require_verified_capabilities=self._require_verified_capabilities,
                strict_capability_preflight=self._strict_capability_preflight,
                user_pinned_model_key=self._user_pinned_model_key,
                allow_fallback_from_pinned=self._allow_fallback_from_pinned,
                forbidden_model_keys=self._forbidden_model_keys,
                health_registry=failover.REGISTRY,
                owner_id=self._owner_id,
                check_budget=False,
            )
            if cap_decision.allowed:
                self._index = index
                return candidate
        # No capability-verified candidate was available; still advance to the
        # first policy-eligible candidate so `_create()` executes strict
        # capability preflight and raises `UnsupportedModelCapabilityError`
        # before any HTTP request is sent.
        if first_policy_eligible_index is not None:
            self._index = first_policy_eligible_index
            return self._candidates[first_policy_eligible_index]
        return None

    def record_failure(self, exc: Exception) -> str:
        return failover.REGISTRY.record_failure(self._owner_id, self.current, exc)

    def record_success(self) -> None:
        failover.REGISTRY.record_success(self._owner_id, self.current)

    async def close(self) -> None:
        for client in self._clients:
            close = getattr(client, "close", None) or getattr(client, "aclose", None)
            if callable(close):
                try:
                    result = close()
                    if hasattr(result, "__await__"):
                        await result
                except Exception:  # pragma: no cover - best-effort cleanup
                    pass


def build_chain_client(
    template: LLMClientConfig,
    *,
    owner_id: str | None = None,
    candidates: Iterable[failover.Candidate] | None = None,
    required_capabilities: Sequence[str] = (),
    strict_capability_preflight: bool = False,
    require_verified_capabilities: bool = False,
    user_pinned_model_key: str | None = None,
    forbidden_model_keys: Sequence[str] = (),
    allow_fallback_from_pinned: bool = False,
) -> Any:
    """Build a ChainClient when a chain or strict capability preflight is active, else plain client.

    The primary is the *template* — the model this turn actually resolved (a
    user can pick a non-default model in the composer). Reading the catalog's
    active model instead would silently run the turn on a different model.
    """
    eff_required = tuple(
        str(c).strip()
        for c in (required_capabilities or getattr(template, "required_capabilities", ()) or ())
        if str(c or "").strip()
    )
    eff_strict = bool(
        strict_capability_preflight or getattr(template, "strict_capability_preflight", False)
    )
    eff_verified = bool(
        require_verified_capabilities or getattr(template, "require_verified_capabilities", False)
    )
    has_constraints = bool(eff_required or eff_strict or eff_verified)

    resolved_owner = owner_id or failover.current_owner()
    if candidates is None:
        primary = failover.Candidate(
            str(getattr(template, "binding", "") or "primary"),
            str(getattr(template, "model", "") or "model"),
            template,  # type: ignore[arg-type]
        )
        chain = [primary, *failover.declared_candidates(resolved_owner)]
    else:
        chain = list(candidates)
    healthy = [item for item in chain if failover.REGISTRY.is_available(resolved_owner, item)]
    if not healthy:
        # Everything is cooling down: give the primary one more chance rather
        # than turning the turn into a "no candidate" error.
        if has_constraints:
            fallback_cand = failover.Candidate(
                str(getattr(template, "profile_id", "") or getattr(template, "binding", "") or "primary"),
                str(getattr(template, "model", "") or "model"),
                template,  # type: ignore[arg-type]
            )
            return ChainClient(
                [fallback_cand],
                [build_openai_client(template)],
                owner_id=resolved_owner,
                required_capabilities=eff_required,
                strict_capability_preflight=eff_strict,
                require_verified_capabilities=eff_verified,
            )
        return build_openai_client(template)
    if len(healthy) == 1 and not has_constraints:
        # A single usable candidate may well be the backup (primary cooling), so
        # the client must be built for that candidate, not for the template.
        return build_openai_client(_client_config(healthy[0], template=template))
    clients = [build_openai_client(_client_config(item, template=template)) for item in healthy]
    return ChainClient(
        healthy,
        clients,
        owner_id=resolved_owner,
        required_capabilities=eff_required,
        strict_capability_preflight=eff_strict,
        require_verified_capabilities=eff_verified,
        user_pinned_model_key=user_pinned_model_key,
        forbidden_model_keys=forbidden_model_keys,
        allow_fallback_from_pinned=allow_fallback_from_pinned,
    )


__all__ = ["ChainClient", "build_chain_client"]
