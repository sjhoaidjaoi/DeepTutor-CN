"""A new turn must carry text, an attachment, or structured note generation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from deeptutor.core.turn_request import TurnRequest


@pytest.mark.parametrize("content", ["", "   ", "\n", "\r\n\t"])
def test_blank_new_turn_without_payload_is_rejected(content: str) -> None:
    with pytest.raises(ValidationError, match="message text or an attachment"):
        TurnRequest(content=content)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"content": None},
    ],
)
def test_missing_or_null_content_is_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TurnRequest.model_validate(payload)


@pytest.mark.parametrize("content", ["请解释进程", "Explain a process"])
def test_normal_text_remains_valid(content: str) -> None:
    assert TurnRequest(content=content).content == content


def test_blank_prompt_with_attachment_remains_valid() -> None:
    request = TurnRequest(
        content=" \n ",
        attachments=[
            {
                "type": "file",
                "url": "/files/attachments/session/file/notes.pdf",
                "filename": "notes.pdf",
                "mime_type": "application/pdf",
            }
        ],
    )
    assert request.attachments[0].filename == "notes.pdf"


@pytest.mark.parametrize("attachment", [
    {"type": "file"},
    {"type": "file", "url": " \t", "base64": "\n", "id": "fixture"},
    {"type": "image", "filename": "empty.png"},
    {"type": " ", "url": "/files/attachments/example"},
])
def test_attachment_without_usable_descriptor_does_not_bypass_empty_check(attachment) -> None:
    with pytest.raises(ValidationError, match="message text or an attachment"):
        TurnRequest.model_validate({"content": "", "attachments": [attachment]})


@pytest.mark.parametrize("attachment", [
    {"type": "image", "base64": "ZmFrZQ=="},
    {"type": "file", "id": "fixture-file", "filename": "notes.pdf"},
])
def test_blank_prompt_accepts_inline_or_stored_attachment(attachment) -> None:
    assert TurnRequest.model_validate({"content": "", "attachments": [attachment]}).attachments


def test_blank_prompt_for_structured_note_generation_remains_valid() -> None:
    request = TurnRequest(
        content="",
        note_document_id="0123456789ab",
        note_generation={"block_id": "timeline-learning", "kind": "timeline"},
    )
    assert request.note_generation is not None
    assert request.note_generation.block_id == "timeline-learning"


def test_regeneration_request_remains_valid() -> None:
    request = TurnRequest(content="", regenerate=True)
    assert request.regenerate is True
