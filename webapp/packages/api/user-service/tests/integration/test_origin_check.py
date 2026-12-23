"""A page on another site can't act with a signed-in user's session.

The cookie is SameSite=Lax, but every apache.org host is the same site as
this one. A POST with no body (or one a route parses itself) needs no CORS
preflight, so it is refused here unless the browser says it comes from this
site's own pages.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app_factory import create_app
from routes import get_current_user
from services import origin_check as oc

SITE = "https://gov.apache.org"
COOKIE = {"cookie": "gofannon_sid=abc"}
ADMIN = {"uid": "asf:root", "is_site_admin": True, "workspaces": []}


def _ok(method, **headers):
    return oc.allowed(method, Headers({k.replace("_", "-"): v for k, v in headers.items()}),
                      [SITE], "gofannon_sid")


@pytest.mark.parametrize("headers, passes", [
    # This site's own pages.
    ({**COOKIE, "sec_fetch_site": "same-origin", "origin": SITE}, True),
    ({**COOKIE, "sec_fetch_site": "same-origin"}, True),
    ({**COOKIE, "sec_fetch_site": "none"}, True),
    # The frontend on its own origin (dev: another port).
    ({**COOKIE, "sec_fetch_site": "same-site", "origin": SITE + "/"}, True),
    # Another apache.org host, and any other site.
    ({**COOKIE, "sec_fetch_site": "same-site", "origin": "https://whimsy.apache.org"}, False),
    ({**COOKIE, "sec_fetch_site": "cross-site", "origin": "https://evil.example"}, False),
    ({**COOKIE, "sec_fetch_site": "cross-site", "origin": "null"}, False),
    ({**COOKIE, "sec_fetch_site": "cross-site"}, False),
    # A browser without Sec-Fetch-Site: Origin against the host asked for.
    ({**COOKIE, "origin": "https://old.apache.org", "host": "old.apache.org"}, True),
    ({**COOKIE, "origin": "https://old.apache.org", "host": "internal:8000",
      "x_forwarded_host": "old.apache.org"}, True),
    ({**COOKIE, "origin": "https://whimsy.apache.org", "host": "gov.apache.org"}, False),
    # Not a browser: neither header.
    (COOKIE, True),
    # No session cookie: nothing to ride on.
    ({"sec_fetch_site": "cross-site", "origin": "https://evil.example"}, True),
    ({"cookie": "other=1; xgofannon_sid=1", "sec_fetch_site": "cross-site",
      "origin": "https://evil.example"}, True),
])
def test_who_may_send_a_state_changing_request(headers, passes):
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert _ok(method, **headers) is passes, (method, headers)


def test_reads_are_never_refused():
    for method in ("GET", "HEAD", "OPTIONS"):
        assert _ok(method, **COOKIE, sec_fetch_site="cross-site", origin="https://evil.example")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", SITE)
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: ADMIN
    c = TestClient(app)
    c.cookies.set("gofannon_sid", "abc")
    return c


CROSS = {"sec-fetch-site": "same-site", "origin": "https://whimsy.apache.org"}


def test_a_bodyless_post_from_another_apache_site_is_refused(client):
    """reset-allowance takes no body, so a plain form on any page can send it."""
    r = client.post("/users/me/reset-allowance", headers=CROSS)
    assert r.status_code == 403 and r.json() == {"detail": oc.REFUSED}
    # The same request from this site's own page reaches the route.
    assert client.post("/users/me/reset-allowance",
                       headers={"sec-fetch-site": "same-origin", "origin": SITE}).status_code != 403


def test_starting_a_deployed_agent_from_another_site_is_refused(client):
    """/rest/<name>/start parses its body itself, whatever the content type:
    a text/plain form post would otherwise start a run as the visitor."""
    r = client.post("/rest/asvs_orchestrate/start", content='{"sourceRepo": "apache/x"}',
                    headers={**CROSS, "content-type": "text/plain"})
    assert r.status_code == 403


def test_it_can_be_switched_off_and_origins_added(client, monkeypatch):
    monkeypatch.setenv("ORIGIN_CHECK_TRUSTED", "https://whimsy.apache.org")
    assert client.post("/users/me/reset-allowance", headers=CROSS).status_code != 403
    monkeypatch.delenv("ORIGIN_CHECK_TRUSTED")
    monkeypatch.setenv("ORIGIN_CHECK_ENABLED", "false")
    assert client.post("/users/me/reset-allowance", headers=CROSS).status_code != 403


def test_a_json_body_sent_as_text_is_not_read(client):
    """What keeps body-model routes safe without this check: FastAPI reads
    JSON only from a JSON content type, and that needs a CORS preflight."""
    r = client.post("/workloads/admin", content='{"name": "x", "deployment": "y"}',
                    headers={"content-type": "text/plain", "sec-fetch-site": "same-origin"})
    assert r.status_code == 422
