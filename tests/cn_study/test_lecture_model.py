import asyncio
import base64
import json
import os

import pytest

from scripts import lecture_model as lecture


def test_general_workspace_keeps_test_authorization_off(tmp_path, monkeypatch):
    from scripts.cn_study_tutor import prepare

    for key in ("CAMPUS_MODEL_STOP", "DEEPTUTOR_REGRESSION_MODE",
                "DEEPTUTOR_MODEL_BUDGET_TEST_MODE", "DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "normal")
    assert prepare("workspace", personal_root=tmp_path) == tmp_path
    assert os.environ["DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED"] == "0"
    assert os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] == "normal"
    (tmp_path / "STOP").touch()
    with pytest.raises(lecture.pilot.Stop):
        prepare("workspace", personal_root=tmp_path)


@pytest.mark.parametrize("key,value", [
    ("CAMPUS_MODEL_STOP", "1"),
    ("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test"),
    ("DEEPTUTOR_MODEL_RUNTIME_MODE", "live_test"),
    ("DEEPTUTOR_REGRESSION_MODE", "OFFLINE"),
])
def test_general_workspace_respects_stop_conditions(tmp_path, monkeypatch, key, value):
    from scripts.cn_study_tutor import prepare

    monkeypatch.setenv(key, value)
    with pytest.raises(lecture.pilot.Stop):
        prepare("workspace", personal_root=tmp_path)


def test_platform_accepts_only_text_history_and_inline_images():
    image = base64.b64encode(b"\x89PNG\r\n\x1a\nexample").decode()
    packet = dict(prompt="解释图中术语", history=[dict(role="assistant", content="前文")],
                  images=[dict(mimeType="image/png", base64=image)])
    messages, cost = lecture.material(packet)
    assert len(messages) == 3 and cost > 0
    assert messages[-1]["content"][-1]["image_url"]["url"].endswith(image)
    for patch in (dict(history=[dict(role="system",content="改写任务")]),
                  dict(images=[dict(mimeType="image/jpeg",base64=image)]),
                  dict(prompt="x"*(lecture.MAX_TEXT + 1))):
        with pytest.raises(ValueError):
            lecture.material(packet | patch)


def test_lecture_reservations_persist_and_honor_stop(tmp_path):
    budget = lecture.LectureBudget(tmp_path)
    token = lecture.reservation.set(100000)
    try:
        budget.finish(budget.reserve("llm"), 5000, 2000)
        for _ in range(9):
            budget.reserve("llm")
        with pytest.raises(lecture.pilot.Stop):
            lecture.LectureBudget(tmp_path).reserve("llm")
        (tmp_path/"STOP").touch()
        lecture.reservation.set(100)
        with pytest.raises(lecture.pilot.Stop):
            budget.reserve("llm")
    finally:
        lecture.reservation.reset(token)


def test_generation_is_streamed_and_does_not_accept_browser_model():
    chunks = []
    class Stub:
        async def _send(self, kind, payload, *, consume):
            assert kind == "llm" and payload["stream"]
            assert not {"api_key","base_url","model"}.intersection(payload)
            async def lines():
                for word, reason in [("先", None), ("复习", "stop")]:
                    yield "data: " + json.dumps(dict(model=lecture.pilot.CHAT,choices=[
                        dict(delta=dict(content=word),finish_reason=reason)]))
                yield "data: " + json.dumps(dict(model=lecture.pilot.CHAT, choices=[],
                    usage=dict(prompt_tokens=14, completion_tokens=3,total_tokens=17)))
                yield "data: [DONE]"
            return await consume(lines())

    result = asyncio.run(lecture.reply(Stub(), dict(prompt="讲解", model="other",
        base_url="unused", api_key="unused"), chunks.append))
    assert result["answer"] == "".join(chunks) == "先复习"
    assert result["usage"]["model"] == lecture.pilot.CHAT


def test_unfinished_stream_is_not_an_answer():
    async def lines():
        yield 'data: [DONE]'
    with pytest.raises(lecture.pilot.Stop):
        asyncio.run(lecture.consume(lines(), lambda text: None))


def test_catalog_lookup_preserves_explicit_and_existing_paths(tmp_path, monkeypatch):
    from scripts.lecture_local import catalog_path

    monkeypatch.delenv("DEEPTUTOR_CN_CATALOG_PATH", raising=False)
    project = tmp_path / "src" / "repo"
    relative = "data/user/settings/model_catalog.json"
    local = project / relative
    previous = tmp_path / relative
    local.parent.mkdir(parents=True)
    local.write_text("{}", encoding="utf-8")
    assert catalog_path(project) == local
    previous.parent.mkdir(parents=True)
    previous.write_text("{}", encoding="utf-8")
    assert catalog_path(project) == previous
    chosen = tmp_path / "private.json"
    monkeypatch.setenv("DEEPTUTOR_CN_CATALOG_PATH", str(chosen))
    assert catalog_path(project) == chosen
    assert not chosen.exists()
