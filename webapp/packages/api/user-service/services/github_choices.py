"""A workload's dropdown listed live from a folder of a public GitHub repository.

``apache/magpie/skills@main`` offers the names in that folder at that branch,
so the list follows the repository without republishing the workload. The
folder is the admin's choice; the request carries no token, so only public
repositories work.

Lists are kept for CACHE_SECONDS per worker (GitHub allows 60 requests an
hour without a token). When GitHub can't be reached the last list still
serves, and before there is one, the choices typed on the workload.
"""

from __future__ import annotations

import fnmatch
import re
import threading
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

CACHE_SECONDS = 600
RETRY_SECONDS = 60
TIMEOUT_SECONDS = 5
MAX_CHOICES = 1000

_SEG = r"[A-Za-z0-9._][A-Za-z0-9._-]*"
SPEC_RE = re.compile(rf"\A({_SEG}/{_SEG})/({_SEG}(?:/{_SEG})*)(?:@([A-Za-z0-9][A-Za-z0-9._/-]{{0,199}}))?\Z")
_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")

_lock = threading.Lock()
# spec -> (when to ask again, names or None)
_cache: Dict[str, Tuple[float, Optional[List[str]]]] = {}


def check_spec(spec: str) -> str:
    spec = (spec or "").strip()
    if not SPEC_RE.match(spec) or ".." in spec or "//" in spec:
        raise ValueError("a folder to list is written owner/repo/folder@branch")
    return spec


def _fetch(spec: str) -> List[str]:
    repo, path, ref = SPEC_RE.match(spec).groups()
    r = httpx.get(
        f"https://api.github.com/repos/{repo}/contents/{quote(path)}",
        params={"ref": ref} if ref else None,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "governor"},
        timeout=TIMEOUT_SECONDS, follow_redirects=False,
    )
    r.raise_for_status()
    body = r.json()
    if not isinstance(body, list):
        raise ValueError(f"{spec} is not a folder")
    # Folders, and links to them, count; loose files such as a README don't.
    names = [e["name"] for e in body
             if e.get("type") in ("dir", "symlink") and _NAME_RE.match(e.get("name") or "")]
    return sorted(names)[:MAX_CHOICES]


def names(spec: str) -> Optional[List[str]]:
    """The folder's entries, or None when they have never been readable."""
    with _lock:
        until, known = _cache.get(spec, (0.0, None))
        if time.monotonic() < until:
            return known
        # Others keep the old list while this call asks.
        _cache[spec] = (time.monotonic() + RETRY_SECONDS, known)
    try:
        fresh = _fetch(spec)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        print(f"workload choices: {spec} not read ({type(e).__name__})", flush=True)
        return known
    with _lock:
        _cache[spec] = (time.monotonic() + CACHE_SECONDS, fresh)
    return fresh


def choices_for(i) -> List[str]:
    """What a choice input offers now."""
    if not i.choices_from:
        return list(i.choices)
    live = names(i.choices_from)
    if live is None:
        return list(i.choices)
    return [n for n in live if not any(fnmatch.fnmatchcase(n, pat) for pat in i.choices_exclude)]


def clear_cache() -> None:
    with _lock:
        _cache.clear()
