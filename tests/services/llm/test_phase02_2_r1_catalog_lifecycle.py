"""Phase 02.2-R1 Task 1 closed-loop tests: catalog discovery lifecycle, persistence, cache isolation, and in-flight coalescing."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config.model_catalog import ModelCatalogService, _default_catalog
from deeptutor.services.config.settings_draft import SettingsDraftService
from deeptutor.services.llm.catalog_discovery import (
    _cache_file_path,
    clear_discovery_cache,
    get_cached_provider_catalog,
    get_persisted_discovery_status_map,
    refresh_provider_catalog,
)
from deeptutor.services.llm.capability_registry import get_capability_registry
from deeptutor.services.llm.model_registry import ModelOrigin, ModelStatus


@contextmanager
def _mock_discovery_server(handler_fn):
    requests_seen: list[dict[str, Any]] = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            with lock:
                requests_seen.append({"path": self.path, "headers": dict(self.headers)})
                idx = len(requests_seen)
            status, headers, raw_body = handler_fn(self.path, idx)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw_body)))
            self.end_headers()
            self.wfile.write(raw_body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests_seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_catalog_lifecycle_five_states_persistence_and_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    clear_discovery_cache()

    catalog: dict[str, Any] = deepcopy(_default_catalog())
    catalog["services"]["llm"]["active_profile_id"] = "p-dash"
    catalog["services"]["llm"]["active_model_id"] = "m-user-added"
    catalog["services"]["task"]["active_profile_id"] = "p-dash"
    catalog["services"]["task"]["active_model_id"] = "m-user-added"
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": "p-dash",
            "name": "Bailian",
            "binding": "dashscope",
            "base_url": "",
            "api_key": "sk-secret-value-never-cache",
            "models": [
                {
                    "id": "m-user-added",
                    "name": "My Configured Discovered Model",
                    "model": "qwen-old-snapshot",
                    "origin": "discovered",
                    "discovered": True,
                    "capabilities": {"tools": True, "vision": False},
                    "context_window": "131072",
                },
                {
                    "id": "m-user-custom",
                    "name": "My Campus Model",
                    "model": "campus-custom-8b",
                    "origin": "user_custom",
                    "capabilities": {"tools": True},
                },
                {
                    "id": "m-disabled-routing",
                    "name": "Manual Only Model",
                    "model": "qwen-plus",
                    "auto_routing_eligible": False,
                },
            ],
        }
    ]
    svc = ModelCatalogService(tmp_path / "model_catalog.json")
    draft_svc = SettingsDraftService(tmp_path / "settings_draft.json")
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: svc)
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft_svc)
    svc.save(catalog)

    phase = {"mode": "initial"}

    def handler(path: str, _count: int):
        mode = phase["mode"]
        if mode == "initial":
            models = [
                {"id": "qwen-old-snapshot"},
                {"id": "qwen-fresh-discovered"},
                {"id": "qwen-plus"},
            ]
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": models}).encode()
        if mode == "partial":
            # Partial pagination (after_id repeated / unresolved) MUST NOT mark missing models unavailable
            return (
                200,
                {"Content-Type": "application/json"},
                json.dumps({"data": [{"id": "qwen-plus"}], "has_more": True, "last_id": "bad"}).encode(),
            )
        if mode == "empty":
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": []}).encode()
        if mode == "fail":
            return 503, {"Content-Type": "application/json"}, b'{"error":"down"}'
        if mode == "retired":
            # qwen-old-snapshot & qwen-fresh-discovered disappeared in complete snapshot
            models = [{"id": "qwen-plus"}, {"id": "qwen-next"}]
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": models}).encode()
        if mode == "recovered":
            models = [
                {"id": "qwen-old-snapshot"},
                {"id": "qwen-fresh-discovered"},
                {"id": "qwen-plus"},
            ]
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": models}).encode()
        return 404, {}, b"{}"

    with _mock_discovery_server(handler) as (url, _reqs):
        # Update profile base_url to local test server
        loaded = svc.load()
        loaded["services"]["llm"]["profiles"][0]["base_url"] = f"{url}/v1"
        svc.save(loaded)

        # 1. Initial complete discovery: 5 distinct states without mutating saved catalog
        r1 = await settings_router.refresh_provider_catalog_endpoint(
            settings_router.CatalogRefreshPayload(
                binding="dashscope",
                base_url=f"{url}/v1",
                api_key="***",
                profile_id="p-dash",
                service="llm",
            )
        )
        assert r1["refresh_status"] == "connected"
        assert r1["snapshot_complete"] is True
        by_id = {m["model_id"]: m for m in r1["models"]}
        assert by_id["qwen-max"]["model_state"] == "official_declared"
        assert by_id["qwen-max"]["configured"] is False
        assert by_id["qwen-max"]["auto_routing_eligible"] is False
        assert by_id["qwen-fresh-discovered"]["model_state"] == "discovered_unconfigured"
        assert by_id["qwen-fresh-discovered"]["configured"] is False
        assert by_id["qwen-fresh-discovered"]["auto_routing_eligible"] is False
        assert by_id["qwen-old-snapshot"]["model_state"] == "configured_auto_routing_eligible"
        assert by_id["campus-custom-8b"]["model_state"] == "user_custom"
        assert by_id["qwen-plus"]["model_state"] == "user_added"
        assert by_id["qwen-plus"]["auto_routing_eligible"] is False

        # Saved catalog was NOT mutated to auto-add discovered models or change active/task models
        saved_after = svc.load()
        saved_models = saved_after["services"]["llm"]["profiles"][0]["models"]
        assert len(saved_models) == 3
        assert saved_after["services"]["llm"]["active_model_id"] == "m-user-added"
        assert saved_after["services"]["task"]["active_model_id"] == "m-user-added"

        # 2. Candidate query MUST exclude unconfigured discovered models even when requested
        cand_with_disc = await settings_router.query_model_candidates(
            settings_router.ModelCandidatesQuery(
                service_type="llm",
                include_discovered_unconfigured=True,
                require_auto_routing_eligible=True,
            )
        )
        eligible_ids = {c["vendor_model_id"] for c in cand_with_disc["eligible"]}
        ineligible_map = {c["vendor_model_id"]: c for c in cand_with_disc["ineligible"]}
        assert "qwen-old-snapshot" in eligible_ids
        assert "qwen-fresh-discovered" not in eligible_ids
        assert "model_not_configured" in ineligible_map["qwen-fresh-discovered"]["exclusion_reasons"]
        assert "auto_routing_disabled" in ineligible_map["qwen-plus"]["exclusion_reasons"]

        # 3. Partial / empty / failed refreshes do NOT mark qwen-old-snapshot unavailable
        for mode_name in ("partial", "empty", "fail"):
            phase["mode"] = mode_name
            res = await settings_router.refresh_provider_catalog_endpoint(
                settings_router.CatalogRefreshPayload(
                    binding="dashscope",
                    base_url=f"{url}/v1",
                    api_key="***",
                    profile_id="p-dash",
                    service="llm",
                )
            )
            status_map = get_persisted_discovery_status_map(
                "dashscope", profile_id="p-dash", base_url=f"{url}/v1", service_type="llm"
            )
            assert status_map["qwen-old-snapshot"]["status"] == ModelStatus.ACTIVE.value
            if mode_name in {"partial", "empty"}:
                assert res["snapshot_complete"] is False

        # 4. Authoritative complete snapshot where qwen-old-snapshot vanished persists unavailable
        phase["mode"] = "retired"
        retired_res = await settings_router.refresh_provider_catalog_endpoint(
            settings_router.CatalogRefreshPayload(
                binding="dashscope",
                base_url=f"{url}/v1",
                api_key="***",
                profile_id="p-dash",
                service="llm",
            )
        )
        assert retired_res["snapshot_complete"] is True
        retired_map = {m["model_id"]: m for m in retired_res["models"]}
        assert retired_map["qwen-old-snapshot"]["status"] == ModelStatus.UNAVAILABLE.value
        assert retired_map["campus-custom-8b"]["status"] == ModelStatus.ACTIVE.value

        # Simulate process restart by clearing in-memory cache; disk cache MUST preserve unavailable
        clear_in_mem = get_persisted_discovery_status_map(
            "dashscope", profile_id="p-dash", base_url=f"{url}/v1", service_type="llm"
        )
        assert clear_in_mem["qwen-old-snapshot"]["status"] == ModelStatus.UNAVAILABLE.value

        # Production candidate filter MUST now exclude qwen-old-snapshot!
        cand_retired = await settings_router.query_model_candidates(
            settings_router.ModelCandidatesQuery(service_type="llm")
        )
        assert "qwen-old-snapshot" not in {c["vendor_model_id"] for c in cand_retired["eligible"]}
        retired_reasons = {
            c["vendor_model_id"]: c["exclusion_reasons"] for c in cand_retired["ineligible"]
        }
        assert "model_status_unavailable" in retired_reasons["qwen-old-snapshot"]
        # Custom user model & user override stay intact
        assert "campus-custom-8b" in {c["vendor_model_id"] for c in cand_retired["eligible"]}

        # 5. Model reappears in later complete listing -> automatically recovers to active
        phase["mode"] = "recovered"
        rec_res = await settings_router.refresh_provider_catalog_endpoint(
            settings_router.CatalogRefreshPayload(
                binding="dashscope",
                base_url=f"{url}/v1",
                api_key="***",
                profile_id="p-dash",
                service="llm",
            )
        )
        assert {m["model_id"]: m for m in rec_res["models"]}["qwen-old-snapshot"]["status"] == "active"
        cand_rec = await settings_router.query_model_candidates(
            settings_router.ModelCandidatesQuery(service_type="llm")
        )
        assert "qwen-old-snapshot" in {c["vendor_model_id"] for c in cand_rec["eligible"]}


@pytest.mark.asyncio
async def test_discovery_cache_isolation_secrets_and_multiprocess_safety(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home_a = tmp_path / "home_a"
    home_b = tmp_path / "home_b"
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")

    def handler(path: str, _count: int):
        if "/ep-a/" in path:
            return 200, {}, json.dumps({"data": [{"id": "model-ep-a"}]}).encode()
        if "/ep-b/" in path:
            return 200, {}, json.dumps({"data": [{"id": "model-ep-b"}]}).encode()
        return 200, {}, json.dumps({"data": [{"id": "model-shared"}]}).encode()

    with _mock_discovery_server(handler) as (url, _reqs):
        monkeypatch.setenv("DEEPTUTOR_HOME", str(home_a))
        clear_discovery_cache(all_paths=True)
        await refresh_provider_catalog(
            "custom",
            f"{url}/ep-a/v1?api_key=leak-token-in-query",
            "sk-top-secret-key-value",
            profile_id="prof-1",
            service_type="llm",
            extra_headers={"Authorization": "Bearer secret-hdr-val"},
        )
        await refresh_provider_catalog(
            "custom",
            f"{url}/ep-b/v1",
            "sk-top-secret-key-value",
            profile_id="prof-1",
            service_type="embedding",
        )

        # Verify cache isolation between endpoints and service_types
        c_llm_a = get_cached_provider_catalog(
            "custom", profile_id="prof-1", base_url=f"{url}/ep-a/v1", service_type="llm"
        )
        c_emb_b = get_cached_provider_catalog(
            "custom", profile_id="prof-1", base_url=f"{url}/ep-b/v1", service_type="embedding"
        )
        assert c_llm_a["cache_hit"] is True
        assert {m["model_id"] for m in c_llm_a["models"]} == {"model-ep-a"}
        assert {m["model_id"] for m in c_emb_b["models"]} == {"model-ep-b"}
        # Different profile_id / base_url / service_type misses
        assert (
            get_cached_provider_catalog(
                "custom", profile_id="prof-2", base_url=f"{url}/ep-a/v1", service_type="llm"
            )["cache_hit"]
            is False
        )
        assert (
            get_cached_provider_catalog(
                "custom", profile_id="prof-1", base_url=f"{url}/ep-a/v1", service_type="embedding"
            )["cache_hit"]
            is False
        )

        # Verify zero secrets persisted anywhere in model_discovery_cache.json
        cache_path_a = _cache_file_path()
        raw_disk = cache_path_a.read_text(encoding="utf-8")
        assert "sk-top-secret-key-value" not in raw_disk
        assert "leak-token-in-query" not in raw_disk
        assert "secret-hdr-val" not in raw_disk

        # Switch DEEPTUTOR_HOME -> MUST NOT read home_a's in-memory cache!
        monkeypatch.setenv("DEEPTUTOR_HOME", str(home_b))
        c_home_b = get_cached_provider_catalog(
            "custom", profile_id="prof-1", base_url=f"{url}/ep-a/v1", service_type="llm"
        )
        assert c_home_b["cache_hit"] is False

        # Cross-process atomic cache write: spawn 2 subprocesses writing distinct profiles concurrently
        monkeypatch.setenv("DEEPTUTOR_HOME", str(home_a))
        script = (
            "import asyncio, sys\n"
            "from deeptutor.services.llm.catalog_discovery import refresh_provider_catalog\n"
            "pid = sys.argv[1]\n"
            "url = sys.argv[2]\n"
            "asyncio.run(refresh_provider_catalog('custom', url, 'sk-sub', profile_id=pid))\n"
        )
        env = dict(os.environ)
        env["DEEPTUTOR_HOME"] = str(home_a)
        env["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
        p1 = subprocess.Popen([sys.executable, "-c", script, "mp-prof-1", f"{url}/v1"], env=env)
        p2 = subprocess.Popen([sys.executable, "-c", script, "mp-prof-2", f"{url}/v1"], env=env)
        assert p1.wait(timeout=30) == 0
        assert p2.wait(timeout=30) == 0

        mp1 = get_cached_provider_catalog("custom", profile_id="mp-prof-1", base_url=f"{url}/v1")
        mp2 = get_cached_provider_catalog("custom", profile_id="mp-prof-2", base_url=f"{url}/v1")
        assert mp1["cache_hit"] is True
        assert mp2["cache_hit"] is True


@pytest.mark.asyncio
async def test_concurrent_refresh_true_inflight_coalescing_and_config_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    clear_discovery_cache(all_paths=True)

    generation = {"v": 1}

    def handler(path: str, _count: int):
        # Hold the socket slightly so 5 concurrent callers overlap cleanly in-flight
        time.sleep(0.15)
        if "/alt/" in path:
            return 200, {}, json.dumps({"data": [{"id": "alt-model"}]}).encode()
        return (
            200,
            {},
            json.dumps({"data": [{"id": f"coalesced-gen-{generation['v']}"}]}).encode(),
        )

    with _mock_discovery_server(handler) as (url, reqs):
        # 1. 5 identical concurrent refreshes -> MUST trigger exactly 1 provider HTTP request!
        results = await asyncio.gather(
            *[
                refresh_provider_catalog(
                    "custom",
                    f"{url}/v1",
                    "sk-coalesce",
                    profile_id="p-coal",
                    service_type="llm",
                )
                for _ in range(5)
            ]
        )
        assert len(reqs) == 1
        assert all(r["refresh_status"] == "connected" for r in results)
        assert all(any(m["model_id"] == "coalesced-gen-1" for m in r["models"]) for r in results)

        # 2. Mid-flight different config runs independently without waiting on or overwriting first
        generation["v"] = 2
        res_main, res_alt = await asyncio.gather(
            refresh_provider_catalog("custom", f"{url}/v1", "sk-coalesce", profile_id="p-coal"),
            refresh_provider_catalog("custom", f"{url}/alt/v1", "sk-coalesce", profile_id="p-coal"),
        )
        assert len(reqs) == 3  # +1 for v1, +1 for alt/v1
        assert any(m["model_id"] == "coalesced-gen-2" for m in res_main["models"])
        assert any(m["model_id"] == "alt-model" for m in res_alt["models"])

        # 3. Subsequent manual refresh hits provider again (not stuck in coalesced cache)
        generation["v"] = 3
        res3 = await refresh_provider_catalog("custom", f"{url}/v1", "sk-coalesce", profile_id="p-coal")
        assert len(reqs) == 4
        assert any(m["model_id"] == "coalesced-gen-3" for m in res3["models"])
