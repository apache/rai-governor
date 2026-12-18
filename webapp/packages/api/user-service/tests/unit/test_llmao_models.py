"""llmao's models come from llmao: its catalog (/models.json) says what each
model is, the gateway's /v1/models which ones this key can reach. Governor
keeps no table of its own."""

import json
import pathlib

import httpx
import pytest

import config.llmao as llmao

CATALOG = json.loads((pathlib.Path(__file__).parent.parent / "fixtures" / "llmao_models.json").read_text())
ROWS = {r["model_name"]: r for r in CATALOG["models"]}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("LLMAO_API_BASE", "https://llm.example/v1")
    monkeypatch.setenv("LLMAO_API_KEY", "k")
    monkeypatch.delenv("LLMAO_CATALOG_URL", raising=False)
    llmao._last_rows.clear()
    llmao._failed.update(models=0, catalog=0)
    yield
    llmao._last_rows.clear()
    llmao._failed.update(models=0, catalog=0)


def _gateway(served, catalog=CATALOG, seen=None):
    """A gateway serving ``served`` ({id: max_input_tokens}) and the catalog;
    catalog None: /models.json fails."""
    def handle(request):
        if seen is not None:
            seen.append((request.url.path, request.headers.get("authorization")))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": k, "max_input_tokens": v} for k, v in served.items()]})
        if request.url.path == "/models.json" and catalog is not None:
            return httpx.Response(200, json=catalog)
        return httpx.Response(503)
    return httpx.MockTransport(handle)


def test_windows_leave_room_for_output():
    assert llmao._sizes(131072) == (96000, 32768, 16384)
    # A small window: the budget keeps room for a fifth of it, and a call may
    # ask for up to half (a 16,384-token inventory from qwen3-8b).
    assert llmao._sizes(40960) == (30000, 20480, 2048)
    budget, ceiling, default = llmao._sizes(512)
    assert budget + default < 512 and ceiling == 256


def test_an_entry_says_how_the_model_thinks():
    gemma, qwen = llmao.entry(ROWS["gemma4-26b"]), llmao.entry(ROWS["qwen3.8-27b"])
    assert gemma["context_window"] == 96000 and gemma["parameters"]["max_tokens"]["max"] == 32768
    assert gemma["supports_thinking"] and not gemma["returns_thoughts"] and "thinking_levels" not in gemma
    assert qwen["returns_thoughts"] and qwen["thinking_levels"] == ["low", "medium", "xhigh"]
    assert qwen["parameters"]["reasoning_effort"]["choices"] == ["disable", "enable", "low", "medium", "xhigh"]
    for cfg in (gemma, qwen):
        assert cfg["supports_effort"] is False and cfg["requires_nonzero_temperature_with_thinking"]
        assert cfg["parameters"]["reasoning_effort"]["default"] == "disable"
    base = llmao.entry(ROWS["trashpanda-110m-apache"])
    assert not base["supports_thinking"] and "requires_nonzero_temperature_with_thinking" not in base
    # The gateway's window counts when it is smaller.
    assert llmao.entry(ROWS["gemma4-26b"], served_window=40960)["context_window"] == 30000


def test_refresh_takes_the_models_the_key_reaches_from_llmao():
    seen, provider = [], {"models": {"old-model": {}}}
    served = {"gemma4-26b": 131072, "qwen3.5-9b": 131072, "new-model": 32768}
    assert llmao.refresh(provider, transport=_gateway(served, seen=seen))
    got = provider["models"]
    assert sorted(got) == ["gemma4-26b", "new-model", "qwen3.5-9b"]
    assert got["qwen3.5-9b"]["context_window"] == 96000
    # Not in the catalog: thinks by default as far as Governor knows, so
    # calls turn it off, and the gateway's window is used.
    assert got["new-model"]["supports_thinking"] and got["new-model"]["returns_thoughts"]
    assert got["new-model"]["context_window"] == llmao._sizes(32768)[0]
    assert ("/v1/models", "Bearer k") in seen
    assert ("/models.json", None) in seen        # the catalog needs no key


