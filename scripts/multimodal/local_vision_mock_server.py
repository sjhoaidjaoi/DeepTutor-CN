"""Local 127.0.0.1 OpenAI-compatible vision mock server (Phase 02.8).

A synthetic protocol fixture used to observe the real HTTP shape of
multimodal chat-completion requests: message structure, image parts, data-URL
decoding, streaming SSE framing, tool schemas, and failure behaviour.

Guarantees:
- Binds only to ``127.0.0.1``; port ``0`` asks the OS for a free port.
- Implements ``GET /v1/models``, ``POST /v1/chat/completions`` (JSON and SSE),
  and ``GET /__records`` with per-request structured summaries.
- Never stores raw request bodies or full base64 payloads; only MIME type,
  decoded byte length, and a 12-char SHA-256 prefix per image.
- Returns fixed, clearly-marked text. This is *not* a vision model.
"""

from __future__ import annotations

import base64
import binascii
import copy
from datetime import datetime, timezone
import hashlib
import json
import socket
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__all__ = [
    "DEFAULT_TEXT_TEMPLATE",
    "LocalVisionMockServer",
    "mock_reply_text",
]

DEFAULT_TEXT_TEMPLATE = (
    "[LOCAL-VISION-MOCK] 已收到 {count} 张图片（协议测试，不代表真实识别结果）"
)

_LISTED_MODELS = (
    "local-vision-mock",
    "text-only-mock",
    "fail-500-mock",
    "stream-break-mock",
)


def mock_reply_text(image_count: int) -> str:
    """The fixed reply for a request carrying *image_count* images."""
    return DEFAULT_TEXT_TEMPLATE.format(count=int(image_count))


def _describe_image_url(url: str) -> dict[str, Any]:
    """Summarise one image URL without keeping the payload itself."""
    if not isinstance(url, str) or not url:
        return {"source": "empty", "mime": "", "decoded_bytes": 0, "sha256_12": ""}
    if not url.startswith("data:"):
        # Remote URLs are never fetched by this fixture; record the shape only.
        return {"source": "remote_url", "mime": "", "decoded_bytes": 0, "sha256_12": ""}

    header, _, payload = url.partition(",")
    mime = header[len("data:") :].split(";", 1)[0].strip() or "application/octet-stream"
    try:
        raw = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError):
        raw = b""
    return {
        "source": "data_url",
        "mime": mime,
        "decoded_bytes": len(raw),
        "sha256_12": hashlib.sha256(raw).hexdigest()[:12],
    }


def _summarise_request(body: dict[str, Any], headers: Any, request_index: int) -> dict[str, Any]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        messages = []

    image_parts: list[dict[str, Any]] = []
    text_part_count = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            text_part_count += 1
            continue
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "text":
                text_part_count += 1
            elif ptype == "image_url":
                image_url = part.get("image_url")
                if isinstance(image_url, dict):
                    url = image_url.get("url") or ""
                else:
                    url = image_url if isinstance(image_url, str) else ""
                image_parts.append(_describe_image_url(str(url)))

    tools = body.get("tools")
    functions = body.get("functions")
    return {
        "request_index": int(request_index),
        "model": str(body.get("model") or ""),
        "stream": bool(body.get("stream", False)),
        "message_count": len(messages),
        "image_part_count": len(image_parts),
        "images": image_parts,
        "text_part_count": text_part_count,
        "has_tool_schema": bool(tools) or bool(functions),
        "authorization_present": headers.get("Authorization") is not None,
        "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


class _MockHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], app: "LocalVisionMockServer") -> None:
        self.mock_app = app
        super().__init__(address, _MockRequestHandler)


