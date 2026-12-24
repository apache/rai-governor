"""Proposals: actions on GitHub that a workload run suggests and a person approves.

A run for a project returns ``result["proposals"]``. Each is recorded for the
project, shown under the run's report and on the project's Findings page, and
posted to GitHub only when someone on the project's PMC approves it. The run
never holds a token that can write: Governor posts with one the project's PMC
or a site admin saved (services.workload_service.project_posting_token).

    {"op": "comment", "repo": "apache/x", "number": 12, "body": "...",
     "key": "apache/x#12:comment", "group": "NEEDS-INFO", "why": "...",
     "checks": [], "item_updated_at": "2026-12-01T10:00:00Z", ...}

Ops Governor can post are services.github_writer.OPS; ``text`` is something
to copy (an email, a command), never posted.

One proposal per (project, workload, source, key): a later run updates it
in place, so a nightly run doesn't pile up copies. One that was posted or
skipped isn't proposed again for REPEAT_DAYS days, however the run words it.
"""

from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from services import github_writer as gw
from services import workload_service as ws

PROPOSALS_DB = "proposals"

TEXT_OP = "text"
OPS = gw.OPS + (TEXT_OP,)
STATUSES = ("pending", "applying", "applied", "dismissed", "failed")

MAX_PER_RUN = 200
MAX_PER_REQUEST = 50
# Not proposed again for this long once posted or skipped. By the clock, not
# by whether the issue changed: our own comment changes it.
REPEAT_DAYS = 30
MAX_DECIDED = 200

_claim = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(v: Any, limit: int) -> str:
    return v.strip()[:limit] if isinstance(v, str) else ""


def _strings(v: Any, each: int, most: int) -> List[str]:
    out = [x.strip()[:each] for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []
    return list(dict.fromkeys(out))[:most]


def _strip(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in doc.items() if not k.startswith("_")}


def _content_hash(p: Dict[str, Any]) -> str:
    parts = [p.get("op"), p.get("body"), p.get("labels"), p.get("reviewers"), p.get("issue_title"),
             p.get("close_reason"), p.get("review_event")]
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:20]


# --- what a run may propose ----------------------------------------------------

def clean(raw: Any) -> Optional[Dict[str, Any]]:
    """One proposal from a run's result, checked and cut to size; None when
    it isn't one. A run's result is data from a model: nothing in it is
    trusted beyond these fields."""
    if not isinstance(raw, dict) or raw.get("op") not in OPS:
        return None
    op, repo = raw["op"], _text(raw.get("repo"), 140)
    if not gw.REPO_RE.match(repo):
        return None
    number = raw.get("number")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        number = None
    if op in gw.ON_ITEM and number is None:
        return None
    body = raw.get("body").strip() if isinstance(raw.get("body"), str) else ""
    if len(body) > gw.MAX_BODY:
        return None
    labels = _strings(raw.get("labels"), 50, 10)
    people = [x.lstrip("@") for x in _strings(raw.get("reviewers"), 40, 5)]
    if any(not gw.LOGIN_RE.match(x) for x in people):
        return None
    issue_title = _text(raw.get("issue_title"), 256)
    if (op in ("comment", "review", TEXT_OP) and not body) or (op in ("add_labels", "remove_labels") and not labels) \
            or (op in ("request_review", "assign") and not people) or (op == "new_issue" and not (issue_title and body)):
        return None
    event = raw.get("review_event") or "comment"
    if op == "review" and event not in gw.REVIEW_EVENTS:
        return None
    url = _text(raw.get("url"), 300)
    if not url.lower().startswith(f"https://github.com/{repo}/".lower()):
        url = f"https://github.com/{repo}/issues/{number}" if number else f"https://github.com/{repo}"
    key = _text(raw.get("key"), 200) or (
        f"{repo}#{number}:{op}" if number else f"{repo}:{op}:{hashlib.sha256((issue_title or body).encode()).hexdigest()[:12]}")
    return {
        "op": op, "repo": repo, "number": number, "key": key, "url": url,
        "title": _text(raw.get("title"), 300), "body": body, "labels": labels, "reviewers": people,
        "issue_title": issue_title,
        "close_reason": raw.get("close_reason") if raw.get("close_reason") in ("completed", "not_planned") else None,
        "review_event": event if op == "review" else None,
        "group": _text(raw.get("group"), 80), "why": _text(raw.get("why"), 2000),
        "confidence": raw.get("confidence") if raw.get("confidence") in ("high", "medium", "low") else None,
        "checks": _strings(raw.get("checks"), 300, 10),
        "item_updated_at": _text(raw.get("item_updated_at"), 40) or None,
    }


