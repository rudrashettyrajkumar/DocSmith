"""Abuse limits: client IP lookup, per-IP rate limit and request body size."""

import ipaddress
import math
import threading
import time
from collections import deque

from fastapi import Request
from starlette.responses import JSONResponse

from app import config


def client_ip(request: Request) -> str:
    """The visitor's address, as reported by the trusted proxy if there is one."""
    raw = request.headers.get(config.CLIENT_IP_HEADER, "") if config.CLIENT_IP_HEADER else ""
    raw = raw.strip() or (request.client.host if request.client else "unknown")
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return raw[:64]
    if address.version == 6:  # one household usually holds a whole /64
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


class RateLimiter:
    """Sliding-window counter per key, in memory (the app runs as one process)."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str) -> int:
        """Record a hit. Returns 0 if allowed, else the seconds to wait."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, math.ceil(self.window - (now - hits[0])))
            hits.append(now)
            return 0

    def prune(self) -> None:
        """Forget keys with no hits inside the window."""
        now = time.monotonic()
        with self._lock:
            for key in [k for k, hits in self._hits.items() if not hits or now - hits[-1] >= self.window]:
                del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class BodySizeLimitMiddleware:
    """Reject oversized bodies before they are parsed, with or without Content-Length."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)

        body = b""
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > self.max_bytes:
                response = JSONResponse({"detail": "Request is too large."}, status_code=413)
                return await response(scope, receive, send)

        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)
