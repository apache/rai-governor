"""Refuse state-changing requests another site makes with a user's session.

The session cookie is SameSite=Lax, which keeps it off other *sites'*
POSTs. Every other apache.org host is the same site, though, and project
sites serve pages their committers write: one of those could POST here with
a visitor's cookie. Routes with a JSON body model are safe (the browser
must ask first, and CORS says no), but a POST with no body, or to a route
that reads the body itself, goes through.

So for POST, PUT, PATCH and DELETE carrying the session cookie, the browser
must say the request comes from this site's own pages:

- ``Sec-Fetch-Site: same-origin`` (or ``none``: typed or bookmarked), or
- an ``Origin`` that is FRONTEND_URL or one of ORIGIN_CHECK_TRUSTED, or
- from a browser too old to send Sec-Fetch-Site, an ``Origin`` whose host
  is the request's own.

A request with neither header is not from a browser (curl, a script) and
passes: nothing rides along on someone else's cookie there. So does one
without the cookie, which authenticates some other way or not at all.
ORIGIN_CHECK_ENABLED=false switches this off.
"""

from __future__ import annotations

import json
import os
from typing import Iterable, List, Optional
from urllib.parse import urlsplit

from starlette.datastructures import Headers

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
REFUSED = "This request came from another site and was refused."


def _origin(url: str) -> str:
    """scheme://host[:port], lower case, as browsers send Origin."""
    return url.strip().rstrip("/").lower()


def trusted_origins() -> List[str]:
    extra = [o for o in os.getenv("ORIGIN_CHECK_TRUSTED", "").split(",") if o.strip()]
    return [_origin(o) for o in [os.getenv("FRONTEND_URL", "http://localhost:3000"), *extra]]


def enabled() -> bool:
    return os.getenv("ORIGIN_CHECK_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def _has_cookie(header: Optional[str], name: str) -> bool:
    return any(part.strip().split("=", 1)[0] == name for part in (header or "").split(";"))


def allowed(method: str, headers: Headers, trusted: Iterable[str], cookie_name: str) -> bool:
    """Whether a request may go on to the routes."""
    if method.upper() not in UNSAFE_METHODS:
        return True
    if not _has_cookie(headers.get("cookie"), cookie_name):
        return True
    site = (headers.get("sec-fetch-site") or "").strip().lower()
    origin = headers.get("origin")
    if site in ("same-origin", "none"):
        return True
    if origin is None:
        # No Origin and no Sec-Fetch-Site: not a browser.
        return not site
    origin = _origin(origin)
    if origin in set(trusted):
        return True
    if not site:
        # An older browser: same origin if Origin names the host asked for.
        host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip().lower()
        return bool(host) and urlsplit(origin).netloc == host
    return False


class OriginCheckMiddleware:
    """Plain ASGI, so streamed responses pass through untouched."""

    def __init__(self, app, cookie_name: str = "gofannon_sid") -> None:
        self.app = app
        self.cookie_name = cookie_name

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not enabled():
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if allowed(scope.get("method", "GET"), headers, trusted_origins(), self.cookie_name):
            return await self.app(scope, receive, send)
        try:
            from services.observability_service import get_observability_service
            get_observability_service().log(
                level="WARNING", event_type="security_control",
                message=f"Refused cross-site {scope.get('method')} {scope.get('path')}",
                metadata={"origin": headers.get("origin"), "sec_fetch_site": headers.get("sec-fetch-site")})
        except Exception:
            pass
        body = json.dumps({"detail": REFUSED}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
