"""Security headers and in-process rate limiting (P1 hardening).

Both middlewares are pure ASGI so WebSocket tracking and streamed
responses pass through untouched (rate limiting applies to HTTP only).

Rate limiting is deliberately in-process: the pilot runs exactly one
API instance (Render free), and the limits are a blunt abuse brake on
the sensitive surfaces (login / OTP / recipient tracking / uploads),
not a billing-grade quota. Buckets are per client IP and per surface,
with generous defaults (see Settings) so shared NATs (offices,
carrier-grade NAT in Ghana) are not locked out by normal use; every
limit is env-tunable. If the API ever scales past one instance, move
the counters to Redis — the OTP issuer already rate-limits per phone
there; this layer is the per-IP complement.
"""

import json
import threading
import time
from collections import deque

# JSON API: nothing here should ever be framed, sniffed, or loaded as
# a document with subresources. 'none' everywhere is safe for API
# responses and does not affect fetch/XHR callers (CSP governs the
# document that loads resources, and API responses are not documents).
_API_CSP = (
    "default-src 'none'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'none'"
)
# Swagger UI / ReDoc (only served when ENABLE_API_DOCS is on, i.e.
# development/test by default) load their assets from jsDelivr and
# bootstrap with an inline script, so the docs paths get a scoped
# relaxation instead of weakening the API-wide policy.
_DOCS_CSP = (
    "default-src 'none'; "
    "script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "img-src 'self' data: https://cdn.jsdelivr.net; "
    "connect-src 'self'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'none'"
)
_DOCS_PATHS = {"/docs", "/redoc", "/openapi.json"}


class SecurityHeadersMiddleware:
    """Add hardening headers to every HTTP response (incl. errors/429s).

    Existing endpoint-set headers win (setdefault semantics).
    """

    def __init__(self, app, *, api_prefix: str = "/api/v1", hsts: bool = False):
        self.app = app
        self.api_prefix = api_prefix.rstrip("/")
        self.hsts = hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {name.lower() for name, _ in headers}

                def add(name: str, value: str) -> None:
                    if name.lower().encode("latin-1") not in present:
                        headers.append(
                            (name.lower().encode("latin-1"), value.encode("latin-1"))
                        )

                add("X-Content-Type-Options", "nosniff")
                add("X-Frame-Options", "DENY")
                # Tracking tokens travel in URLs; never leak them via
                # the Referer header to any third party.
                add("Referrer-Policy", "no-referrer")
                add(
                    "Permissions-Policy",
                    "camera=(), microphone=(), geolocation=(), payment=()",
                )
                add("Cross-Origin-Opener-Policy", "same-origin")
                add(
                    "Content-Security-Policy",
                    _DOCS_CSP if path in _DOCS_PATHS else _API_CSP,
                )
                if self.hsts:
                    add(
                        "Strict-Transport-Security",
                        "max-age=31536000; includeSubDomains",
                    )
                if path == self.api_prefix or path.startswith(self.api_prefix + "/"):
                    # Auth/tracking/upload payloads carry tokens and
                    # personal data; keep them out of shared caches.
                    add("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


# Sensitive surfaces: (bucket name, methods, path suffixes under the
# API prefix). Exact suffixes for auth/uploads; the tracking bucket is
# a prefix because the token is part of the path.
_AUTH_SUFFIXES = {
    "/auth/login",
    "/auth/register",
    "/auth/verify-phone",
    "/auth/resend-verification",
    "/auth/password-reset/request",
    "/auth/password-reset/confirm",
    "/auth/refresh",
}
_UPLOAD_SUFFIXES = {"/uploads", "/uploads/presign"}


def classify_sensitive_path(
    method: str, path: str, *, api_prefix: str = "/api/v1"
) -> str | None:
    """Return the rate-limit bucket for a request, or None if unlimited."""
    prefix = api_prefix.rstrip("/")
    if not path.startswith(prefix + "/"):
        return None
    suffix = path[len(prefix):]
    if method == "POST" and suffix in _AUTH_SUFFIXES:
        return "auth"
    if method == "POST" and suffix in _UPLOAD_SUFFIXES:
        return "uploads"
    if method == "GET" and suffix.startswith("/track/"):
        return "tracking"
    return None


class RateLimitMiddleware:
    """Sliding-window per-IP limiter for the sensitive surfaces only.

    ``limits`` maps bucket name -> max requests per ``window_seconds``.
    A limit of 0 disables that bucket. Rejected requests get a JSON
    429 with Retry-After; they are not counted again, so a client that
    backs off recovers as soon as the window slides.
    """

    _MAX_KEYS = 10_000  # bound memory under IP-spray abuse

    def __init__(
        self,
        app,
        *,
        api_prefix: str = "/api/v1",
        window_seconds: int = 60,
        limits: dict[str, int] | None = None,
        trust_proxy_headers: bool = False,
        clock=time.monotonic,
    ):
        self.app = app
        self.api_prefix = api_prefix
        self.window_seconds = max(1, window_seconds)
        self.limits = dict(limits or {})
        self.trust_proxy_headers = trust_proxy_headers
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def _client_ip(self, scope) -> str:
        if self.trust_proxy_headers:
            for name, value in scope.get("headers", []):
                if name.lower() == b"x-forwarded-for":
                    # Single trusted proxy (Render): it appends the
                    # real client IP, so the RIGHTMOST entry is the
                    # trustworthy one; earlier entries are whatever
                    # the client chose to send. Only enable this
                    # behind a proxy that appends/overwrites XFF.
                    forwarded = value.decode("latin-1").split(",")
                    candidate = forwarded[-1].strip()
                    if candidate:
                        return candidate
                    break
        client = scope.get("client")
        return client[0] if client else "unknown"

    def _retry_after(self, bucket: str, ip: str, limit: int) -> int | None:
        """Record a hit; return Retry-After seconds if over the limit."""
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            if len(self._hits) > self._MAX_KEYS:
                self._prune(cutoff)
            hits = self._hits.setdefault((bucket, ip), deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, int(hits[0] + self.window_seconds - now) + 1)
            hits.append(now)
            return None

    def _prune(self, cutoff: float) -> None:
        empty = [
            key
            for key, hits in self._hits.items()
            if not hits or hits[-1] <= cutoff
        ]
        for key in empty:
            del self._hits[key]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        bucket = classify_sensitive_path(
            scope.get("method", ""), scope.get("path", ""),
            api_prefix=self.api_prefix,
        )
        limit = self.limits.get(bucket, 0) if bucket else 0
        if bucket and limit > 0:
            retry_after = self._retry_after(bucket, self._client_ip(scope), limit)
            if retry_after is not None:
                body = json.dumps(
                    {"detail": "Too many requests. Please try again shortly."}
                ).encode("utf-8")
                await send(
                    {
                        "type": "http.response.start",
                        "status": 429,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("latin-1")),
                            (b"retry-after", str(retry_after).encode("latin-1")),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