def test_a_failed_catalog_read_keeps_the_last_one():
    provider = {"models": {}}
    llmao.refresh(provider, transport=_gateway({"qwen3.8-27b": 131072}))
    assert llmao.refresh(provider, transport=_gateway({"qwen3.8-27b": 131072}, catalog=None))
    assert provider["models"]["qwen3.8-27b"]["thinking_levels"] == ["low", "medium", "xhigh"]


def test_a_gateway_that_cannot_be_asked_changes_nothing(monkeypatch):
    provider = {"models": {"gemma4-26b": {"context_window": 1}}}
    down = httpx.MockTransport(lambda request: httpx.Response(502))
    assert not llmao.refresh(provider, transport=down)
    assert provider["models"] == {"gemma4-26b": {"context_window": 1}}
    monkeypatch.delenv("LLMAO_API_KEY")
    assert not llmao.refresh(provider, transport=_gateway({"gemma4-26b": 131072}))
    assert provider["models"] == {"gemma4-26b": {"context_window": 1}}


def test_the_catalog_url_can_be_set(monkeypatch):
    monkeypatch.setenv("LLMAO_CATALOG_URL", "https://portal.example/catalog")
    seen = []

    def handle(request):
        seen.append(str(request.url))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gemma4-26b"}]})
        return httpx.Response(200, json=CATALOG)
    provider = {"models": {}}
    assert llmao.refresh(provider, transport=httpx.MockTransport(handle))
    assert "https://portal.example/catalog" in seen
    assert provider["models"]["gemma4-26b"]["context_window"] == 96000


def test_startup_asks_llmao_when_it_is_configured(monkeypatch):
    from fastapi.testclient import TestClient
    from app_factory import create_app
    from config.provider_config import PROVIDER_CONFIG
    asked = []
    monkeypatch.setattr(llmao, "refresh", lambda provider, transport=None: asked.append(provider) or True)
    with TestClient(create_app()):
        pass
    assert asked == [PROVIDER_CONFIG["llmao"]]
    monkeypatch.delenv("LLMAO_API_BASE")
    with TestClient(create_app()):
        pass
    assert len(asked) == 1


def test_an_entry_keeps_the_served_window_and_margin():
    """So get_input_budget() can size a call by its own max_tokens."""
    qwen8 = llmao.entry(ROWS["qwen3-8b"])
    assert (qwen8["served_window"], qwen8["token_margin"]) == (40960, 2048)
    assert llmao.entry(ROWS["gemma4-26b"], served_window=65536)["served_window"] == 65536


def test_an_unreachable_gateway_is_asked_less_often_and_logged_once(caplog):
    """One unreachable llmao logged "could not list models" 322 times in a run."""
    provider = {"models": {"gemma4-26b": {"context_window": 1}}}
    down = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectTimeout("timed out")))
    assert llmao.refresh_wait(300) == 300
    with caplog.at_level("DEBUG", logger="config.llmao"):
        for _ in range(6):
            assert not llmao.refresh(provider, transport=down)
    warned = [r for r in caplog.records if r.levelname == "WARNING" and "could not list models" in r.getMessage()]
    assert len(warned) == 1
    assert llmao.refresh_wait(300) == 900
    # Started while llmao was down: nothing to use until it is asked again.
    assert llmao.refresh_wait(300, have_models=False) == 300
    assert provider["models"] == {"gemma4-26b": {"context_window": 1}}
    caplog.clear()
    with caplog.at_level("WARNING", logger="config.llmao"):
        assert llmao.refresh(provider, transport=_gateway({"gemma4-26b": 131072}))
    assert "answered again after 6 failed asks" in caplog.text
    assert llmao.refresh_wait(300) == 300


def test_no_ask_while_calls_find_llmao_unreachable(monkeypatch):
    from services import llm_gate
    seen = []
    monkeypatch.setattr(llm_gate, "CIRCUIT_FAILURES", 1)
    llm_gate.note_failure("llmao", None, "no connection within 10s")
    provider = {"models": {}}
    assert not llmao.refresh(provider, transport=_gateway({"gemma4-26b": 131072}, seen=seen))
    assert seen == [] and llmao.refresh_wait(300) == 600


def test_a_published_admission_limit_caps_calls_in_flight():
    assert llmao.entry({**ROWS["gemma4-26b"], "concurrency": 5})["max_in_flight"] == 5
    assert "max_in_flight" not in llmao.entry(ROWS["gemma4-26b"])
