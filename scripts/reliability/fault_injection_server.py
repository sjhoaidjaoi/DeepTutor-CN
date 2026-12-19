"""Real local 127.0.0.1 HTTP/1.1 + SSE fault-injection server for Phase 02.6 (Task 02.6.12).

Records every real inbound HTTP request (zero mocks, zero paid external calls)
and injects deterministic HTTP, TCP, JSON, Retry-After, and SSE stream faults.
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import suppress
from dataclasses import asdict, dataclass, field
import json
import threading
import time
from typing import Any


@dataclass
class FaultAction:
    kind: str = "ok"
    status_code: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    delay_s: float = 0.0
    content: str = "Synthetic local model response."
    partial_chunks: list[str] = field(default_factory=lambda: ["Partial ", "output "])
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    body_override: dict[str, Any] | str | None = None
    usage: dict[str, int] | None = field(
        default_factory=lambda: {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18}
    )
    embedding_dim: int = 4


@dataclass
class RecordedHTTPRequest:
    request_seq: int
    timestamp: float
    method: str
    path: str
    model: str
    stream: bool
    fault_injected: str
    status_sent: int | None
    bytes_sent: int
    aborted_mid_stream: bool


class FaultInjectionServer:
    """Asyncio raw TCP HTTP/1.1 + SSE server bound to 127.0.0.1:0."""

    def __init__(self) -> None:
        self._server: asyncio.AbstractServer | None = None
        self.port: int = 0
        self.base_url: str = ""
        self._seq: int = 0
        self._epoch: int = 0
        self._records: list[RecordedHTTPRequest] = []
        self._plans: dict[str, deque[FaultAction]] = {}
        self._default_action: FaultAction = FaultAction(kind="ok")
        self._lock = threading.Lock()
        self._active_handlers: set[asyncio.Task[Any]] = set()

    def reset_state(self) -> None:
        with self._lock:
            self._epoch += 1
            self._seq = 0
            self._records.clear()
            self._plans.clear()
            self._default_action = FaultAction(kind="ok")

    def set_default_action(self, action: FaultAction) -> None:
        with self._lock:
            self._default_action = action

    def enqueue_actions(self, model_or_key: str, actions: list[FaultAction]) -> None:
        with self._lock:
            q = self._plans.setdefault(model_or_key, deque())
            q.extend(actions)

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(r) for r in self._records]

    def request_count(self, *, path_contains: str | None = None, model: str | None = None) -> int:
        with self._lock:
            items = self._records
            if path_contains:
                items = [r for r in items if path_contains in r.path]
            if model:
                items = [r for r in items if r.model == model]
            return len(items)

    def _next_action(self, path: str, model: str) -> tuple[int, FaultAction]:
        seq, _epoch, action = self._next_action_with_epoch(path, model)
        return seq, action

    def _next_action_with_epoch(self, path: str, model: str) -> tuple[int, int, FaultAction]:
        with self._lock:
            self._seq += 1
            seq = self._seq
            epoch = self._epoch
            for key in (f"{path}:{model}", model, path, "*"):
                q = self._plans.get(key)
                if q:
                    return seq, epoch, q.popleft()
            return seq, epoch, self._default_action

    def _append_record_with_epoch(self, rec: RecordedHTTPRequest, *, epoch: int | None = None) -> None:
        with self._lock:
            if epoch is not None and epoch != self._epoch:
                return
            for i, existing in enumerate(self._records):
                if existing.request_seq == rec.request_seq:
                    self._records[i] = rec
                    return
            self._records.append(rec)

    def _append_record(self, rec: RecordedHTTPRequest) -> None:
        self._append_record_with_epoch(rec)

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        return self.base_url

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        tasks = list(self._active_handlers)
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            with suppress(Exception):
                await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=1.0)
        self._active_handlers.clear()

    async def __aenter__(self) -> FaultInjectionServer:
        await self.start()
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.stop()

    async def _read_http_request(
        self, reader: asyncio.StreamReader
    ) -> tuple[str, str, dict[str, str], bytes] | None:
        raw_head = b""
        while b"\r\n\r\n" not in raw_head:
            chunk = await reader.read(4096)
            if not chunk:
                return None
            raw_head += chunk
            if len(raw_head) > 1_048_576:
                break
        if b"\r\n\r\n" not in raw_head:
            return None
        head_bytes, rest = raw_head.split(b"\r\n\r\n", 1)
        lines = head_bytes.decode("latin-1", errors="replace").split("\r\n")
        if not lines:
            return None
        parts = lines[0].split(" ")
        method = parts[0].upper() if len(parts) >= 1 else "GET"
        path = parts[1].split("?", 1)[0] if len(parts) >= 2 else "/"
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        body = rest
        if headers.get("transfer-encoding", "").lower() == "chunked":
            # Minimal chunked decoder
            buf = rest
            decoded = bytearray()
            while True:
                while b"\r\n" not in buf:
                    more = await reader.read(4096)
                    if not more:
                        break
                    buf += more
                if b"\r\n" not in buf:
                    break
                size_line, buf = buf.split(b"\r\n", 1)
                size_hex = size_line.split(b";", 1)[0].strip()
                chunk_len = int(size_hex, 16) if size_hex else 0
                if chunk_len == 0:
                    break
                while len(buf) < chunk_len + 2:
                    more = await reader.read(4096)
                    if not more:
                        break
                    buf += more
                decoded.extend(buf[:chunk_len])
                buf = buf[chunk_len + 2 :]
            body = bytes(decoded)
        else:
            content_len = int(headers.get("content-length") or "0")
            while len(body) < content_len:
                more = await reader.read(min(65536, content_len - len(body)))
                if not more:
                    break
                body += more
            body = body[:content_len]
        return method, path, headers, body

    async def _send_json_response(
        self,
        writer: asyncio.StreamWriter,
        *,
        status: int,
        payload: Any,
        extra_headers: dict[str, str] | None = None,
    ) -> int:
        raw_body = (
            payload.encode("utf-8")
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        reason = {
            200: "OK",
            400: "Bad Request",
            401: "Unauthorized",
            403: "Forbidden",
            404: "Not Found",
            429: "Too Many Requests",
            500: "Internal Server Error",
            502: "Bad Gateway",
            503: "Service Unavailable",
            504: "Gateway Timeout",
        }.get(status, "Error")
        hdrs = {
            "Content-Type": "application/json",
            "Content-Length": str(len(raw_body)),
            "Connection": "close",
            **(extra_headers or {}),
        }
        head = f"HTTP/1.1 {status} {reason}\r\n" + "".join(
            f"{k}: {v}\r\n" for k, v in hdrs.items()
        ) + "\r\n"
        blob = head.encode("latin-1") + raw_body
        writer.write(blob)
        await writer.drain()
        return len(blob)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._active_handlers.add(task)
        try:
            req = await self._read_http_request(reader)
            if req is None:
                return
            method, path, headers, body = req
            try:
                body_json = json.loads(body.decode("utf-8")) if body else {}
            except Exception:
                body_json = {}
            if not isinstance(body_json, dict):
                body_json = {}
            model = str(body_json.get("model") or "")
            stream = bool(body_json.get("stream", False))

            if method == "GET" and path.rstrip("/").endswith("/models"):
                await self._send_json_response(
                    writer, status=200, payload={"object": "list", "data": []}
                )
                return

            seq, req_epoch, action = self._next_action_with_epoch(path, model)
            def _rec(r: RecordedHTTPRequest) -> None:
                self._append_record_with_epoch(r, epoch=req_epoch)

            kind = action.kind
            _rec(
                RecordedHTTPRequest(
                    request_seq=seq,
                    timestamp=time.time(),
                    method=method,
                    path=path,
                    model=model,
                    stream=bool(stream or kind.startswith("stream_")),
                    fault_injected=kind,
                    status_sent=None,
                    bytes_sent=0,
                    aborted_mid_stream=True,
                )
            )
            if action.delay_s > 0:
                await asyncio.sleep(action.delay_s)
            with self._lock:
                if req_epoch != self._epoch:
                    writer.close()
                    return
            if kind == "tcp_drop_before_headers":
                _rec(
                    RecordedHTTPRequest(
                        request_seq=seq,
                        timestamp=time.time(),
                        method=method,
                        path=path,
                        model=model,
                        stream=stream,
                        fault_injected=kind,
                        status_sent=None,
                        bytes_sent=0,
                        aborted_mid_stream=False,
                    )
                )
                writer.close()
                return

            if kind == "malformed_json":
                sent = await self._send_json_response(
                    writer,
                    status=200,
                    payload="{invalid-json-payload",
                    extra_headers=action.headers,
                )
                _rec(
                    RecordedHTTPRequest(
                        request_seq=seq,
                        timestamp=time.time(),
                        method=method,
                        path=path,
                        model=model,
                        stream=stream,
                        fault_injected=kind,
                        status_sent=200,
                        bytes_sent=sent,
                        aborted_mid_stream=False,
                    )
                )
                return

            if kind in {
                "http_400",
                "http_401",
                "http_403",
                "http_404",
                "rate_limit_429",
                "quota_429",
                "http_500",
                "http_502",
                "http_503",
                "http_504",
            }:
                status_map = {
                    "http_400": 400,
                    "http_401": 401,
                    "http_403": 403,
                    "http_404": 404,
                    "rate_limit_429": 429,
                    "quota_429": 429,
                    "http_500": 500,
                    "http_502": 502,
                    "http_503": 503,
                    "http_504": 504,
                }
                status_code = action.status_code if action.status_code != 200 else status_map[kind]
                default_bodies = {
                    "http_400": {"error": {"code": "invalid_request_error", "type": "invalid_request_error", "message": "Invalid parameter in request"}},
                    "http_401": {"error": {"code": "invalid_api_key", "type": "authentication_error", "message": "Incorrect API key provided"}},
                    "http_403": {"error": {"code": "permission_denied", "type": "permission_error", "message": "Access forbidden for model"}},
                    "http_404": {"error": {"code": "model_not_found", "type": "not_found_error", "message": f"Model '{model}' not found"}},
                    "rate_limit_429": {"error": {"code": "rate_limit_exceeded", "type": "rate_limit_error", "message": "Rate limit reached; please slow down"}},
                    "quota_429": {"error": {"code": "insufficient_quota", "type": "insufficient_quota", "message": "You exceeded your current quota, please check your plan and billing details."}},
                    "http_500": {"error": {"code": "internal_server_error", "type": "server_error", "message": "Upstream internal error"}},
                    "http_502": {"error": {"code": "bad_gateway", "type": "server_error", "message": "Upstream bad gateway"}},
                    "http_503": {"error": {"code": "service_unavailable", "type": "server_error", "message": "Service temporarily overloaded"}},
                    "http_504": {"error": {"code": "gateway_timeout", "type": "server_error", "message": "Upstream gateway timeout"}},
                }
                payload = action.body_override if action.body_override is not None else default_bodies[kind]
                sent = await self._send_json_response(
                    writer,
                    status=status_code,
                    payload=payload,
                    extra_headers=action.headers,
                )
                _rec(
                    RecordedHTTPRequest(
                        request_seq=seq,
                        timestamp=time.time(),
                        method=method,
                        path=path,
                        model=model,
                        stream=stream,
                        fault_injected=kind,
                        status_sent=status_code,
                        bytes_sent=sent,
                        aborted_mid_stream=False,
                    )
                )
                return

            if path.rstrip("/").endswith("/embeddings"):
                inputs = body_json.get("input") or ["text"]
                if isinstance(inputs, str):
                    inputs = [inputs]
                dim = max(1, int(action.embedding_dim))
                vec = [round(0.1 * (i + 1), 4) for i in range(dim)]
                emb_payload = {
                    "object": "list",
                    "model": model or "text-embedding-local",
                    "data": [{"object": "embedding", "index": idx, "embedding": vec} for idx in range(len(inputs))],
                    "usage": {"prompt_tokens": len(inputs) * 4, "total_tokens": len(inputs) * 4},
                }
                sent = await self._send_json_response(
                    writer, status=200, payload=emb_payload, extra_headers=action.headers
                )
                _rec(
                    RecordedHTTPRequest(
                        request_seq=seq,
                        timestamp=time.time(),
                        method=method,
                        path=path,
                        model=model,
                        stream=False,
                        fault_injected=kind,
                        status_sent=200,
                        bytes_sent=sent,
                        aborted_mid_stream=False,
                    )
                )
                return

            if stream or kind.startswith("stream_"):
                head = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: text/event-stream; charset=utf-8\r\n"
                    "Cache-Control: no-cache\r\n"
                    "Transfer-Encoding: chunked\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("latin-1")
                writer.write(head)
                await writer.drain()
                bytes_sent = len(head)
                aborted = False

                async def _send_sse(obj: Any) -> None:
                    nonlocal bytes_sent
                    raw = (
                        f"data: {obj}\n\n"
                        if isinstance(obj, str)
                        else f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"
                    ).encode("utf-8")
                    frame = f"{len(raw):x}\r\n".encode("ascii") + raw + b"\r\n"
                    writer.write(frame)
                    await writer.drain()
                    bytes_sent += len(frame)

                if kind == "stream_fail_before_first_token":
                    aborted = True
                    _rec(
                        RecordedHTTPRequest(
                            request_seq=seq,
                            timestamp=time.time(),
                            method=method,
                            path=path,
                            model=model,
                            stream=True,
                            fault_injected=kind,
                            status_sent=200,
                            bytes_sent=bytes_sent,
                            aborted_mid_stream=True,
                        )
                    )
                    writer.close()
                    return

                if kind == "stream_drop_after_partial_output":
                    for part in action.partial_chunks:
                        await _send_sse(
                            {
                                "id": f"chatcmpl-{seq}",
                                "object": "chat.completion.chunk",
                                "model": model or "local-model",
                                "choices": [
                                    {"index": 0, "delta": {"content": part}, "finish_reason": None}
                                ],
                            }
                        )
                    aborted = True
                    _rec(
                        RecordedHTTPRequest(
                            request_seq=seq,
                            timestamp=time.time(),
                            method=method,
                            path=path,
                            model=model,
                            stream=True,
                            fault_injected=kind,
                            status_sent=200,
                            bytes_sent=bytes_sent,
                            aborted_mid_stream=True,
                        )
                    )
                    writer.close()
                    return

                if kind == "stream_drop_after_complete_tool_call":
                    tcs = action.tool_calls or [
                        {
                            "index": 0,
                            "id": f"call_{seq}",
                            "type": "function",
                            "function": {"name": "write_file", "arguments": '{"path":"a.txt","content":"hi"}'},
                        }
                    ]
                    await _send_sse(
                        {
                            "id": f"chatcmpl-{seq}",
                            "object": "chat.completion.chunk",
                            "model": model or "local-model",
                            "choices": [
                                {"index": 0, "delta": {"tool_calls": tcs}, "finish_reason": "tool_calls"}
                            ],
                        }
                    )
                    aborted = True
                    _rec(
                        RecordedHTTPRequest(
                            request_seq=seq,
                            timestamp=time.time(),
                            method=method,
                            path=path,
                            model=model,
                            stream=True,
                            fault_injected=kind,
                            status_sent=200,
                            bytes_sent=bytes_sent,
                            aborted_mid_stream=True,
                        )
                    )
                    writer.close()
                    return

                # Normal SSE stream
                if action.tool_calls:
                    await _send_sse(
                        {
                            "id": f"chatcmpl-{seq}",
                            "object": "chat.completion.chunk",
                            "model": model or "local-model",
                            "choices": [
                                {"index": 0, "delta": {"tool_calls": action.tool_calls}, "finish_reason": "tool_calls"}
                            ],
                            "usage": action.usage,
                        }
                    )
                else:
                    await _send_sse(
                        {
                            "id": f"chatcmpl-{seq}",
                            "object": "chat.completion.chunk",
                            "model": model or "local-model",
                            "choices": [
                                {"index": 0, "delta": {"content": action.content}, "finish_reason": "stop"}
                            ],
                            "usage": action.usage,
                        }
                    )
                await _send_sse("[DONE]")
                end_chunk = b"0\r\n\r\n"
                writer.write(end_chunk)
                await writer.drain()
                bytes_sent += len(end_chunk)
                _rec(
                    RecordedHTTPRequest(
                        request_seq=seq,
                        timestamp=time.time(),
                        method=method,
                        path=path,
                        model=model,
                        stream=True,
                        fault_injected=kind,
                        status_sent=200,
                        bytes_sent=bytes_sent,
                        aborted_mid_stream=aborted,
                    )
                )
                return

            # Normal non-streaming ChatCompletion JSON
            msg_payload: dict[str, Any] = {"role": "assistant", "content": action.content}
            finish_reason = "stop"
            if action.tool_calls:
                msg_payload = {"role": "assistant", "content": None, "tool_calls": action.tool_calls}
                finish_reason = "tool_calls"
            chat_payload = {
                "id": f"chatcmpl-{seq}",
                "object": "chat.completion",
                "model": model or "local-model",
                "choices": [
                    {
                        "index": 0,
                        "message": msg_payload,
                        "finish_reason": finish_reason,
                    }
                ],
                "usage": action.usage,
            }
            sent = await self._send_json_response(
                writer, status=200, payload=chat_payload, extra_headers=action.headers
            )
            _rec(
                RecordedHTTPRequest(
                    request_seq=seq,
                    timestamp=time.time(),
                    method=method,
                    path=path,
                    model=model,
                    stream=False,
                    fault_injected=kind,
                    status_sent=200,
                    bytes_sent=sent,
                    aborted_mid_stream=False,
                )
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            if not writer.is_closing():
                writer.close()
            if task is not None:
                self._active_handlers.discard(task)
