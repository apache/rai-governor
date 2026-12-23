"""Guards over every route there is, so a new one can't miss them.

The routes are read from the app, not listed here: a route added later is
checked the day it is added. What is listed is the short set of routes meant
to answer someone who hasn't signed in.
"""

import re

import pytest
from fastapi.testclient import TestClient

from app_factory import create_app
from config import settings
from dependencies import get_async_db, get_db
from services.database_service.async_shim import AsyncDatabaseService
from services.database_service.memory import MemoryDBService

# Open to someone with no session, on purpose.
PUBLIC = {
    ("GET", "/"),
    ("GET", "/health"),
    # A failed sign-in is logged before there is a session; bounded and rate limited.
    ("POST", "/log/client"),
    # Signing in, and finding out whether you are.
    ("GET", "/auth/providers"),
    ("GET", "/auth/login/{provider_type}"),
    ("GET", "/auth/callback/{provider_type}"),
    ("GET", "/auth/dev-stub-picker"),
    # Signing out with no session is a no-op that clears the cookie.
    ("POST", "/auth/logout"),
}


@pytest.fixture(scope="module")
def app():
    mp = pytest.MonkeyPatch()
    mp.setenv("MEMORY_ENABLED", "true")
    mp.setattr(settings, "AUTH_CONFIG", {"providers": [
        {"type": "dev_stub", "enabled": True, "users": [{"uid": "alice", "display_name": "Alice"}]}]})
    a = create_app()
    db = MemoryDBService()
    a.dependency_overrides[get_db] = lambda: db
    a.dependency_overrides[get_async_db] = lambda: AsyncDatabaseService(db)
    yield a
    mp.undo()


# Routes that look for the session in the handler, not a dependency, check
# the body's shape first: they need a well-formed one to get that far.
BODIES = {("POST", "/auth/view-as"): {"on": True}}


def _routes(app):
    out = []
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            if method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                out.append((method.upper(), path))
    return sorted(out)


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


def test_the_app_has_the_routes_this_file_means_to_check(app):
    paths = {p for _, p in _routes(app)}
    # Memory and sign-in are mounted only when switched on; without them
    # this file would pass while checking half the API.
    for must in ("/memory/{domain}/search", "/workloads/{workload_id}/run", "/runs/{run_id}",
                 "/data-store/namespaces", "/auth/me", "/admin/users"):
        assert must in paths, must
    assert len(paths) > 80


def test_every_route_needs_a_session_but_the_listed_few(app):
    c = TestClient(app, raise_server_exceptions=False)
    open_routes, broken = [], []
    for method, path in _routes(app):
        if (method, path) in PUBLIC:
            continue
        body = BODIES.get((method, path), {}) if method in ("POST", "PUT", "PATCH") else None
        r = c.request(method, _fill(path), json=body)
        if r.status_code in (401, 403):
            continue
        (broken if r.status_code >= 500 else open_routes).append(f"{method} {path} -> {r.status_code}")
    assert not open_routes, "answer without a session:\n" + "\n".join(open_routes)
    assert not broken, "fail before checking the session:\n" + "\n".join(broken)


def test_the_public_list_names_real_routes(app):
    """A route renamed or removed shouldn't leave its exemption behind."""
    assert PUBLIC <= set(_routes(app)), PUBLIC - set(_routes(app))
