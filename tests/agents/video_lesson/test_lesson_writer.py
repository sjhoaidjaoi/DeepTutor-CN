"""Parsing the lesson writer's reply into meta and code."""

from __future__ import annotations

import pytest

from deeptutor.agents.video_lesson.lesson_writer import LessonWriterAgent, parse_draft
from deeptutor.core.context import Attachment

REPLY = """```json
{"title": "Golden ratio", "summary": "Cobweb first, then the proof."}
```
```tsx
export const LESSON = {durationInFrames: 300, fps: 30, width: 1920, height: 1080};
export const Lesson = () => null;
```"""


def test_parse_draft_reads_meta_and_code() -> None:
    draft = parse_draft(REPLY)
    assert draft.title == "Golden ratio"
    assert draft.summary == "Cobweb first, then the proof."
    assert draft.code.startswith("export const LESSON")


def test_parse_draft_keeps_the_longest_code_block() -> None:
    reply = "```tsx\nconst a = 1;\n```\n" + REPLY
    assert "durationInFrames" in parse_draft(reply).code


@pytest.mark.parametrize("reply", ["no code at all", "```json\n{not json}\n```"])
def test_parse_draft_without_code_is_unusable(reply: str) -> None:
    draft = parse_draft(reply)
    assert draft.code == ""
    assert draft.title == ""


def test_writer_agent_starts_a_conversation_with_the_kit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "deeptutor.agents.base_agent.get_agent_params",
        lambda _: {"temperature": 0.7, "max_tokens": 16000},
    )
    agent = LessonWriterAgent(api_key="test", base_url="http://localhost", language="en")
    agent.start(user_input="Explain a cobweb plot", history="")
    system, user = agent._messages
    assert "export const Stage" in system["content"]
    assert "Explain a cobweb plot" in user["content"]


@pytest.mark.parametrize("language", ["en", "zh"])
def test_writer_instructs_fixed_scene_contract(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    monkeypatch.setattr(
        "deeptutor.agents.base_agent.get_agent_params",
        lambda _: {"temperature": 0.7, "max_tokens": 16000},
    )
    agent = LessonWriterAgent(api_key="test", base_url="http://localhost", language=language)
    agent.start(user_input="Question", history="")
    prompt = agent._messages[0]["content"]
    assert 'sceneContract: "fixed-v1"' in prompt
    assert "export const VIDEO_LESSON_SCENES: Scene[]" in prompt
    assert "lessonLength(VIDEO_LESSON_SCENES)" in prompt


def test_parse_draft_reads_the_narration() -> None:
    reply = (
        '```json\n{"title": "t", "narration": [{"id": "s1", "text": "第一句。"}, {"id": "", "text": "x"}]}\n```\n'
        "```tsx\nexport const Lesson = () => null;\n```"
    )
    draft = parse_draft(reply)
    assert [(n.id, n.text) for n in draft.narration] == [("s1", "第一句。")]


@pytest.mark.asyncio
async def test_writer_keeps_images_on_the_original_message_during_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Real (tiny) PNG: image parts are sanitized before they reach a provider,
    # so placeholder base64 is no longer accepted by the multimodal layer.
    import base64 as _base64
    import io as _io

    from PIL import Image as _Image

    _buffer = _io.BytesIO()
    _Image.new("RGB", (16, 16), "white").save(_buffer, format="PNG")
    image_data = _base64.b64encode(_buffer.getvalue()).decode("ascii")
    attachment = Attachment(type="image", base64=image_data, mime_type="image/png")
    requests = []

    async def stream_reply(self, *, messages, **kwargs):
        requests.append(messages)
        yield REPLY

    monkeypatch.setattr(
        "deeptutor.agents.base_agent.get_agent_params",
        lambda _: {"temperature": 0.7, "max_tokens": 16000},
    )
    monkeypatch.setattr(LessonWriterAgent, "stream_llm", stream_reply)
    monkeypatch.setattr(LessonWriterAgent, "get_model", lambda self: "test-model")
    writer = LessonWriterAgent(api_key="test", base_url="http://localhost", language="en")
    writer.binding = "openai"
    repair = LessonWriterAgent(api_key="test", base_url="http://localhost", language="en")
    repair.binding = "anthropic"
    writer.start(user_input="Explain the image", history="", attachments=[attachment])
    repair.share_conversation(writer)

    await writer.write(attempt=1)
    writer.add_feedback(previous=REPLY, stage="layout", errors=["Overlap"])
    await repair.write(attempt=2)

    first_request, repair_request = requests
    # The image part is now the sanitized processed copy, never the raw upload.
    first_part = first_request[1]["content"][1]
    assert first_part["type"] == "image_url"
    assert first_part["image_url"]["url"].startswith("data:image/png;base64,")
    assert first_part["image_url"]["url"] != f"data:image/png;base64,{image_data}"

    repair_part = repair_request[1]["content"][1]
    assert repair_part["type"] == "image"
    assert repair_part["source"]["type"] == "base64"
    assert repair_part["source"]["media_type"] == "image/png"
    assert repair_part["source"]["data"] != image_data
    assert isinstance(repair_request[-1]["content"], str)
    assert "Overlap" in repair_request[-1]["content"]
    assert isinstance(writer._messages[1]["content"], str)
