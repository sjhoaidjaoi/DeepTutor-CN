import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

from model_budget import BudgetDenied, BudgetedModelTransport, RequestBudget
from offline_runtime import isolated_env, project_node


BASE = "http://phase01-r1-model.invalid"
CHAT = "/v1/chat/completions"


@pytest.fixture
def model(tmp_path):
    requests = []

    def service(request):
        requests.append((request.url.path, request.headers["authorization"]))
        return httpx.Response(503 if request.extensions.get("test_fail") else 200)

    def client(**policy):
        budget = RequestBudget(tmp_path / "budget.sqlite3", **policy)
        transport = BudgetedModelTransport(budget, httpx.MockTransport(service), credential="fixture-request")
        return budget, transport

    return client, requests


@pytest.mark.parametrize("enabled,reason", [(False, "disabled"), (True, "exhausted")])
def test_default_and_zero_deny_at_transport(model, enabled, reason):
    make, requests = model
    policy = {"enabled": True} if enabled else {}
    budget, transport = make(**policy)
    with httpx.Client(base_url=BASE, transport=transport, trust_env=False) as client:
        with pytest.raises(BudgetDenied, match=reason):
            client.post(CHAT)
    assert requests == []
    assert [row["result"] for row in budget.records()] == [reason]


def test_concurrent_workers_share_cap(model):
    make, requests = model
    policy = {"enabled": True, "limits": {"llm": 4}}
    budget, _ = make(**policy)

    def attempt(_):
        _, transport = make(**policy)
        with httpx.Client(base_url=BASE, transport=transport, trust_env=False) as client:
            try:
                return client.post(CHAT).status_code
            except BudgetDenied:
                return 0

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(attempt, range(24)))
    assert results.count(200) == len(requests) == 4
    assert results.count(0) == 20
    assert sum(row["session_id"] is None and row["result"] == "reserved" for row in budget.records()) == 4


def test_background_retry_and_embedding_have_request_level_records(model):
    make, requests = model
    budget, transport = make(enabled=True, limits={"llm": 2, "embedding": 1})

    async def background_job():
        async with httpx.AsyncClient(base_url=BASE, transport=transport, trust_env=False) as client:
            first = await client.post(CHAT, extensions={"test_source": "background", "test_fail": True})
            assert first.status_code == 503
            assert (await client.post(CHAT, extensions={"test_source": "retry"})).status_code == 200
            with pytest.raises(BudgetDenied, match="exhausted"):
                await client.post(CHAT, extensions={"test_source": "retry"})
            assert (await client.post("/v1/embeddings")).status_code == 200
            for route in ("/v1/embeddings", "/v1/rerank", "/v1/other"):
                with pytest.raises(BudgetDenied, match="exhausted"):
                    await client.post(route)

    async def run():
        await asyncio.create_task(background_job())

    asyncio.run(run())
    assert [route for route, _ in requests] == [CHAT, CHAT, "/v1/embeddings"]
    reserved = [row for row in budget.records() if row["result"] == "reserved"]
    assert [(row["source"], row["kind"], row["session_id"]) for row in reserved] == [
        ("background", "llm", None), ("retry", "llm", None), ("foreground", "embedding", None),
    ]
    assert "fixture-request" not in repr(budget.records())


def test_transport_never_calls_unlisted_route_or_uses_injected_provider_key(model):
    make, requests = model
    _, transport = make(enabled=True, limits={"llm": 1})
    with httpx.Client(base_url=BASE, transport=transport, trust_env=False) as client:
        for url in ("http://127.0.0.1:3782" + CHAT, "/unknown"):
            with pytest.raises(BudgetDenied):
                client.post(url)
        client.post(CHAT, headers={"Authorization": "Bearer fake-injected-user-key"})
    assert requests == [(CHAT, "Bearer fixture-request")]


def test_clean_environment_does_not_read_or_change_parent_config(tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    parent.mkdir()
    config = parent / "providers.json"
    config.write_text('{"key":"fake-parent-secret"}', encoding="utf8")
    parent_values = dict(DEEPTUTOR_HOME=str(parent), OPENAI_API_KEY="fake-parent-key",
                         DASHSCOPE_API_KEY="fake-parent-key", HTTPS_PROXY="http://localhost:8001",
                         NODE_OPTIONS="--require untrusted.js", PYTHONPATH=str(parent))
    for key, value in parent_values.items():
        monkeypatch.setenv(key, value)
    root = tmp_path / "isolated"
    env = isolated_env(root, Path.cwd(), project_node())
    assert not (set(parent_values) - {"DEEPTUTOR_HOME", "PYTHONPATH"}) & env.keys()
    assert env["DEEPTUTOR_HOME"] == str(root / "runtime")
    assert not (root / "runtime" / "providers.json").exists()
    assert all(os.environ[key] == value for key, value in parent_values.items())
    assert config.read_text(encoding="utf8") == '{"key":"fake-parent-secret"}'
    result = subprocess.run([sys.executable, "-c", (
        "import os, socket; assert 'OPENAI_API_KEY' not in os.environ; "
        "s = socket.socket(); s.connect(('127.0.0.1', 8001))"
    )], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert "OFFLINE regression denied network destination" in result.stderr
