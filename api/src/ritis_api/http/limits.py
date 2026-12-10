"""What one request may cost this instance."""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The largest body the API takes: the largest form the schema admits is about 23 KB of JSON,
# Lava's notice and the customer's return far less. Cloud Run alone would accept 32 MiB.
MAX_BODY_BYTES = 32 * 1024


class BodyLimit:
    """Refuses a body over `max_bytes` with 413, counting what arrives, whatever length the
    request declares.

    It reads the body itself and hands the app the whole of it: FastAPI turns any error raised
    while it reads into a 400, so the limit cannot be an exception thrown from under it.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return  # the client left before it finished sending: nobody to answer
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self._max_bytes:
                await _too_large(scope, receive, send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        handed = False

        async def replay() -> Message:
            nonlocal handed
            if handed:
                return await receive()  # after the body: only a disconnect is left to come
            handed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self._app(scope, replay, send)


async def _too_large(scope: Scope, receive: Receive, send: Send) -> None:
    response = JSONResponse({"detail": "request_too_large"}, status_code=413)
    await response(scope, receive, send)
