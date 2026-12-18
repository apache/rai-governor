"""Models served by llmao, read from llmao itself.

llmao (https://llm.apache.org, apache/tooling-llmao) says what each model is
in its models.yaml and serves the public part at /models.json: the context
window every deployment honours, whether it thinks, whether it thinks by
default, and the reasoning levels it accepts. The gateway's /v1/models says
which models this deployment's key can reach. Governor joins the two
(refresh(), at startup and every LLMAO_MODELS_REFRESH_SECONDS) and keeps no
table of its own: a model llmao adds appears here, and one it drops goes.

What stays here is how Governor talks to these models, which no catalog says:

REASONING IS THE CALLER'S DECISION, EVERY TIME. LiteLLM drops the extra keys
llmao's catalog puts in litellm_params at /model/new, so there is no
server-side default to rely on, and models that think by default (Qwen) spend
the whole budget thinking and return no content. So reasoning_effort is
declared in every model's parameters with default 'disable', and the gate in
llm_service.py translates it into chat_template_kwargs.enable_thinking.
reasoning_effort itself is never sent (supports_effort False): Qwen3.8 27B
accepts only xhigh, medium and low and 400s on "high". A model that grades
its reasoning (reasoning_effort_levels in the catalog) offers those levels,
sent inside chat_template_kwargs; turning thinking on without one runs at the
model's default, which for Qwen3.8 27B is xhigh, its maximum.

TEMPERATURE 0.0 WITH THINKING LOOPS, so every model that thinks declares
requires_nonzero_temperature_with_thinking and llm_service drops an explicit
0.0 when thinking is on.

OUTPUT SHARES THE WINDOW WITH INPUT. A model's context_window here is the
INPUT budget (_sizes): the catalog's window, less the largest output a call
may ask for (the max_tokens ceiling), less a margin for token-count error.
The catalog's window is llmao's contract, so it is the serving limit, not
the model card's maximum. served_window and token_margin are kept too, so
get_input_budget() can size a call by the max_tokens it actually sends.

WHEN PROBING, READ THE RIGHT FIELD. litellm returns reasoning as
`reasoning_content`, and duplicates it under
`provider_specific_fields.reasoning`. Reading `message.reasoning` reports
zero every time and looks exactly like a successfully disabled model.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)

# Reasoning levels in rising order, for the choices a model offers.
_LEVEL_ORDER = ("minimal", "low", "medium", "high", "xhigh")


def _params(window, default_max_tokens, thinking_levels=()):
    """Parameter spec for one model.

    max_tokens' ceiling is that model's own served window -- a shared ceiling
    would let a caller request more output than the model can produce, which
    vLLM rejects at request time. The default is deliberately well under the
    window so the prompt always has room.
    """
    return {
        "temperature": {
            "type": "float",
            "default": 0.0,
            "min": 0.0,
            "max": 2.0,
            # 0.0 is right with thinking OFF. With thinking ON it causes
            # repetition loops, so llm_service drops an explicit 0.0 then
            # (requires_nonzero_temperature_with_thinking).
            "description": "Randomness. 0 for deterministic classification work (ignored when thinking is on).",
        },
        "top_p": {
            "type": "float",
            "default": 1.0,
            "min": 0.0,
            "max": 1.0,
            "description": "Nucleus sampling",
        },
        # Declared so a tier can CHOOSE. Without this key in the params
        # dict, the gate in llm_service.py pops it with a fallback of
        # 'disable' -- which means every call sends enable_thinking=false and
        # no tier can ever turn reasoning on.
        #
        # Binary, deliberately. vLLM's enable_thinking is a boolean and the
        # gate translates anything non-'disable' into true. Offering
        # low/medium/high would imply gradation this transport cannot
        # Default 'disable' rather than deferring to the model, because there
        # is nothing to defer TO. LiteLLM drops extra keys from
        # litellm_params at /model/new, so llmao's catalog cannot set a
        # per-model default; /model/info reads back with only `model` and
        # `api_base`. Deferring would mean each model's own behaviour, and
        # two of three are unusable that way. Measured, "what is 17 x 23":
        #
        #     gemma4-26b    thinks only when asked  ->  fine
        #     qwen3.8-27b   thinks by default       ->    5c of content
        #     qwen3-8b      thinks by default       ->    0c of content
        #
        # A model that grades its reasoning offers those levels here too.
        # 'enable' means "on, at the model's own default" -- which on
        # qwen3.8-27b is xhigh, its MAXIMUM, so naming a level is usually
        # what you want. See that model's thinking_levels for the numbers.
        "reasoning_effort": {
            "type": "choice",
            "default": "disable",
            "choices": ["disable", "enable", *thinking_levels],
            "description": (
                "Reasoning. 'disable' sends "
                "chat_template_kwargs.enable_thinking=false; 'enable' sends "
                "true at the model's own default level. A named level is "
                "sent as chat_template_kwargs.reasoning_effort alongside it, "
                "on models that grade it."
            ),
        },
        "max_tokens": {
            "type": "integer",
            "default": default_max_tokens,
            "min": 1,
            # Output shares the served context window with the input, so no
            # single call can ask for the whole window as output.
            "max": window,
            "description": "Maximum tokens in response (shares the window with input)",
        },
    }


def _margin(window: int) -> int:
    """Tokens kept back for token-count error: litellm counts llmao's models
    with OpenAI's tokenizer, not theirs."""
    return 2048 if window >= 32768 else window // 16