def repo_allowed(db, project: str, workload_id: Optional[str], repo: str) -> bool:
    """Whether a repository is one this project may act on through this
    workload: the same rule as a repository input (the admin's list for the
    project, or else ASF naming)."""
    try:
        w = ws.get_workload(db, workload_id or "")
    except HTTPException:
        return False
    return ws.repo_allowed(w, project, repo)


def _doc_id(project: str, workload_id: str, source: str, key: str) -> str:
    return hashlib.sha256("\n".join((project, workload_id, source, key)).encode()).hexdigest()[:40]


def _same_ask(old: Dict[str, Any], p: Dict[str, Any]) -> bool:
    """Whether a new draft asks for what was already decided. Wording varies
    from run to run and doesn't count; which labels or people does."""
    return all(sorted(old.get(k) or []) == sorted(p.get(k) or []) for k in ("labels", "reviewers")) \
        and (old.get("review_event") == p.get("review_event"))


def _seen_by(doc: Dict[str, Any], run_id: str) -> List[str]:
    return [*[r for r in doc.get("runs") or [] if r != run_id], run_id][-50:]


def _record_one(db, record, source: str, since: str, item: Any) -> str:
    """Record one proposal; says what became of it."""
    project, workload_id = record.project, record.workload_id
    p = clean(item)
    if p is None or not repo_allowed(db, project, workload_id, p["repo"]):
        return "refused"
    pid = _doc_id(project, workload_id, source, p["key"])
    h = _content_hash(p)
    try:
        old = db.get(PROPOSALS_DB, pid)
    except HTTPException as e:
        if e.status_code != 404:
            raise
        old = None
    now = _now()
    if old is None:
        doc = {**p, "id": pid, "project": project, "workload_id": workload_id, "source": source, "status": "pending",
               "content_hash": h, "run_id": record.run_id, "runs": [record.run_id],
               "created_at": now, "updated_at": now, "seen": 1}
        outcome = "new"
    else:
        old = _settle(dict(old))
        status = old.get("status")
        doc = dict(old)
        doc.update(runs=_seen_by(old, record.run_id), seen=int(old.get("seen") or 1) + 1)
        if status == "applying":
            return "unchanged"
        if status in ("applied", "dismissed") and (old.get("decided_at") or "") >= since and _same_ask(old, p):
            # The run's page still shows it, with what was decided.
            db.save(PROPOSALS_DB, pid, doc)
            return "suppressed"
        if status == "failed" and old.get("partial"):
            # It may be on GitHub already: the warning stays until a person decides.
            db.save(PROPOSALS_DB, pid, doc)
            return "unchanged"
        if status in ("applied", "dismissed"):
            doc["previous"] = {k: old.get(k) for k in ("status", "decided_by", "decided_at", "result_url") if old.get(k)}
            for k in ("decided_by", "decided_at", "result_url", "result_note", "later", "edited_by"):
                doc.pop(k, None)
        # A person's edit survives while the run keeps drafting the same thing.
        keep_edit = doc.get("edited_by") and h == old.get("content_hash")
        doc.update({**p, "status": "pending", "content_hash": h, "run_id": record.run_id, "updated_at": now})
        if keep_edit:
            doc["body"] = old.get("body")
        else:
            doc.pop("edited_by", None)
        doc.pop("error", None)
        doc.pop("changed", None)
        outcome = "unchanged" if status == "pending" and h == old.get("content_hash") else "updated"
    db.save(PROPOSALS_DB, pid, doc)
    return outcome


