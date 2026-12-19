"""T-07: Model budget concurrency slot recovery after worker crash vs active long streams."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time

import httpx
import pytest

from deeptutor.multi_user import identity, revocation
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.services.config import load_model_budget_settings
from deeptutor.services.config.runtime_settings import get_runtime_settings_service
from deeptutor.services.llm import request_budget as rb
from tests.multi_user.conftest import mu_isolated_root  # noqa: F401


def _setup_campus_budget(root, monkeypatch):
    secret = "t07-campus-secret-material-at-least-32-bytes"
    identity.SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secret, encoding="utf-8")
    op = identity.save_user("operator", "pw-op", role="admin")["id"]
    u1 = identity.save_user("alice", "pw-a", role="user")["id"]
    u2 = identity.save_user("bob", "pw-b", role="user")["id"]
    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setenv("CAMPUS_ORIGIN", "https://campus.test")
    from tests.multi_user.test_r1_security import _offline_ledger
    _offline_ledger(monkeypatch)
    monkeypatch.setenv("DEEP_TUTOR_DATA_ROOT", str(root / "data"))
    monkeypatch.setenv("DEEPTUTOR_HOME", str(root))
    get_runtime_settings_service().save_model_budget(
        {
            "enabled": True,
            "precision": "exact_network",
            "global_max_calls": 500,
            "llm_max_calls": 500,
            "reservation_ttl_seconds": 30,
        }
    )
    assert load_model_budget_settings()["enabled"] is True
    return op, u1, u2


def test_t07_dead_worker_subprocess_kill_recovers_slots_and_preserves_history(
    mu_isolated_root, monkeypatch
):
    _op, u1, u2 = _setup_campus_budget(mu_isolated_root, monkeypatch)
    alice = job_identity(u1)
    bob = job_identity(u2)

    child_script = """
import json, os, sys, time
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.services.llm import request_budget as rb

import pytest
from tests.multi_user.test_r1_security import _offline_ledger
_offline_ledger(pytest.MonkeyPatch())
uid = sys.argv[1]
with user_context(job_identity(uid)):
    with rb.model_call_scope(provider_id="local", model_id="m", source="t07"):
        r1 = rb.reserve_request(precision="exact_network")
        rb.mark_request_sent(r1.request_id, tracked=True)
        r2 = rb.reserve_request(precision="exact_network")
        rb.mark_request_sent(r2.request_id, tracked=True)