def _sizes(window: int):
    """(input budget, max_tokens ceiling, default max_tokens) for a served window.

    The input budget (context_window) keeps room for a typical long answer:
    32k on a large window, a fifth of a small one, plus the margin for
    token-count error. For 131,072 that is 96,000 of input; for 40,960,
    30,000.

    The ceiling is the most a call may ask for. On a large window it is that
    same 32k. On a small one it is half the window, more than the budget
    keeps room for: a call that needs a long answer from a small model (a
    code inventory of one large file) may ask for it and give up input,
    which get_input_budget() works out for it. An agent that fills
    context_window and asks for more than a fifth of a small window will
    overflow it.
    """
    reserve = 32768 if window >= 65536 else max(1, window // 5)
    ceiling = reserve if window >= 65536 else max(reserve, window // 2)
    margin = _margin(window)
    budget = window - reserve - margin
    if budget >= 10000:
        budget -= budget % 1000
    default = 16384 if window >= 65536 else max(1, reserve // 4)
    return max(1, budget), ceiling, default


def _levels(row: Dict[str, Any]):
    got = [str(x) for x in (row.get("reasoning_effort_levels") or [])]
    return sorted(got, key=lambda x: (_LEVEL_ORDER.index(x) if x in _LEVEL_ORDER else len(_LEVEL_ORDER), x))


def entry(row: Dict[str, Any], served_window: Optional[int] = None) -> Dict[str, Any]:
    """Governor's config for one llmao model, from its catalog row.

    ``served_window``: what the gateway's /v1/models reports; the smaller of
    it and the catalog's window counts. A model the catalog doesn't describe
    is treated as thinking by default, so calls send enable_thinking=false.
    """
    window = int(row.get("context_window") or 0) or int(served_window or 0) or 8192
    if served_window:
        window = min(window, int(served_window))
    budget, ceiling, default = _sizes(window)
    thinks = bool(row.get("supports_thinking", True))
    levels = _levels(row)
    cfg: Dict[str, Any] = {
        "returns_thoughts": bool(row.get("thinks_by_default", True)),
        "supports_effort": False,
        "supports_thinking": thinks,
        "context_window": budget,
        # For get_input_budget(): the window llmao serves and the margin, so
        # a call's input can be sized from the output it actually asks for
        # rather than the largest any call may.
        "served_window": window,
        "token_margin": _margin(window),
        "parameters": _params(ceiling, default, levels),
    }
    # Long requests the model admits at once (the Models page's "5 long
    # requests at once"), when the catalog says: services/llm_gate keeps
    # Governor's calls in flight to it within that.
    admits = row.get("max_in_flight", row.get("concurrency"))
    if isinstance(admits, int) and not isinstance(admits, bool) and admits > 0:
        cfg["max_in_flight"] = admits
    if thinks:
        cfg["requires_nonzero_temperature_with_thinking"] = True
    if levels:
        cfg["thinking_levels"] = levels
    return cfg


def _urls():
    base = (os.getenv("LLMAO_API_BASE") or "").rstrip("/")
    root = base[:-3] if base.endswith("/v1") else base
    return base, os.getenv("LLMAO_CATALOG_URL") or f"{root}/models.json"


# The last catalog read, kept when a later read fails: /v1/models can answer
# while the portal that serves /models.json is restarting.
_last_rows: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()

# Asks of /v1/models in a row that failed, and of /models.json. While they
# fail, refresh_wait() spaces the asks out and only the first failure of a
# run of them is a warning: one unreachable llmao logged "could not list
# models" 322 times in one ASVS run.
_failed = {"models": 0, "catalog": 0}
REFRESH_MAX_WAIT = float(os.getenv("LLMAO_MODELS_REFRESH_MAX_SECONDS", "900"))


def refresh_wait(every: float, have_models: bool = True) -> float:
    """Seconds until the next ask: ``every``, doubling while asks fail, but
    never longer than ``every`` while Governor has no llmao models at all
    (started while llmao was down): until it asks again, none can be used."""
    with _lock:
        n = _failed["models"]
    if n == 0 or not have_models:
        return every
    return min(REFRESH_MAX_WAIT, every * (2 ** n))


def _ask_failed(which: str, msg: str, *args) -> None:
    with _lock:
        _failed[which] += 1
        n = _failed[which]
    if n == 1:
        logger.warning(msg + "; asking less often until it answers", *args)
    else:
        logger.debug(msg + " (%d in a row)", *args, n)


def _ask_answered(which: str, what: str) -> None:
    with _lock:
        n, _failed[which] = _failed[which], 0
    if n:
        logger.warning("llmao: %s answered again after %d failed asks", what, n)


def fetch(transport: Optional[httpx.BaseTransport] = None) -> Optional[Dict[str, Dict[str, Any]]]:
    """The llmao models this deployment's key can reach, as Governor entries.

    None when the gateway can't be asked (not configured, or /v1/models
    failed): keep what there is.
    """
    base, catalog_url = _urls()
    key = os.getenv("LLMAO_API_KEY")
    if not base or not key:
        return None
    with httpx.Client(transport=transport, timeout=10.0) as client:
        try:
            r = client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
            r.raise_for_status()
            served = {m["id"]: m.get("max_input_tokens") for m in r.json().get("data") or [] if m.get("id")}
        except Exception as e:
            _ask_failed("models", "llmao: could not list models at %s/models: %s", base, e)
            return None
        _ask_answered("models", f"{base}/models")
        try:
            c = client.get(catalog_url)
            c.raise_for_status()
            rows = {str(m["model_name"]): m for m in c.json().get("models") or [] if m.get("model_name")}
            with _lock:
                _last_rows.clear()
                _last_rows.update(rows)
            _ask_answered("catalog", catalog_url)
        except Exception as e:
            with _lock:
                rows = dict(_last_rows)
            _ask_failed("catalog", "llmao: could not read the catalog at %s (%s); %s", catalog_url, e,
                        "using the last one read" if rows else "models get safe defaults")
    missing = sorted(set(served) - set(rows))
    if missing and rows:
        logger.warning("llmao: not in the catalog, given safe defaults: %s", ", ".join(missing))
    return {name: entry(rows.get(name, {}), served_window) for name, served_window in sorted(served.items())}


def refresh(provider: Dict[str, Any], transport: Optional[httpx.BaseTransport] = None) -> bool:
    """Replace provider["models"] with what llmao says now. False, and the
    models kept as they were, when llmao couldn't be asked. One assignment,
    so a reader never sees a half-built dict."""
    try:
        from services import llm_gate
        if llm_gate.is_open("llmao"):
            # Calls already found llmao unreachable; asking again only adds
            # another timeout. Counts as a failed ask.
            _ask_failed("models", "llmao: not asking for models while calls to it fail at once")
            return False
    except Exception:
        pass
    try:
        got = fetch(transport)
    except Exception as e:  # never let a refresh take the app down
        logger.warning("llmao: model refresh failed: %s", e)
        return False
    if got is None:
        return False
    provider["models"] = got
    return True


# Filled by refresh(); empty until llmao has been asked.
models: Dict[str, Dict[str, Any]] = {}
