"""What stands between Governor's LLM calls and a provider's limits.

llmao blocked this host after it ignored 2,500 rate-limited (429) answers:
every call retried a 429 on its own, quickly, without reading Retry-After,
and a dozen calls aimed at a model that admits five did so at once. This
module makes the calls to one model behave as one client:

- **In flight.** At most ``max_in_flight(provider, model)`` calls to a model
  at once, across every worker process on this host. The rest wait here,
  not at the provider.
- **429.** One 429 makes every call to that model wait: Retry-After when the
  provider sends it, and never less than a backoff that starts at
  LLM_RATE_LIMIT_FIRST_WAIT_SECONDS and doubles to
  LLM_RATE_LIMIT_MAX_WAIT_SECONDS. A 429 to a request sent before the wait
  began doesn't lengthen it: that's the same burst answering late.
- **Breakers.** LLM_CIRCUIT_FAILURES connection failures in a row to a
  provider, or timeouts in a row from a model, and calls to it fail at once
  for LLM_CIRCUIT_COOLDOWN_SECONDS, with an error that says which.
- **Report.** 429s, Retry-After values, timeouts, connection failures and
  time spent queued are counted per provider on the run's trace, and the
  run log warns when 429s climb.

State lives in small files under LLM_GATE_DIR, shared by the worker
processes of one host: slots are ``flock``s, which the kernel releases if a
worker dies; backoffs and breakers are JSON written whole under a lock.
Several hosts calling one provider would each keep their own count.
"""

from __future__ import annotations

import asyncio
import email.utils
import fcntl
import json
import os
import random
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Optional

GATE_DIR = os.getenv("LLM_GATE_DIR", "/tmp/governor-llm-gate")
RATE_LIMIT_FIRST_WAIT = float(os.getenv("LLM_RATE_LIMIT_FIRST_WAIT_SECONDS", "15"))
RATE_LIMIT_MAX_WAIT = float(os.getenv("LLM_RATE_LIMIT_MAX_WAIT_SECONDS", "300"))
# How long one call may spend waiting out 429s, its own and its model's,
# before it gives up.
RATE_LIMIT_WINDOW = float(os.getenv("LLM_RATE_LIMIT_WINDOW_SECONDS", "600"))
CIRCUIT_FAILURES = int(os.getenv("LLM_CIRCUIT_FAILURES", "3"))
CIRCUIT_COOLDOWN = float(os.getenv("LLM_CIRCUIT_COOLDOWN_SECONDS", "120"))
# "provider/model=N" or "provider/*=N", comma separated; 0 is no cap. A
# model's own entry wins, then what its provider's catalog publishes
# (model config "max_in_flight"), then the provider's wildcard.
MAX_IN_FLIGHT_SPEC = os.getenv("LLM_MAX_IN_FLIGHT", "llmao/*=4")
# Warn in the run log when a run sees this many 429s from one provider
# within RATE_WARN_SPAN seconds.
RATE_WARN_COUNT = int(os.getenv("LLM_429_WARN_COUNT", "20"))
RATE_WARN_SPAN = 300.0
SLOT_POLL = 0.5


def now() -> float:
    """Wall-clock seconds; one place, so tests can move it."""
    return time.time()


class ProviderUnavailable(RuntimeError):
    """Calls to a provider or model fail at once: it can't be reached, or it
    stopped answering. Not retried by the call that raises it."""


# --- shared state -------------------------------------------------------------

