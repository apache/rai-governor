"""Every API path is one the web server passes on.

nginx sends only the listed first segments to the API and answers the rest
with the app's page, so a router missing from the list works in tests and
returns HTML in production. Vite's dev proxy keeps the same list.
"""

import re
from pathlib import Path

import pytest

from app_factory import create_app

WEBAPP = Path(__file__).resolve().parents[5]
LISTS = [WEBAPP / "infra/docker/nginx.conf", WEBAPP / "packages/webui/vite.config.js"]
# Not called by the browser app.
OWN = {"docs", "openapi.json", "redoc"}


@pytest.mark.parametrize("path", LISTS, ids=lambda p: p.name)
def test_the_web_server_passes_on_every_api_path(path, monkeypatch):
    if not path.exists():
        pytest.skip("only the API is checked out here")
    monkeypatch.setenv("MEMORY_ENABLED", "true")
    listed = set(re.search(r"\^/\((auth\|[a-z|-]+)\)", path.read_text())[1].split("|"))
    served = {p.strip("/").split("/")[0] for p in create_app().openapi()["paths"]} - {""} - OWN
    assert served <= listed, f"add to {path.name}: {sorted(served - listed)}"