def record_from_run(db, record, result: Any) -> Dict[str, int]:
    """Record a finished run's proposals for its project. Counts what
    happened. Posts nothing."""
    result = result if isinstance(result, dict) else {}
    raw = result.get("proposals")
    counts = {"new": 0, "updated": 0, "unchanged": 0, "suppressed": 0, "refused": 0}
    if not (record.project and record.workload_id and isinstance(raw, list)):
        return counts
    src = result.get("source")
    # It is quoted in what gets posted, so only what a name needs.
    source = re.sub(r"[^A-Za-z0-9 _.-]", "", _text(src.get("skill") if isinstance(src, dict) else None, 80)
                    or _text(record.agent_name, 80)) or "run"
    since = (datetime.now(timezone.utc) - timedelta(days=REPEAT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for item in raw[:MAX_PER_RUN]:
        try:
            counts[_record_one(db, record, source, since, item)] += 1
        except HTTPException as e:
            if e.status_code != 409:
                raise
            counts["unchanged"] += 1   # someone is deciding it at this moment
    return counts


def token_for(db, project: str, workload_id: Optional[str], repo: str) -> str:
    try:
        return ws.project_posting_token(db, ws.get_workload(db, workload_id or ""), project, repo)
    except HTTPException:
        return ""


# --- reading and deciding --------------------------------------------------------

# A post that hasn't finished in this long was cut off (a restart, a crash).
STUCK_SECONDS = 600


def _settle(doc: Dict[str, Any]) -> Dict[str, Any]:
    """A proposal left "applying" by a worker that died becomes failed, with
    a warning: the write may or may not have reached GitHub."""
    if doc.get("status") == "applying":
        try:
            since = datetime.strptime(doc.get("applying_since") or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            stuck = (datetime.now(timezone.utc) - since).total_seconds() > STUCK_SECONDS
        except ValueError:
            stuck = True
        if stuck:
            doc.update(status="failed", partial=True,
                       error="Governor stopped while posting this, so it may or may not be on GitHub. Check there before trying again.")
    return doc


def public(doc: Dict[str, Any]) -> Dict[str, Any]:
    d = _strip(_settle(dict(doc)))
    d["postable"] = d.get("op") in gw.OPS
    d.pop("content_hash", None)
    return d


OPEN = ("pending", "applying", "failed")


def list_for(db, project: str, run: Optional[str] = None) -> Dict[str, Any]:
    """A project's proposals: those waiting, by skill and kind, and the
    latest decided. ``run``: those that run made, or made again."""
    docs = [_settle(dict(d)) for d in db.find(PROPOSALS_DB, {"project": project}, limit=None)]
    if run:
        docs = [d for d in docs if run in (d.get("runs") or [])]
    waiting = sorted((d for d in docs if d.get("status") in OPEN), key=lambda d: (
        bool(d.get("later")), d.get("source") or "", d.get("group") or "", d.get("repo") or "", d.get("number") or 0))
    decided = sorted((d for d in docs if d.get("status") in ("applied", "dismissed")),
                     key=lambda d: d.get("decided_at") or "", reverse=True)
    return {"open": [public(d) for d in waiting], "decided": [public(d) for d in decided[:MAX_DECIDED]],
            "counts": {"open": len(waiting), "decided": len(decided)}}


def waiting_counts(db, projects: Optional[List[str]] = None) -> Dict[str, int]:
    """How many proposals wait, by project (those not set aside for later).
    ``projects`` None: every project that has some."""
    if projects is None:
        docs = db.list_all(PROPOSALS_DB)
    else:
        docs = [d for p in projects for d in db.find(PROPOSALS_DB, {"project": p}, limit=None)]
    out: Dict[str, int] = {}
    for d in docs:
        if d.get("project") and d.get("status") in OPEN and not d.get("later"):
            out[d["project"]] = out.get(d["project"], 0) + 1
    return out


def _get(db, project: str, pid: str) -> Dict[str, Any]:
    try:
        doc = db.get(PROPOSALS_DB, pid)
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(status_code=404, detail="No such proposal")
        raise
    if doc.get("project") != project:
        # Another project's: the same answer as a missing one.
        raise HTTPException(status_code=404, detail="No such proposal")
    return _settle(dict(doc))


def footer_for(doc: Dict[str, Any], user: dict) -> str:
    """Says on GitHub how the text came about. A reader can't otherwise tell
    a drafted comment from one a person wrote."""
    who = str(user.get("uid") or "").split(":", 1)[-1]
    return f"<sub>Drafted by an AI agent ({doc.get('source')}, in Apache Governor) and approved by {who}.</sub>"


def apply_one(db, project: str, pid: str, user: dict, force: bool = False) -> Dict[str, Any]:
    """Post one proposal. Returns its new public view; ``status`` is applied,
    failed, or pending with ``changed`` set when the item moved on."""
    with _claim:   # two requests in this worker; _rev covers other workers
        doc = _get(db, project, pid)
        if doc.get("status") not in ("pending", "failed"):
            raise HTTPException(status_code=409, detail=f"This proposal is {doc.get('status')}")
        if doc.get("op") not in gw.OPS:
            raise HTTPException(status_code=400, detail="This one is text to copy; Governor doesn't post it")
        if not repo_allowed(db, project, doc.get("workload_id"), doc.get("repo") or ""):
            raise HTTPException(status_code=403, detail=f"{doc.get('repo')} is not one of {project}'s repositories")
        token = token_for(db, project, doc.get("workload_id"), doc["repo"])
        if not token:
            raise HTTPException(status_code=409, detail=(
                f"No token to post to {doc['repo']} with yet: {project}'s PMC saves one on its Workloads page, under Posting to GitHub"))
        doc.update(status="applying", applying_since=_now())
        saved = db.save(PROPOSALS_DB, pid, doc)   # a 409 here: another worker has it
        if saved.get("rev"):
            doc["_rev"] = saved["rev"]
    doc.pop("error", None)
    doc.pop("changed", None)
    doc.pop("applying_since", None)
    doc.pop("partial", None)
    try:
        out = gw.apply(token, doc, footer=footer_for(doc, user), force=force)
    except gw.Changed as e:
        doc.update(status="pending", changed=str(e))
    except gw.GitHubError as e:
        doc.update(status="failed", error=str(e), partial=bool(e.partial))
    except Exception as e:   # never leave it stuck in "applying"
        doc.update(status="failed", partial=True, error=f"Governor failed while posting ({type(e).__name__}). Check GitHub before trying again.")
    else:
        doc.update(status="applied", decided_by=user.get("uid"), decided_at=_now(),
                   result_url=out.get("url"), result_note=out.get("note"))
        doc.pop("later", None)
        _log(user, project, doc)
        if out.get("item_updated_at") and doc.get("number"):
            for other in db.find(PROPOSALS_DB, {"project": project}, limit=None):
                if (other.get("repo"), other.get("number")) == (doc["repo"], doc["number"]) \
                        and other.get("status") == "pending" and other.get("id") != pid:
                    other["item_updated_at"] = out["item_updated_at"]
                    other.pop("changed", None)
                    try:
                        db.save(PROPOSALS_DB, other["id"], other)
                    except HTTPException:
                        pass   # someone is deciding it now; at worst it asks for another look
    db.save(PROPOSALS_DB, pid, doc)
    return public(doc)


def _log(user: dict, project: str, doc: Dict[str, Any]) -> None:
    try:
        from services.observability_service import get_observability_service
        get_observability_service().log(
            level="INFO", event_type="user_action",
            message=f"proposal_applied: {doc.get('op')} on {doc.get('repo')}#{doc.get('number')} for {project}",
            user_id=str(user.get("uid")), metadata={"proposal": doc.get("key"), "url": doc.get("result_url")})
    except Exception:
        pass


def set_status(db, project: str, pid: str, user: dict, to: str) -> Dict[str, Any]:
    """dismissed: skip a waiting proposal. later: set it aside, still
    waiting. pending: bring back a skipped or set-aside one."""
    doc = _get(db, project, pid)
    status = doc.get("status")
    ok = status in ("pending", "failed") if to != "pending" else status == "dismissed" or bool(doc.get("later"))
    if not ok or status == "applying":
        raise HTTPException(status_code=409, detail=f"This proposal is {status}")
    if to == "later":
        doc.update(later={"by": user.get("uid"), "at": _now()})
    elif to == "dismissed":
        doc.update(status="dismissed", decided_by=user.get("uid"), decided_at=_now())
        doc.pop("later", None)
    else:
        for k in ("later", "decided_by", "decided_at"):
            doc.pop(k, None)
        if status == "dismissed":
            doc["status"] = "pending"
    db.save(PROPOSALS_DB, pid, doc)
    return public(doc)


def edit_body(db, project: str, pid: str, user: dict, body: str) -> Dict[str, Any]:
    doc = _get(db, project, pid)
    if doc.get("status") not in ("pending", "failed"):
        raise HTTPException(status_code=409, detail=f"This proposal is {doc.get('status')}")
    if doc.get("op") not in ("comment", "review", "close", "new_issue", TEXT_OP):
        raise HTTPException(status_code=400, detail="This proposal has no text to edit")
    body = (body or "").strip()
    if (not body and doc.get("op") != "close") or len(body) > gw.MAX_BODY:
        raise HTTPException(status_code=400, detail="The text is empty or too long")
    doc.update(body=body, edited_by=user.get("uid"), updated_at=_now())
    db.save(PROPOSALS_DB, pid, doc)
    return public(doc)
