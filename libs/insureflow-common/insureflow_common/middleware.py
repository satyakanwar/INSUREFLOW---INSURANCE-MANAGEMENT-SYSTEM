"""ASGI middleware: correlation IDs, access logging and secure response headers."""

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .context import correlation_id_var

log = logging.getLogger("insureflow.access")
_VALID_CID = re.compile(r"^[A-Za-z0-9\-]{8,64}$")

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
]


class CorrelationIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = None
        for name, value in scope.get("headers", []):
            if name == b"x-correlation-id":
                incoming = value.decode("latin-1")
                break
        cid = incoming if incoming and _VALID_CID.match(incoming) else str(uuid.uuid4())
        token = correlation_id_var.set(cid)
        start = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers", []))
                existing = {h[0].lower() for h in headers}
                headers.append((b"x-correlation-id", cid.encode()))
                for k, v in SECURITY_HEADERS:
                    if k not in existing:
                        headers.append((k, v))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            path = scope.get("path", "")
            if not path.startswith("/health"):
                log.info(
                    "%s %s %s",
                    scope.get("method"),
                    path,
                    status["code"],
                    extra={"extra_data": {"durationMs": round((time.perf_counter() - start) * 1000, 1), "status": status["code"]}},
                )
            correlation_id_var.reset(token)
