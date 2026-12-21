"""No credentials or network. Check admission, metering and incomplete responses."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from scripts import defense_local as app


def test_credential_ignores_unknown_address(tmp_path,monkeypatch):
    f=tmp_path/"test.json"
    monkeypatch.setenv("DEEPTUTOR_CN_CATALOG_PATH",str(f))
    for url in ("https://example.org",app.BASE+".example.org",app.BASE):
        f.write_text(json.dumps(dict(connections=[dict(base_url=url,api_key="sk-test-local")])))
        with pytest.raises(app.pilot.Stop):
            app.credential()


def test_session_budget_holds_incomplete_calls_and_restarts(tmp_path):
    b=app.Budget(tmp_path)
    def attempt(_):
        try:
            return b.reserve("llm")
        except app.pilot.Stop:
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(attempt,range(45)))
    assert len(set(rows)-{None})==40
    b.finish(next(i for i in rows if i),100,10)
    b=app.Budget(tmp_path)
    assert b.summary()["pending"]==39
    with pytest.raises(app.pilot.Stop):
        b.reserve("llm")
    b.reserve("embedding")
    (tmp_path/"STOP").touch()
    with pytest.raises(app.pilot.Stop):
        b.reserve("embedding")


def test_no_model_on_stop_or_offline(tmp_path,monkeypatch):
    monkeypatch.setattr(app,"credential",lambda: "sk-test-local")
    monkeypatch.setenv("CAMPUS_MODEL_STOP","1")
    with pytest.raises(app.pilot.Stop):
        app.configure(tmp_path)
    monkeypatch.setenv("CAMPUS_MODEL_STOP","0")
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE","offline_test")
    with pytest.raises(app.pilot.Stop):
        app.configure(tmp_path)


def test_feedback_marks_truncation_and_rejects_other_failures(tmp_path, monkeypatch):
    c=app.Client(tmp_path,"sk-test-local")
    reason="length"
    async def fake(kind,body):
        assert kind=="llm" and body["max_tokens"]<=1000
        return dict(choices=[dict(finish_reason=reason,message=dict(content="局部反馈"))])
    monkeypatch.setattr(c,"_send",fake)
    assert "未完整" in asyncio.run(c.assist("exams","自编翻译"))
    reason="stop"
    assert asyncio.run(c.assist("contests","赛前准备"))=="局部反馈"
    reason="content_filter"
    with pytest.raises(ValueError):
        asyncio.run(c.assist("exams","自编写作"))