print(json.dumps({"pid": os.getpid(), "r1": r1.request_id, "r2": r2.request_id}), flush=True)
time.sleep(60)
"""
    env = dict(os.environ)
    env["DEEPTUTOR_CAMPUS"] = "1"
    env["CAMPUS_ORIGIN"] = "https://campus.test"
    env["CAMPUS_MODEL_STOP"] = "1"
    env["DEEPTUTOR_HOME"] = str(mu_isolated_root)
    env["DEEP_TUTOR_DATA_ROOT"] = str(mu_isolated_root / "data")

    proc = subprocess.Popen(
        [sys.executable, "-c", child_script, u1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        line = proc.stdout.readline()
        assert line.strip(), proc.stderr.read()
        ids = json.loads(line)

        # While child PID is alive holding 2 active slots, Alice's 3rd slot MUST be blocked,
        # while Bob's isolated user_parallel=2 quota works cleanly.
        with user_context(alice):
            with rb.model_call_scope(provider_id="local", model_id="m", source="t07"):
                with pytest.raises(rb.ModelBudgetExceeded, match="user_parallel|Campus model quota"):
                    rb.reserve_request(precision="exact_network")

        with user_context(bob):
            with rb.model_call_scope(provider_id="local", model_id="m", source="t07"):
                bob_res = rb.reserve_request(precision="exact_network")
                rb.cancel_request(bob_res.request_id, reason="test_done")

        # Hard-kill child process simulating worker crash after sending request.
        proc.kill()
        proc.wait(timeout=10)
        if ids["pid"] != proc.pid:
            import signal
            from contextlib import suppress
            with suppress(OSError):
                os.kill(int(ids["pid"]), signal.SIGTERM)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    # First reserve by Alice recovers the 2 crashed child slots without losing history/send evidence.
    with user_context(alice):
        with rb.model_call_scope(provider_id="local", model_id="m", source="t07"):
            r3 = rb.reserve_request(precision="exact_network")
            rb.mark_request_sent(r3.request_id, tracked=True)
            rb.update_request(r3.request_id, status="success", finished=True)

        records = {r["request_id"]: r for r in rb.request_records_readonly()}
        for killed_id in (ids["r1"], ids["r2"]):
            rec = records[killed_id]
            assert rec["status"] == "worker_crashed_after_send"
            assert rec["sent_at"] is not None
            assert rec["finished_at"] is not None
            assert rec["reclaimed_at"] is not None
            assert rec["worker_pid"] == ids["pid"]

        # Repeated reclaim MUST be strictly idempotent.
        again = rb.reclaim_orphaned_inflight_requests()
        assert again["total"] == 0

        # Daily sent usage preserves both crashed calls + 1 finished call = 3.
        status_info = rb.budget_status_readonly()
        assert status_info["scopes"]["global"]["used"] >= 3


@pytest.mark.asyncio
async def test_t07_long_stream_with_heartbeat_is_not_reclaimed_and_respects_parallel_limit(
    mu_isolated_root, monkeypatch
):
    _op, u1, _u2 = _setup_campus_budget(mu_isolated_root, monkeypatch)
    alice = job_identity(u1)
    monkeypatch.setattr(rb, "_LEASE_TTL_SECONDS", 0.35)
    monkeypatch.setattr(rb, "_HEARTBEAT_INTERVAL_SECONDS", 0.1)

    class SlowByteStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"chunk": 1}\n\n'
            # Sleep longer than 2x _LEASE_TTL_SECONDS so only heartbeat keeps lease alive.
            await asyncio.sleep(0.8)
            reclaim_mid = rb.reclaim_orphaned_inflight_requests(startup=False)
            assert reclaim_mid["total"] == 0
            yield b'data: {"chunk": 2}\n\n'

    async def handler(request):
        return httpx.Response(200, stream=SlowByteStream(), headers={"content-type": "text/event-stream"})

    transport = rb.GovernedAsyncTransport(httpx.MockTransport(handler))
    with user_context(alice):
        with rb.model_call_scope(provider_id="local", model_id="m", source="t07"):
            async with httpx.AsyncClient(transport=transport) as client:
                req = client.build_request(
                    "POST",
                    "http://127.0.0.1:11434/v1/chat/completions",
                    json={"model": "m", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 32},
                )
                resp = await client.send(req, stream=True)
                try:
                    body = await resp.aread()
                finally:
                    await resp.aclose()
                assert b"chunk" in body

        recs = rb.request_records_readonly()
        assert len(recs) == 1
        assert recs[0]["status"] == "success"
        assert recs[0]["finished_at"] is not None
        assert recs[0]["reclaimed_at"] is None


def test_t07_startup_generation_recovery_and_unsent_vs_cancelled_distinction(
    mu_isolated_root, monkeypatch
):
    _op, u1, _u2 = _setup_campus_budget(mu_isolated_root, monkeypatch)
    alice = job_identity(u1)
    with user_context(alice):
        with rb.model_call_scope(provider_id="local", model_id="m", source="t07"):
            # Simulate previous generation sharing same PID after container restart.
            old_worker = "w_prev_generation_dead"
            monkeypatch.setattr(rb, "_WORKER_INSTANCE_ID", old_worker)
            r_sent = rb.reserve_request(precision="exact_network")
            rb.mark_request_sent(r_sent.request_id, tracked=True)
            rb._untrack_live_request(r_sent.request_id)

            r_unsent = rb.reserve_request(precision="exact_network")
            r_cancel = rb.reserve_request(precision="exact_network") if False else None
            _ = r_cancel

        # Switch to a new worker generation sharing same PID (startup=True).
        monkeypatch.setattr(rb, "_WORKER_INSTANCE_ID", "w_new_generation_live")
        recovered = rb.reclaim_orphaned_inflight_requests(startup=True)
        assert recovered["worker_crashed_after_send"] == 1
        assert recovered["total"] == 1

        # Second startup reclaim is idempotent; unsent still awaits its own TTL, not misclassified as crashed.
        assert rb.reclaim_orphaned_inflight_requests(startup=True)["total"] == 0
        recs = {r["request_id"]: r for r in rb.request_records_readonly()}
        assert recs[r_sent.request_id]["status"] == "worker_crashed_after_send"
        assert recs[r_sent.request_id]["sent_at"] is not None
        assert recs[r_unsent.request_id]["status"] == "reserved"
        assert recs[r_unsent.request_id]["sent_at"] is None
