"""Synthetic Phase 02.2 performance benchmark for 10, 100, and 1000 catalog models."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deeptutor.services.config.model_catalog import ModelCatalogService, _default_catalog  # noqa: E402
from deeptutor.services.llm.candidate_filter import (  # noqa: E402
    TaskCapabilityRequirements,
    filter_model_candidates,
)
from deeptutor.services.llm.capability_registry import ModelCapabilityRegistry  # noqa: E402
from deeptutor.services.llm.catalog_discovery import (  # noqa: E402
    clear_discovery_cache,
    get_cached_provider_catalog,
    refresh_provider_catalog,
)
from deeptutor.services.llm.model_registry import resolve_catalog_identities  # noqa: E402


def _percentile(samples_ms: list[float], pct: float) -> float:
    ordered = sorted(samples_ms)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _synthetic_catalog(count: int) -> dict[str, Any]:
    catalog = deepcopy(_default_catalog())
    providers = ("dashscope", "deepseek", "zhipu", "moonshot", "custom")
    models_by_provider: dict[str, list[dict[str, Any]]] = {p: [] for p in providers}
    for i in range(count):
        p = providers[i % len(providers)]
        model_name = (
            "qwen-plus"
            if p == "dashscope" and i % 3 == 0
            else "deepseek-reasoner"
            if p == "deepseek"
            else f"synth-{p}-model-{i}"
        )
        models_by_provider[p].append(
            {
                "id": f"m-{i}",
                "name": f"Synthetic {p} #{i}",
                "model": model_name,
                "context_window": "131072" if i % 2 == 0 else "",
            }
        )
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": f"prof-{p}",
            "name": f"Provider {p}",
            "binding": p,
            "base_url": "http://127.0.0.1:8000/v1",
            "api_key": "sk-synth-bench",
            "models": models_by_provider[p],
        }
        for p in providers
    ]
    return catalog


def _measure(fn, iterations: int = 15) -> dict[str, float]:
    times_ms: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        fn()
        times_ms.append((time.perf_counter() - start) * 1000.0)
    return {
        "samples": iterations,
        "p50_ms": round(_percentile(times_ms, 50), 3),
        "p95_ms": round(_percentile(times_ms, 95), 3),
        "mean_ms": round(statistics.mean(times_ms), 3),
    }


async def _measure_catalog_cache_and_concurrency(model_count: int, home_dir: Path) -> dict[str, Any]:
    discovered_payload = json.dumps(
        {"data": [{"id": f"disc-model-{i}"} for i in range(model_count)]}
    ).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(discovered_payload)))
            self.end_headers()
            self.wfile.write(discovered_payload)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        clear_discovery_cache()

        # Cache miss (initial network refresh against local server)
        miss_times: list[float] = []
        for _ in range(5):
            clear_discovery_cache()
            t0 = time.perf_counter()
            await refresh_provider_catalog("custom", url, "sk-bench", profile_id=f"bench-{model_count}")
            miss_times.append((time.perf_counter() - t0) * 1000.0)

        # Cache hit (local read, zero network)
        hit_times: list[float] = []
        for _ in range(15):
            t0 = time.perf_counter()
            get_cached_provider_catalog("custom", profile_id=f"bench-{model_count}", base_url=url)
            hit_times.append((time.perf_counter() - t0) * 1000.0)

        # Concurrent refresh (5 simultaneous coroutines serialized per profile key)
        t_conc0 = time.perf_counter()
        conc_results = await asyncio.gather(
            *[
                refresh_provider_catalog("custom", url, "sk-bench", profile_id=f"bench-{model_count}")
                for _ in range(5)
            ]
        )
        conc_ms = (time.perf_counter() - t_conc0) * 1000.0
        assert all(r["refresh_status"] == "connected" for r in conc_results)
        return {
            "cache_miss_p50_ms": round(_percentile(miss_times, 50), 3),
            "cache_miss_p95_ms": round(_percentile(miss_times, 95), 3),
            "cache_hit_p50_ms": round(_percentile(hit_times, 50), 3),
            "cache_hit_p95_ms": round(_percentile(hit_times, 95), 3),
            "concurrent_5x_total_ms": round(conc_ms, 3),
        }
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
    tmp_root = ROOT / "docs-cn" / "phase-02-2" / "logs" / "_bench_tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
        tmp_path = Path(tmp)
        os.environ["DEEPTUTOR_HOME"] = str(tmp_path)
        registry = ModelCapabilityRegistry()
        req = TaskCapabilityRequirements(
            service_type="llm",
            tool_calling=True,
            min_context_window=65536,
            require_exact_network_budget=True,
        )

        scales: dict[str, Any] = {}
        for size in (10, 100, 1000):
            cat_file = tmp_path / f"catalog_{size}.json"
            svc = ModelCatalogService(cat_file)
            svc.save(_synthetic_catalog(size))

            load_stats = _measure(lambda: resolve_catalog_identities(svc.load(), service="llm"), iterations=15)

            loaded = svc.load()
            profiles_cache: list[Any] = []

            def _resolve_all() -> None:
                profiles_cache.clear()
                for prof in loaded["services"]["llm"]["profiles"]:
                    for m in prof["models"]:
                        profiles_cache.append(
                            registry.resolve(
                                provider_id=prof["binding"],
                                model_id=m["model"],
                                profile_id=prof["id"],
                                raw_model=m,
                                api_key=prof["api_key"],
                                base_url=prof["base_url"],
                            )
                        )

            query_stats = _measure(_resolve_all, iterations=12)
            filter_stats = _measure(lambda: filter_model_candidates(profiles_cache, req), iterations=15)
            cache_conc = asyncio.run(_measure_catalog_cache_and_concurrency(size, tmp_path))
            scales[str(size)] = {
                "catalog_load_and_identity": load_stats,
                "capability_query_all": query_stats,
                "candidate_filter_all": filter_stats,
                "discovery_cache_and_concurrency": cache_conc,
            }

        report = {
            "environment": {
                "python_version": platform.python_version(),
                "platform": platform.platform(),
                "mode": "offline_test_local_loopback_synthetic",
                "real_paid_calls": 0,
            },
            "scales": scales,
        }
        out_path = ROOT / "docs-cn" / "phase-02-2" / "logs" / "performance-benchmark.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
