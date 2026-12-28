import asyncio
import json
import os

import pytest

from scripts import cn_study_ark as ark
from scripts.defense_local import Budget


@pytest.mark.skipif(os.name == "nt", reason="Windows uses its user environment")
def test_isolated_worker_catalog(tmp_path, monkeypatch):
    for name in (*ark.VARS, "DEEPTUTOR_CN_SINGLE_MODEL"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "catalog.json"
    monkeypatch.setenv("DEEPTUTOR_CN_CATALOG_PATH", str(path))
    assert ark.connection() is None
    settings = dict(zip(ark.VARS, ("x" * 24, ark.DOUBAO, ark.DEEPSEEK)))
    path.write_text(json.dumps({"local_ark": settings}))
    assert ark.connection().models == (ark.DOUBAO, ark.DEEPSEEK)
    monkeypatch.setenv("ARK_API_KEY", "y" * 24)
    assert ark.connection() is None  # Never combine credentials from two sources.
    monkeypatch.setenv("ARK_MODEL_ID", ark.DOUBAO)
    assert ark.connection().models == (ark.DOUBAO,)
    monkeypatch.setenv("DEEPTUTOR_CN_SINGLE_MODEL", "1")
    assert ark.connection() is None


def test_ark_configuration(monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_CN_SINGLE_MODEL", raising=False)
    values = dict(ARK_API_KEY="z"*24, ARK_MODEL_ID=ark.DOUBAO, ARK_DEEPSEEK_MODEL_ID="other")
    monkeypatch.setattr(ark, "_values", lambda: values)
    assert ark.connection().models == (ark.DOUBAO,)
    assert values["ARK_API_KEY"] not in repr(ark.connection())
    values["ARK_DEEPSEEK_MODEL_ID"] = ark.DEEPSEEK
    assert ark.connection().models == (ark.DOUBAO, ark.DEEPSEEK)
    monkeypatch.setenv("DEEPTUTOR_CN_SINGLE_MODEL", "1")
    assert ark.connection() is None
    monkeypatch.delenv("DEEPTUTOR_CN_SINGLE_MODEL")
    values["ARK_API_KEY"] = "****"
    assert ark.connection() is None


@pytest.mark.parametrize("issue", ["", "model", "length", "usage", "network", "empty"])
def test_ark_decode(issue):
    async def stream():
        yield ": heartbeat"
        for text in ("甲", "乙"):
            yield "data: "+json.dumps(dict(model=ark.DEEPSEEK if issue=="model" else ark.DOUBAO,
                choices=[dict(delta=dict(content="" if issue=="empty" else text, reasoning_content="隐藏"))]))
        yield "data: "+json.dumps(dict(model=ark.DOUBAO,
            choices=[dict(delta={}, finish_reason="length" if issue=="length" else "stop")]))
        if issue != "usage":
            yield "data: "+json.dumps(dict(model=ark.DOUBAO, choices=[], usage=dict(total_tokens=8)))
        if issue != "network":
            yield "data: [DONE]"

    parts = []
    if issue:
        with pytest.raises(ark.pilot.Stop):
            asyncio.run(ark.decode(stream(), ark.DOUBAO, parts.append))
    else:
        assert asyncio.run(ark.decode(stream(), ark.DOUBAO, parts.append)) == ("甲乙", {"total_tokens":8})
        assert parts == ["甲","乙"]


def test_ark_reservations(tmp_path):
    meter = Budget(tmp_path / "round")
    a = meter.reserve("llm", ark.DOUBAO)
    meter.reserve("llm", ark.DEEPSEEK)
    meter.reserve("llm")
    assert meter.summary()["reserved_micro"] == 59000
    with pytest.raises(ark.pilot.Stop):
        meter.finish_ark(a, ark.DEEPSEEK, 25, 10)
    meter.finish_ark(a, ark.DOUBAO, 25, 10)
    assert meter.summary()["settled_list_price_micro"] == 225
    assert meter.summary()["pending"] == 2
    with pytest.raises(ark.pilot.Stop):
        meter.finish_ark(a, ark.DOUBAO, 25, 10)
    with pytest.raises(ark.pilot.Stop):
        meter.reserve("llm", "custom")
    for _ in range(34):
        meter.reserve("llm", ark.DOUBAO)
    with pytest.raises(ark.pilot.Stop):
        meter.reserve("llm", ark.DOUBAO)
    (meter.root / "STOP").touch()
    with pytest.raises(ark.pilot.Stop):
        meter.reserve("llm")


@pytest.mark.parametrize("status", [401, 403, 408, 429, 503, "timeout", "disconnect", 200])
def test_ark_transport_no_hidden_retries(tmp_path, monkeypatch, status):
    from contextlib import contextmanager
    from types import SimpleNamespace

    import httpx

    from deeptutor.services.cn_study.home_chat import TemporaryFailure
    from deeptutor.services.llm import request_budget as rb, usage_ledger

    owner = SimpleNamespace(ark=ark.Connection("z"*24, (ark.DOUBAO,)), priced_date=ark.pilot.current_day(),
                            check_budget=lambda _: None, budget=Budget(tmp_path), source="test")
    seen, settled = [], []

    @contextmanager
    def scope(**params):
        assert params["provider_id"] == "volcengine"
        assert params["model_id"] == ark.DOUBAO
        yield SimpleNamespace(sent_request_ids=["mock"])

    def handle(request):
        seen.append(request.url)
        assert str(request.url) == ark.URL
        body = json.loads(request.content)
        assert body["stream"] and body["model"] == ark.DOUBAO and body["thinking"]["type"] == "disabled"
        if status == "timeout":
            raise httpx.ReadTimeout("offline test")
        if status == "disconnect":
            raise httpx.ConnectError("offline test")
        events = [dict(model=ark.DOUBAO, choices=[dict(delta=dict(content="ok"), finish_reason="stop")]),
                  dict(model=ark.DOUBAO, choices=[], usage=dict(prompt_tokens=31, completion_tokens=2,
                                                               total_tokens=33))]
        return httpx.Response(status, text="".join("data: "+json.dumps(x)+"\n\n" for x in events)
                              + "data: [DONE]\n\n")

    monkeypatch.setattr(rb, "live_test_authorized", lambda: True)
    monkeypatch.setattr(rb, "model_call_scope", scope)
    monkeypatch.setattr(rb, "governed_async_client",
                        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(rb, "settle_usage", lambda _, item: settled.append(item))
    monkeypatch.setattr(rb, "budget_path", lambda: tmp_path)
    monkeypatch.setattr(usage_ledger, "record_call", lambda *args, **kwargs: None)
    parts = []
    result = ark.reply(owner, ark.DOUBAO, [dict(role="user", content="hi")], parts.append)
    if status == 200:
        assert asyncio.run(result) == "ok" and parts == ["ok"]
        assert settled[0]["total_tokens"] == 33
        assert owner.budget.summary()["settled_list_price_micro"] == 123
    else:
        with pytest.raises(ark.pilot.Stop if status in (401,403) else TemporaryFailure):
            asyncio.run(result)
        assert not settled and not parts
        assert owner.budget.summary()["pending"] == 1
    assert len(seen) == 1
