"""Revalidate authenticated streams in every worker against shared storage."""
import asyncio

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from deeptutor.core.errors import AccessError

POLL_SECONDS = 1.0


class SessionGuard:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        ws = scope["type"] == "websocket"
        if not ws and scope["type"] != "http":
            return await self.app(scope, receive, send)

        running = asyncio.current_task()
        revoked = False
        watching = None
        streaming = False

        def valid():
            try:
                return scope["deeptutor.session_valid"]()
            except AccessError:
                return False

        async def watch():
            nonlocal revoked
            while True:
                await asyncio.sleep(POLL_SECONDS)
                if not await asyncio.to_thread(valid):
                    revoked = True
                    running.cancel()
                    return

        async def guarded_receive():
            nonlocal revoked
            message = await receive()
            if ws and streaming and message["type"] == "websocket.receive" and not valid():
                revoked = True
                raise asyncio.CancelledError
            return message

        async def guarded_send(message: Message):
            nonlocal streaming, watching, revoked
            kind = message["type"]
            if kind == "http.response.start":
                headers = {k.lower(): v.lower() for k, v in message["headers"]}
                ctype = headers.get(b"content-type", b"")
                has_length = b"content-length" in headers
                streaming_ctype = (
                    ctype.startswith(b"text/event-stream")
                    or ctype.startswith(b"application/x-ndjson")
                    or ctype.startswith(b"application/ndjson")
                    or ctype.startswith(b"application/stream+json")
                    or ctype.startswith(b"audio/")
                    or ctype.startswith(b"video/")
                    or ctype.startswith(b"application/octet-stream")
                )
                streaming = "deeptutor.session_valid" in scope and (
                    streaming_ctype or not has_length
                )
            elif kind == "http.response.body" and not streaming and message.get("more_body"):
                streaming = "deeptutor.session_valid" in scope
            if kind == "websocket.accept" or streaming:
                streaming = "deeptutor.session_valid" in scope
                if streaming and kind not in ("websocket.close", "http.response.start"):
                    if revoked or not valid():
                        revoked = True
                        raise asyncio.CancelledError
            await send(message)
            if streaming and watching is None:
                watching = asyncio.create_task(watch())
            if kind == "websocket.close" or (kind == "http.response.body"
                                             and not message.get("more_body")):
                streaming = False
                if watching:
                    watching.cancel()

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except asyncio.CancelledError:
            if not revoked:
                raise
        finally:
            if watching:
                watching.cancel()
                await asyncio.gather(watching, return_exceptions=True)
            if revoked and streaming:
                try:
                    if ws:
                        await send({"type": "websocket.close", "code": 4001})
                    else:
                        await send({"type": "http.response.body", "body": b""})
                except OSError:
                    pass
