from __future__ import annotations

import asyncio
import base64
import logging
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.agents.question import mimic_source
from deeptutor.api.routers import auth as auth_router
from deeptutor.api.routers import question as question_router
from deeptutor.multi_user.campus import origin
from deeptutor.multi_user.paths import user_context
from deeptutor.services import auth as auth_service
from deeptutor.services.path_service import get_path_service
from tests.multi_user.test_r2_documents import students  # noqa: F401


def _make_ws_app() -> FastAPI:
    app = FastAPI()
    app.include_router(question_router.ws_router, prefix="/ws/questions")
    return app


def _enable_auth(monkeypatch):
    monkeypatch.setenv("CAMPUS_ORIGIN", "https://campus.test")
    monkeypatch.setattr(auth_service, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_service, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_router, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", "test-secret-material-64-bytes-0123456789abcdef0123456789abcdef")


def _token_for(actor) -> str:
    return auth_service.create_token(
        actor.username,
        actor.role,
        actor.id,
        generation=actor.generation,
    )


def test_mimic_parsed_mode_rejected_in_campus_without_reading_or_writing(
    students, tmp_path, monkeypatch
):
    _enable_auth(monkeypatch)
    secret_dir = tmp_path / "other_user_secret"
    secret_dir.mkdir(parents=True)
    secret_file = secret_dir / "exam_questions.json"
    secret_file.write_text('{"questions": [{"question_text": "SECRET"}]}', encoding="utf-8")

    called = False

    async def fail_mimic(**kwargs):
        nonlocal called
        called = True
        return {"success": True}

    monkeypatch.setattr(question_router, "mimic_exam_questions", fail_mimic)

    alice = students[0]
    token = _token_for(alice)
    app = _make_ws_app()

    with TestClient(app) as client:
        for bad_path in (str(secret_dir), "../other_user_secret", str(tmp_path)):
            with client.websocket_connect(
                "/ws/questions/mimic",
                headers={"Cookie": f"dt_token={token}", "Origin": origin()},
            ) as ws:
                ws.send_json({"mode": "parsed", "paper_path": bad_path, "kb_name": "kb"})
                init_msg = ws.receive_json()
                assert init_msg["type"] == "status"
                err_msg = ws.receive_json()
                assert err_msg["type"] == "error"
                assert "disabled in campus mode" in err_msg["content"].lower()
    assert called is False


def test_mimic_source_direct_call_rejects_parsed_and_external_paths(students, tmp_path):
    alice = students[0]
    with user_context(alice):
        with pytest.raises(PermissionError, match="disabled in campus mode"):
            mimic_source._parse_sync(
                tmp_path,
                max_questions=2,
                paper_mode="parsed",
                output_base=tmp_path,
            )
        with pytest.raises(PermissionError, match="Unauthorized output directory"):
            mimic_source._parse_sync(
                tmp_path / "exam.pdf",
                max_questions=2,
                paper_mode="upload",
                output_base=tmp_path,
            )


def test_mimic_concurrent_upload_isolates_logs_files_and_preserves_sys_stdout(
    students, monkeypatch, caplog
):
    _enable_auth(monkeypatch)
    alice, bob = students[0], students[1]
    caplog.set_level(logging.INFO)
    alice_token = _token_for(alice)
    bob_token = _token_for(bob)

    recorded_calls: list[dict] = []
    stdout_before = sys.stdout

    async def fake_mimic_exam_questions(
        *, pdf_path=None, paper_dir=None, kb_name="", output_dir="", max_questions=None, ws_callback=None
    ):
        assert sys.stdout is stdout_before, "Global sys.stdout must not be replaced"
        tag = "ALICE_TAG" if alice.id in str(output_dir) else "BOB_TAG"
        # Background print must NOT be captured into either user's WS log stream.
        print(f"GLOBAL_STDOUT_SECRET_{tag}")
        logging.getLogger("deeptutor.test.mimic").info(f"TASK_LOG_{tag}")
        recorded_calls.append({"pdf_path": pdf_path, "output_dir": output_dir, "tag": tag})
        if ws_callback:
            await ws_callback("progress", {"content": f"progress-{tag}"})
        return {
            "success": True,
            "total_reference_questions": 1,
            "generated_questions": [{"id": "1"}],
            "failed_questions": [],
        }

    monkeypatch.setattr(question_router, "mimic_exam_questions", fake_mimic_exam_questions)

    pdf_payload = base64.b64encode(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n").decode()
    app = _make_ws_app()

    with TestClient(app) as client:
        with (
            client.websocket_connect(
                "/ws/questions/mimic",
                headers={"Cookie": f"dt_token={alice_token}", "Origin": origin()},
            ) as ws_a,
            client.websocket_connect(
                "/ws/questions/mimic",
                headers={"Cookie": f"dt_token={bob_token}", "Origin": origin()},
            ) as ws_b,
        ):
            ws_a.send_json(
                {
                    "mode": "upload",
                    "pdf_data": pdf_payload,
                    "pdf_name": "alice_exam.pdf",
                    "kb_name": "kb_a",
                }
            )
            ws_b.send_json(
                {
                    "mode": "upload",
                    "pdf_data": pdf_payload,
                    "pdf_name": "bob_exam.pdf",
                    "kb_name": "kb_b",
                }
            )

            msgs_a = []
            while True:
                m = ws_a.receive_json()
                msgs_a.append(m)
                if m.get("type") in {"complete", "error"}:
                    break

            msgs_b = []
            while True:
                m = ws_b.receive_json()
                msgs_b.append(m)
                if m.get("type") in {"complete", "error"}:
                    break

    assert sys.stdout is stdout_before
    for messages, tag in ((msgs_a, "ALICE_TAG"), (msgs_b, "BOB_TAG")):
        assert [m["content"] for m in messages if m["type"] == "progress"] == [f"progress-{tag}"]
        assert any(m["type"] == "process_log" and f"TASK_LOG_{tag}" in str(m) for m in messages)
    assert msgs_a[-1]["type"] == "complete"
    assert msgs_b[-1]["type"] == "complete"

    text_a = "\n".join(str(m) for m in msgs_a)
    text_b = "\n".join(str(m) for m in msgs_b)
    assert "GLOBAL_STDOUT_SECRET" not in text_a
    assert "GLOBAL_STDOUT_SECRET" not in text_b
    assert "BOB_TAG" not in text_a
    assert "ALICE_TAG" not in text_b
    assert "TASK_LOG_ALICE_TAG" in text_a
    assert "TASK_LOG_BOB_TAG" in text_b

    with user_context(alice):
        alice_dir = get_path_service().get_question_dir() / "mimic_papers"
        assert list(alice_dir.rglob("alice_exam.pdf"))
        assert not list(alice_dir.rglob("bob_exam.pdf"))
    with user_context(bob):
        bob_dir = get_path_service().get_question_dir() / "mimic_papers"
        assert list(bob_dir.rglob("bob_exam.pdf"))
        assert not list(bob_dir.rglob("alice_exam.pdf"))
