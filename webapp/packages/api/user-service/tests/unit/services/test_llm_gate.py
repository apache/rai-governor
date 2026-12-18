"""Governor's calls to one model behave as one client (services/llm_gate.py).

llmao's firewall dropped this host after it ignored 2,500 rate-limited (429)
answers in two ASVS scans: every call retried a 429 five times in about 20
seconds without reading Retry-After, the openai client under litellm retried
each attempt twice more, and twelve calls went at a model that admits five.
Once dropped, each call waited out its own connect timeouts and found out
on its own.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import httpx
import litellm
import pytest

from services import llm_gate, llm_service
from services.agent_trace import Trace, bind_trace

PROVIDER, MODEL = "llmao", "gemma4-26b"
_real_sleep = asyncio.sleep


class _Resp:
    def __init__(self, content="ok"):
        msg = type("M", (), {"content": content, "tool_calls": None, "reasoning_content": None})()
        self.choices = [type("C", (), {"message": msg, "finish_reason": "stop"})()]
        self._hidden_params = {}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("LLMAO_API_BASE", "https://llm.example/v1")
    monkeypatch.setenv("LLMAO_API_KEY", "sk-test")
    monkeypatch.setattr(llm_service, "get_observability_service", lambda: Mock())


@pytest.fixture
def clock(monkeypatch):
    """Wall clock that moves only by sleeps; returns the sleeps over 0s."""
    class _Slept(list):
        pass

    t = {"now": 1_000_000.0}
    slept = _Slept()

    async def fake_sleep(d, *a, **k):
        if d > 0:
            slept.append(d)
            t["now"] += d
        await _real_sleep(0)

    monkeypatch.setattr(llm_gate, "now", lambda: t["now"])
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    slept.t = t
    return slept


async def _call(model=MODEL, **kw):
    us = Mock()
    us.get_effective_api_key.return_value = None
    return await llm_service.call_llm(
        provider=PROVIDER, model=model, messages=[{"role": "user", "content": "hi"}],
        parameters={"max_tokens": 10}, user_service=us, user_id="u", **kw)


def _scripted(monkeypatch, *outcomes):
    seen = []

    async def fake(**kwargs):
        seen.append(kwargs)
        out = outcomes[min(len(seen) - 1, len(outcomes) - 1)]
        if isinstance(out, BaseException):
            raise out
        return out

    monkeypatch.setattr(llm_service.litellm, "acompletion", fake)
    return seen


def _rate_limited(retry_after=None):
    e = litellm.RateLimitError(message="429", llm_provider="openai", model=MODEL)
    if retry_after is not None:
        e.litellm_response_headers = {"Retry-After": str(retry_after)}
    return e


def _chained(outer, inner):
    try:
        try:
            raise inner
        except BaseException as c:
            raise outer from c
    except BaseException as e:
        return e


def _connect_timeout():
    return _chained(litellm.Timeout(message="Request timed out.", model=MODEL, llm_provider="openai"),
                    httpx.ConnectTimeout("timed out"))


def _read_timeout():
    return _chained(litellm.Timeout(message="Request timed out.", model=MODEL, llm_provider="openai"),
                    httpx.ReadTimeout("timed out"))


def _refused():
    return _chained(litellm.InternalServerError(message="Connection error.", llm_provider="openai", model=MODEL),
                    ConnectionRefusedError(111, "Connection refused"))


# --- 429 ----------------------------------------------------------------------

def test_retry_after_is_read_as_seconds_or_a_date(monkeypatch):
    assert llm_gate.retry_after(_rate_limited(7)) == 7
    e = _rate_limited()
    e.litellm_response_headers = {"retry-after": "Wed, 21 Oct 2099 07:28:00 GMT"}
    assert llm_gate.retry_after(e) > 1e9
    e.litellm_response_headers = {"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}
    assert llm_gate.retry_after(e) == 0
    assert llm_gate.retry_after(_rate_limited()) is None


@pytest.mark.asyncio
async def test_a_429_waits_at_least_retry_after(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _rate_limited(90), _Resp())
    await _call()
    assert len(seen) == 2 and clock[0] >= 90


@pytest.mark.asyncio
async def test_no_retry_after_backs_off_from_15s(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _rate_limited(), _rate_limited(1), _Resp())
    await _call()
    # Retry-After 1 is less than the backoff, which wins.
    assert len(seen) == 3 and 15 <= clock[0] < 22 and 30 <= clock[1] < 40


@pytest.mark.asyncio
async def test_one_429_holds_back_every_call_to_the_model(env, monkeypatch, clock):
    _scripted(monkeypatch, _rate_limited(), _Resp())
    await _call()
    first = list(clock)
    clock.clear()
    sent_at = []

    async def fake(**kwargs):
        sent_at.append(clock.t["now"])
        return _Resp()

    monkeypatch.setattr(llm_service.litellm, "acompletion", fake)
    # Ask again inside the first call's wait: another call to the model waits
    # it out before sending; a call to another model doesn't.
    until = llm_gate.note_429(PROVIDER, MODEL, llm_gate.now(), None)
    await _call(model="qwen3.8-27b")
    assert clock == []
    await _call()
    assert sent_at[-1] >= until and clock and first


def test_a_burst_of_429s_counts_once():
    t0 = llm_gate.now()
    first = llm_gate.note_429(PROVIDER, MODEL, t0, None)
    # Eleven more answers to requests sent before the backoff was set.
    for _ in range(11):
        assert llm_gate.note_429(PROVIDER, MODEL, t0 - 1, None) == first
    assert llm_gate._read(f"{PROVIDER}/{MODEL}")["level"] == 1
    # A request sent after it, refused again: the wait doubles.
    assert llm_gate.note_429(PROVIDER, MODEL, llm_gate.now() + 1, None) - llm_gate.now() >= 30


@pytest.mark.asyncio
async def test_a_call_gives_up_after_the_window(env, monkeypatch, clock):
    monkeypatch.setattr(llm_service, "MAX_RATE_LIMIT_RETRIES", 50)
    seen = _scripted(monkeypatch, _rate_limited())
    with pytest.raises(litellm.RateLimitError):
        await _call()
    assert sum(clock) <= llm_gate.RATE_LIMIT_WINDOW
    # Fewer, longer waits: 15, 30, 60, 120, 240 (+ jitter), not twenty quick ones.
    assert len(seen) <= 6 and min(clock) >= 15


@pytest.mark.asyncio
async def test_a_real_429_is_sent_once_per_attempt_and_its_retry_after_read(env, monkeypatch, clock):
    """Against an HTTP server: before, the openai client under litellm sent
    each attempt three times, and Governor slept 1, 2, 4s between them."""
    hits = []
    ok = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": MODEL,
                     "choices": [{"index": 0, "finish_reason": "stop",
                                  "message": {"role": "assistant", "content": "fine"}}],
                     "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
    busy = json.dumps({"error": {"message": "busy", "type": "rate_limit_error"}}).encode()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            hits.append(1)
            body, code = (busy, 429) if len(hits) <= 2 else (ok, 200)
            self.send_response(code)
            if code == 429:
                self.send_header("Retry-After", "20")
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("LLMAO_API_BASE", f"http://127.0.0.1:{srv.server_address[1]}/v1")
        content, _ = await _call()
    finally:
        srv.shutdown()
    assert content == "fine"
    assert len(hits) == 3
    assert [round(s) for s in clock if s >= 1][:2] >= [20, 30]


@pytest.mark.asyncio
async def test_a_429_to_a_users_own_key_holds_back_only_that_key(env, monkeypatch, clock):
    import hashlib
    seen = _scripted(monkeypatch, _Resp())

    async def call(key):
        us = Mock()
        us.get_effective_api_key.return_value = key
        return await llm_service.call_llm(provider="openai", model="gpt-4o-mini",
                                          messages=[{"role": "user", "content": "hi"}],
                                          parameters={}, user_service=us, user_id=key)
    # Alice's own OpenAI key was just refused.
    llm_gate.note_429("openai", "gpt-4o-mini", llm_gate.now(), 60,
                      hashlib.sha256(b"sk-alice").hexdigest()[:12])
    await call("sk-bob")
    assert clock == []
    await call("sk-alice")
    assert clock and clock[0] >= 60 and len(seen) == 2


# --- in flight ----------------------------------------------------------------

def test_the_cap_comes_from_the_setting_then_the_catalog():
    assert llm_gate.max_in_flight("llmao", "gemma4-26b", {}) == 4
    assert llm_gate.max_in_flight("llmao", "gemma4-26b", {"max_in_flight": 5}) == 5
    assert llm_gate.max_in_flight("bedrock", "claude", {}) == 0


@pytest.mark.asyncio
async def test_twelve_calls_at_a_model_that_admits_five_send_five_at_a_time(env, monkeypatch):
    monkeypatch.setattr(llm_gate, "SLOT_POLL", 0.01)
    monkeypatch.setitem(llm_service.PROVIDER_CONFIG["llmao"]["models"][MODEL], "max_in_flight", 5)
    now, most = [0], [0]

    async def fake(**kwargs):
        now[0] += 1
        most[0] = max(most[0], now[0])
        await asyncio.sleep(0.03)
        now[0] -= 1
        return _Resp()

    monkeypatch.setattr(llm_service.litellm, "acompletion", fake)
    got = await asyncio.gather(*[_call() for _ in range(12)])
    assert len(got) == 12 and most[0] == 5


def test_a_place_in_flight_is_shared_with_other_workers_and_freed_when_one_dies(tmp_path):
    """Slots are flocks: another process holding them counts, and its death frees them."""
    key = f"{PROVIDER}/{MODEL}"
    paths = [llm_gate._path(key, f"slot{i}") for i in range(2)]
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl,sys,time\n"
         "fs=[open(p,'a+') for p in sys.argv[1:]]\n"
         "[fcntl.flock(f,fcntl.LOCK_EX) for f in fs]\n"
         "print('held',flush=True); time.sleep(30)\n", *paths],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        assert llm_gate._try_slot(key, 2) is None
        assert llm_gate._try_slot(key, 3) is not None
    finally:
        holder.kill()
        holder.wait()
    slot = llm_gate._try_slot(key, 2)
    assert slot is not None
    slot.release()


# --- breakers -----------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_dropped_connection_is_an_unreachable_provider_within_seconds(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _connect_timeout())
    with pytest.raises(llm_gate.ProviderUnavailable, match="cannot reach llmao: no connection within 10s"):
        await _call()
    # Not retried like a slow model (three full timeouts): one quick retry.
    assert len(seen) == 1 + llm_service.MAX_CONNECT_RETRIES and sum(clock) < 10
    assert all(k["max_retries"] == 0 for k in seen)


@pytest.mark.asyncio
async def test_failures_in_a_row_open_the_providers_breaker_for_every_call(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _refused())
    with pytest.raises(llm_gate.ProviderUnavailable):
        await _call()
    with pytest.raises(llm_gate.ProviderUnavailable, match=r"cannot reach llmao \(3 connection failures in a row: connection refused\)"):
        await _call(model="qwen3.8-27b")
    n = len(seen)
    # Every model of the provider fails at once now, without a request.
    with pytest.raises(llm_gate.ProviderUnavailable, match="fail at once until"):
        await _call()
    assert len(seen) == n
    # After the cooldown it is tried again, and an answer closes it.
    clock.t["now"] += llm_gate.CIRCUIT_COOLDOWN + 1
    _scripted(monkeypatch, _Resp())
    await _call()
    assert not llm_gate.is_open(PROVIDER)


@pytest.mark.asyncio
async def test_a_refused_connection_is_not_retried_as_a_server_error(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _refused())
    with pytest.raises(llm_gate.ProviderUnavailable, match="connection refused"):
        await _call()
    assert len(seen) == 1 + llm_service.MAX_CONNECT_RETRIES   # not 1 + MAX_OVERLOADED_RETRIES


@pytest.mark.asyncio
async def test_a_model_that_stops_answering_fails_at_once_and_others_dont(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _read_timeout())
    with pytest.raises(llm_gate.ProviderUnavailable, match="llmao/gemma4-26b is not answering"):
        await _call()
    assert len(seen) == 1 + llm_service.MAX_TIMEOUT_RETRIES
    with pytest.raises(llm_gate.ProviderUnavailable, match="not answering"):
        await _call()
    assert len(seen) == 1 + llm_service.MAX_TIMEOUT_RETRIES
    _scripted(monkeypatch, _Resp())
    assert (await _call(model="qwen3.8-27b"))[0] == "ok"


@pytest.mark.asyncio
async def test_an_answer_resets_the_timeouts(env, monkeypatch, clock):
    seen = _scripted(monkeypatch, _read_timeout(), _read_timeout(), _Resp(), _read_timeout(), _read_timeout(), _Resp())
    await _call()
    await _call()
    assert len(seen) == 6


# --- report -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_run_log_warns_as_429s_climb_and_sums_them_up(env, monkeypatch, clock):
    monkeypatch.setattr(llm_gate, "RATE_WARN_COUNT", 3)
    _scripted(monkeypatch, _rate_limited(7), _rate_limited(), _rate_limited(9), _read_timeout(), _Resp())
    trace = Trace()
    with bind_trace(trace):
        await _call()
    warned = [e for e in trace.events if e.get("type") == "log" and e.get("level") == "WARNING"]
    assert len(warned) == 1 and "3 calls with 429" in warned[0]["message"]
    assert llm_gate.summary(trace) == (
        "LLM calls this run: llmao: 3 rate limited (Retry-After on 2, 7-9s), 1 timeouts")


def test_nothing_to_report_is_no_line():
    assert llm_gate.summary(Trace()) is None


# --- llmao's two kinds of 429 ------------------------------------------------
#
# LiteLLM's key limiter sends retry-after (its window), rate_limit_type and
# reset_at; llmao labels a full model x-llmao-limit: model.

def _key_limited(retry_after=60, reset_in=None, kind="tokens"):
    e = _rate_limited()
    h = {"retry-after": str(retry_after), "rate_limit_type": kind}
    if reset_in is not None:
        from datetime import datetime, timezone
        h["reset_at"] = datetime.fromtimestamp(llm_gate.now() + reset_in, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    e.litellm_response_headers = h
    return e


def _model_full(retry_after=15):
    e = _rate_limited()
    e.litellm_response_headers = {"x-llmao-limit": "model", "retry-after": str(retry_after)}
    return e


def test_a_429_says_which_limit():
    assert llm_gate.limit_kind(_key_limited()) == "key"
    assert llm_gate.limit_kind(_model_full()) == "model"
    assert llm_gate.limit_kind(_rate_limited()) == ""
    assert llm_gate.describe_429(_key_limited(kind="requests")) == "rate_limit_type requests, retry-after 60"
    assert llm_gate.describe_429(_rate_limited()) == "no limit headers"


@pytest.mark.asyncio
async def test_the_keys_limit_holds_back_every_model_on_the_key(env, monkeypatch, clock, capsys):
    seen = _scripted(monkeypatch, _key_limited(60, reset_in=75), _Resp())
    await _call()
    assert clock[0] >= 75          # reset_at, later than retry-after, wins
    assert "rate_limit_type tokens" in capsys.readouterr().out
    assert len(seen) == 2
    # Inside such a wait, a call to another model on the key waits too.
    llm_gate.note_429(PROVIDER, MODEL, llm_gate.now(), 60, kind="key")
    clock.clear()
    sent = _scripted(monkeypatch, _Resp())
    await _call(model="qwen3.8-27b")
    assert clock and clock[0] >= 60 and len(sent) == 1


@pytest.mark.asyncio
async def test_a_full_model_holds_back_only_that_model(env, monkeypatch, clock):
    _scripted(monkeypatch, _model_full(), _Resp())
    await _call()
    llm_gate.note_429(PROVIDER, MODEL, llm_gate.now(), 15, kind="model")
    clock.clear()
    _scripted(monkeypatch, _Resp())
    await _call(model="qwen3.8-27b")
    assert clock == []


@pytest.mark.asyncio
async def test_calls_in_flight_on_the_key_are_capped_across_models(env, monkeypatch):
    monkeypatch.setattr(llm_gate, "SLOT_POLL", 0.01)
    monkeypatch.setattr(llm_gate, "MAX_IN_FLIGHT_SPEC", "llmao/*=4,llmao=6")
    now, most, per = [0], [0], {}

    async def fake(**kwargs):
        m = kwargs["model"]
        now[0] += 1
        per[m] = per.get(m, 0) + 1
        most[0] = max(most[0], now[0])
        per[m + "_most"] = max(per.get(m + "_most", 0), per[m])
        await asyncio.sleep(0.03)
        now[0] -= 1
        per[m] -= 1
        return _Resp()

    monkeypatch.setattr(llm_service.litellm, "acompletion", fake)
    await asyncio.gather(*[_call(model=m) for m in ["gemma4-26b", "qwen3.8-27b"] * 6])
    assert most[0] == 6
    assert per["openai/gemma4-26b_most"] <= 4 and per["openai/qwen3.8-27b_most"] <= 4


@pytest.mark.asyncio
async def test_calls_are_paced_to_the_keys_tokens_a_minute(env, monkeypatch, clock):
    monkeypatch.setattr(llm_gate, "TOKENS_PER_MINUTE_SPEC", "llmao=100")
    monkeypatch.setattr(llm_service, "_estimate_tokens", lambda *a: 30)   # + max_tokens 10 = 40
    sent_at = []

    async def fake(**kwargs):
        sent_at.append(clock.t["now"])
        return _Resp()

    monkeypatch.setattr(llm_service.litellm, "acompletion", fake)
    for _ in range(3):
        await _call()
    # Two fit in a minute; the third waits for the first to age out.
    assert sent_at[1] == sent_at[0] and sent_at[2] - sent_at[0] >= 60


@pytest.mark.asyncio
async def test_calls_are_paced_to_the_keys_requests_a_minute(env, monkeypatch, clock):
    monkeypatch.setattr(llm_gate, "REQUESTS_PER_MINUTE_SPEC", "llmao=2")
    sent_at = []

    async def fake(**kwargs):
        sent_at.append(clock.t["now"])
        return _Resp()

    monkeypatch.setattr(llm_service.litellm, "acompletion", fake)
    for _ in range(3):
        await _call()
    assert sent_at[2] - sent_at[0] >= 60


def test_a_call_bigger_than_the_minute_goes_alone(clock):
    monkeypatch_key = "llmao@x.minute"
    assert llm_gate._reserve(monkeypatch_key, 500, 100, 0) == 0
    assert llm_gate._reserve(monkeypatch_key, 10, 100, 0) > 0


@pytest.mark.asyncio
async def test_llmao_calls_time_out_before_llmao_does(env, monkeypatch, capsys):
    seen = _scripted(monkeypatch, _Resp())
    await _call(timeout=2700)
    assert seen[0]["timeout"].read == 1750
    assert "lowered to 1750s" in capsys.readouterr().out


def test_the_summary_says_how_many_429s_were_the_keys_and_how_long_calls_were_paced():
    trace = Trace()
    with bind_trace(trace):
        llm_gate.note_429(PROVIDER, MODEL, llm_gate.now(), 60, kind="key")
        llm_gate._count(PROVIDER, "paced", 2)
        llm_gate._count(PROVIDER, "paced_seconds", 40)
    assert llm_gate.summary(trace) == ("LLM calls this run: llmao: 1 rate limited (Retry-After on 1, 60s; "
                                       "1 over the key's limits), paced 2 times for 40s")