def _name(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", key)


def _path(key: str, suffix: str) -> str:
    os.makedirs(GATE_DIR, exist_ok=True)
    return os.path.join(GATE_DIR, f"{_name(key)}.{suffix}")


@contextmanager
def _locked(key: str):
    with open(_path(key, "lock"), "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _read(key: str) -> Dict[str, Any]:
    try:
        with open(_path(key, "json")) as f:
            got = json.load(f)
            return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(key: str, state: Dict[str, Any]) -> None:
    path = _path(key, "json")
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M:%S UTC")


# --- in flight ----------------------------------------------------------------

def _spec() -> Dict[str, int]:
    out = {}
    for part in MAX_IN_FLIGHT_SPEC.split(","):
        key, _, n = part.strip().partition("=")
        if key and n.strip().isdigit():
            out[key.strip()] = int(n)
    return out


def max_in_flight(provider: str, model: str, model_config: Optional[Dict[str, Any]] = None) -> int:
    spec = _spec()
    if f"{provider}/{model}" in spec:
        return spec[f"{provider}/{model}"]
    published = (model_config or {}).get("max_in_flight")
    if isinstance(published, int) and published > 0:
        return published
    return spec.get(f"{provider}/*", 0)


class Slot:
    """One of a model's in-flight places, held until release()."""

    def __init__(self, f=None):
        self._f = f

    def release(self) -> None:
        if self._f is not None:
            try:
                fcntl.flock(self._f, fcntl.LOCK_UN)
            finally:
                self._f.close()
                self._f = None


def _try_slot(key: str, limit: int) -> Optional[Slot]:
    for i in random.sample(range(limit), limit):
        f = open(_path(key, f"slot{i}"), "a+")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return Slot(f)
        except BlockingIOError:
            f.close()
    return None


async def take_slot(provider: str, model: str, limit: int) -> Slot:
    """A place among the model's ``limit`` calls in flight; waits for one."""
    if limit <= 0:
        return Slot()
    key = f"{provider}/{model}"
    got = _try_slot(key, limit)
    if got is not None:
        return got
    started = time.monotonic()
    print(f"  {key}: {limit} calls already in flight; this one waits its turn", flush=True)
    from services.cancel_token import check_should_stop
    while got is None:
        check_should_stop()
        await asyncio.sleep(SLOT_POLL * random.uniform(0.5, 1.5))
        got = _try_slot(key, limit)
    waited = time.monotonic() - started
    _count(provider, "queued", 1)
    _count(provider, "queued_seconds", waited)
    return got


# --- 429 ----------------------------------------------------------------------

def retry_after(exc: BaseException) -> Optional[float]:
    """Seconds the provider asked for in Retry-After, seconds or an HTTP date."""
    headers = getattr(exc, "litellm_response_headers", None)
    if not headers:
        headers = getattr(getattr(exc, "response", None), "headers", None)
    if not headers:
        return None
    try:
        value = next((v for k, v in dict(headers).items() if str(k).lower() == "retry-after"), None)
    except Exception:
        return None
    if value is None:
        return None
    value = str(value).strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def backoff(level: int) -> float:
    """The wait after the ``level``-th 429 in a row (1, 2, ...), with jitter."""
    base = min(RATE_LIMIT_MAX_WAIT, RATE_LIMIT_FIRST_WAIT * (2 ** max(0, level - 1)))
    return min(RATE_LIMIT_MAX_WAIT, base * random.uniform(1.0, 1.25))


def _backoff_key(provider: str, model: str, who: str = "") -> str:
    """A 429 binds the key that got it: Governor's own key is every run's,
    a user's own key is theirs alone (``who``, a hash of it)."""
    return f"{provider}/{model}" + (f"@{who}" if who else "")


def note_429(provider: str, model: str, sent_at: float, asked: Optional[float], who: str = "") -> float:
    """Record a 429 to a request sent at ``sent_at`` (now()); returns
    when calls to the model may go again (now())."""
    key = _backoff_key(provider, model, who)
    t = now()
    with _locked(key):
        s = _read(key)
        level = int(s.get("level") or 0)
        until = float(s.get("until") or 0)
        if sent_at >= float(s.get("set_at") or 0):
            # A new 429, not the rest of the last burst: wait longer.
            level += 1
            until = max(until, t + max(asked or 0.0, backoff(level)))
            _write(key, {**s, "level": level, "until": until, "set_at": t})
        elif asked and t + asked > until:
            # The rest of the burst; only a longer Retry-After moves the wait.
            until = t + asked
            _write(key, {**s, "until": until})
    _count(provider, "rate_limited", 1)
    _count(provider, "retry_after" if asked is not None else "retry_after_missing", asked if asked is not None else 1)
    _rate_warning(provider, key)
    return until


def note_ok(provider: str, model: str, who: str = "") -> None:
    """A call to the model was answered: its 429 streak and timeouts end, and
    so do its provider's connection failures."""
    for key in (_backoff_key(provider, model, who), f"model:{provider}/{model}", f"provider:{provider}"):
        s = _read(key)
        if s.get("level") or s.get("failures"):
            with _locked(key):
                s = _read(key)
                _write(key, {**s, "level": 0, "failures": 0})


def model_wait(provider: str, model: str, who: str = "") -> float:
    """Seconds until calls to the model may go again; 0 when they may now."""
    return max(0.0, float(_read(_backoff_key(provider, model, who)).get("until") or 0) - now())


# --- breakers -----------------------------------------------------------------

def _breaker_key(provider: str, model: Optional[str]) -> str:
    return f"model:{provider}/{model}" if model else f"provider:{provider}"


def check(provider: str, model: str) -> None:
    """Raise ProviderUnavailable while the provider's or the model's breaker is open."""
    t = now()
    for key in (_breaker_key(provider, None), _breaker_key(provider, model)):
        s = _read(key)
        if float(s.get("open_until") or 0) > t:
            raise ProviderUnavailable(f"{s.get('reason')}; calls fail at once until {_utc(s['open_until'])}")


def is_open(provider: str) -> bool:
    return float(_read(_breaker_key(provider, None)).get("open_until") or 0) > now()


def note_failure(provider: str, model: Optional[str], detail: str) -> Optional[str]:
    """One more connection failure (model None) or timeout (model given) in a
    row. Returns the breaker's reason when this opens it, or it is open."""
    key = _breaker_key(provider, model)
    t = now()
    with _locked(key):
        s = _read(key)
        failures = int(s.get("failures") or 0) + 1
        if float(s.get("open_until") or 0) > t:
            _write(key, {**s, "failures": failures})
            return s.get("reason")
        reason = None
        if failures >= CIRCUIT_FAILURES:
            reason = (f"cannot reach {provider} ({failures} connection failures in a row: {detail})"
                      if model is None else
                      f"{provider}/{model} is not answering ({failures} timeouts in a row)")
            s = {**s, "open_until": t + CIRCUIT_COOLDOWN, "reason": reason}
        _write(key, {**s, "failures": failures})
    _count(provider, "connect_failures" if model is None else "timeouts", 1)
    if reason:
        print(f"  {reason}; calls to it fail at once for {CIRCUIT_COOLDOWN:.0f}s", flush=True)
        _server_log("llm_breaker_open", reason, provider)
    return reason


def note_reachable(provider: str) -> None:
    """The provider answered (any HTTP status): its connection failures end."""
    key = _breaker_key(provider, None)
    if _read(key).get("failures"):
        with _locked(key):
            _write(key, {**_read(key), "failures": 0})


_CONNECT_NAMES = frozenset({
    "ConnectTimeout", "ConnectError", "ConnectionTimeoutError",
    "ClientConnectorError", "ClientConnectorDNSError", "ConnectionRefusedError",
    "gaierror",
})


def is_connect_failure(exc: BaseException) -> bool:
    """The request never reached the provider: refused, dropped (a firewall's
    DROP looks like this) or not resolved. httpx and aiohttp name it in the
    exception chain; litellm wraps it as Timeout or InternalServerError."""
    seen = 0
    c: Optional[BaseException] = exc
    while c is not None and seen < 12:
        if type(c).__name__ in _CONNECT_NAMES:
            return True
        c = c.__cause__ or c.__context__
        seen += 1
    return False


# --- report -------------------------------------------------------------------

_lock = threading.Lock()


def _pressure(trace) -> Dict[str, Dict[str, Any]]:
    got = getattr(trace, "llm_pressure", None)
    if got is None:
        got = {}
        trace.llm_pressure = got
    return got


def _count(provider: str, what: str, n: float) -> None:
    from services.agent_trace import get_current_trace
    trace = get_current_trace()
    if trace is None:
        return
    with _lock:
        p = _pressure(trace).setdefault(provider, {})
        if what == "retry_after":
            p.setdefault("retry_after", []).append(round(n, 1))
        else:
            p[what] = p.get(what, 0) + n


def _rate_warning(provider: str, key: str) -> None:
    from services.agent_trace import get_current_trace
    trace = get_current_trace()
    if trace is None:
        return
    now = time.monotonic()
    with _lock:
        p = _pressure(trace).setdefault(provider, {})
        recent = p.setdefault("_recent", deque())
        recent.append(now)
        while recent and now - recent[0] > RATE_WARN_SPAN:
            recent.popleft()
        if len(recent) < RATE_WARN_COUNT or now - p.get("_warned", -1e9) < RATE_WARN_SPAN:
            return
        p["_warned"] = now
        n, total = len(recent), p.get("rate_limited", 0)
    msg = (f"{provider} answered {n} calls with 429 (rate limited) in the last "
           f"{RATE_WARN_SPAN / 60:.0f} minutes, {total:.0f} this run; calls to {key} are backing off. "
           f"llmao blocks a host that ignores 2,500.")
    trace.log(level="WARNING", message=msg, logger_name="llm_gate")
    _server_log("llm_rate_limited", msg, provider, level="WARNING")


def summary(trace) -> Optional[str]:
    """One line on what the run met from its providers, or None if nothing."""
    p = getattr(trace, "llm_pressure", None) or {}
    parts = []
    for provider, c in sorted(p.items()):
        bits = []
        if c.get("rate_limited"):
            ra = c.get("retry_after") or []
            span = (f"{min(ra):g}s" if min(ra) == max(ra) else f"{min(ra):g}-{max(ra):g}s") if ra else ""
            asked = f"Retry-After on {len(ra)}" + (f", {span}" if span else "")
            bits.append(f"{c['rate_limited']:.0f} rate limited ({asked})")
        if c.get("timeouts"):
            bits.append(f"{c['timeouts']:.0f} timeouts")
        if c.get("connect_failures"):
            bits.append(f"{c['connect_failures']:.0f} connection failures")
        if c.get("queued"):
            bits.append(f"queued {c['queued']:.0f} times for {c.get('queued_seconds', 0):.0f}s")
        if bits:
            parts.append(f"{provider}: " + ", ".join(bits))
    return ("LLM calls this run: " + "; ".join(parts)) if parts else None


def _server_log(event: str, msg: str, provider: str, level: str = "WARNING") -> None:
    try:
        from services.observability_service import get_observability_service
        get_observability_service().log(event_type=event, message=msg, level=level,
                                        metadata={"provider": provider})
    except Exception:
        pass


def connect_detail(exc: BaseException, connect_timeout: float) -> str:
    """How the connection failed, in a few words."""
    seen, c = 0, exc
    while c is not None and seen < 12:
        name = type(c).__name__
        if name in ("ConnectTimeout", "ConnectionTimeoutError"):
            return f"no connection within {connect_timeout:g}s"
        if name == "ConnectionRefusedError":
            return "connection refused"
        if name in ("gaierror", "ClientConnectorDNSError"):
            return "host not found"
        c = c.__cause__ or c.__context__
        seen += 1
    return "could not connect"