class _MockRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LocalVisionMock/1.0"

    # ------------------------------------------------------------------ utils
    @property
    def app(self) -> "LocalVisionMockServer":
        return self.server.mock_app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep test output clean; this fixture intentionally logs nothing.
        return

    def _send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(raw)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    # -------------------------------------------------------------------- GET
    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/v1/models":
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": model,
                            "object": "model",
                            "created": 0,
                            "owned_by": "local-vision-mock",
                        }
                        for model in _LISTED_MODELS
                    ],
                },
            )
            return
        if path == "/__records":
            self._send_json(200, self.app.records())
            return
        self._send_json(404, {"error": {"message": "Not Found", "type": "not_found_error"}})

    # ------------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path != "/v1/chat/completions":
            self._send_json(404, {"error": {"message": "Not Found", "type": "not_found_error"}})
            return

        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        raw_body = self.rfile.read(length) if length > 0 else b""
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                400,
                {
                    "error": {
                        "message": "Request body is not valid JSON.",
                        "type": "invalid_request_error",
                        "param": None,
                        "code": "invalid_json",
                    }
                },
            )
            return
        if not isinstance(body, dict):
            body = {}

        request_index = self.app.next_request_index()
        summary = _summarise_request(body, self.headers, request_index)
        model = summary["model"]

        # --- Behaviour controls keyed by model name ---------------------------
        if "text-only" in model and summary["image_part_count"] > 0:
            self.app.record(summary, response_status=400, stream_aborted=False)
            self._send_json(
                400,
                {
                    "error": {
                        "message": (
                            f"Model '{model}' does not support image input; "
                            "remove image_url content parts."
                        ),
                        "type": "invalid_request_error",
                        "param": "messages",
                        "code": "unsupported_image_input",
                    }
                },
            )
            return

        if "fail-500" in model:
            self.app.record(summary, response_status=500, stream_aborted=False)
            self._send_json(
                500,
                {
                    "error": {
                        "message": "Synthetic local 500 for protocol testing.",
                        "type": "server_error",
                        "param": None,
                        "code": "synthetic_internal_error",
                    }
                },
            )
            return

        reply = mock_reply_text(summary["image_part_count"])

        if summary["stream"]:
            self._stream_reply(summary, reply, request_index)
            return

        self.app.record(summary, response_status=200, stream_aborted=False)
        self._send_json(
            200,
            {
                "id": f"chatcmpl-local-{request_index}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model or "local-vision-mock",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": summary["text_part_count"] * 8
                    + summary["image_part_count"] * 16,
                    "completion_tokens": 24,
                    "total_tokens": summary["text_part_count"] * 8
                    + summary["image_part_count"] * 16
                    + 24,
                },
            },
        )

    # --------------------------------------------------------------- streaming
    def _stream_reply(
        self, summary: dict[str, Any], reply: str, request_index: int
    ) -> None:
        model = summary["model"] or "local-vision-mock"
        breaking = "stream-break" in model

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def _write_chunk(payload: str) -> None:
            raw = payload.encode("utf-8")
            frame = f"{len(raw):x}\r\n".encode("ascii") + raw + b"\r\n"
            self.wfile.write(frame)
            self.wfile.flush()

        def _write_event(obj: Any) -> None:
            text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
            _write_chunk(f"data: {text}\n\n")

        pieces = self._split_text(reply)
        sent = 0
        try:
            for piece in pieces:
                if breaking and sent >= 2:
                    break
                _write_event(
                    {
                        "id": f"chatcmpl-local-{request_index}",
                        "object": "chat.completion.chunk",
                        "created": int(time.time()),
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": piece},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
                sent += 1

            if breaking:
                # Abort mid-body: no final chunk and no terminating zero chunk.
                self.app.record(summary, response_status=200, stream_aborted=True)
                try:
                    self.connection.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                return

            _write_event(
                {
                    "id": f"chatcmpl-local-{request_index}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
            )
            _write_event("[DONE]")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            self.app.record(summary, response_status=200, stream_aborted=False)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.app.record(summary, response_status=200, stream_aborted=True)
            self.close_connection = True

    @staticmethod
    def _split_text(text: str, parts: int = 3) -> list[str]:
        if not text:
            return [""]
        size = max(1, (len(text) + parts - 1) // parts)
        return [text[i : i + size] for i in range(0, len(text), size)]


class LocalVisionMockServer:
    """Thread-based mock HTTP server bound to ``127.0.0.1`` only."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("LocalVisionMockServer only binds to loopback (127.0.0.1)")
        self.host = host
        self.port = int(port)
        self._httpd: _MockHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._records: list[dict[str, Any]] = []
        self._request_seq = 0

    # --------------------------------------------------------------- lifecycle
    def start(self) -> "LocalVisionMockServer":
        if self._httpd is not None:
            return self
        httpd = _MockHTTPServer(("127.0.0.1", self.port), self)
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._thread = threading.Thread(
            target=httpd.serve_forever,
            name="local-vision-mock",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=5.0)

    def __enter__(self) -> "LocalVisionMockServer":
        return self.start()

    def __exit__(self, *exc_info: Any) -> None:
        self.stop()

    # ------------------------------------------------------------------ access
    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def http_base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def next_request_index(self) -> int:
        with self._lock:
            self._request_seq += 1
            return self._request_seq

    def record(
        self,
        summary: dict[str, Any],
        *,
        response_status: int,
        stream_aborted: bool,
    ) -> None:
        entry = dict(summary)
        entry["response_status"] = int(response_status)
        entry["stream_aborted"] = bool(stream_aborted)
        with self._lock:
            self._records.append(entry)

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._records)

    def clear_records(self) -> None:
        with self._lock:
            self._records.clear()
            self._request_seq = 0
