"""The few GitHub writes Governor makes once a person approves
a proposal. Every request goes to api.github.com, to a fixed path
built from a checked repository name and an integer; nothing here follows a
redirect or takes a URL from a caller.

Before a write the item is read again (it may have changed since the
proposal was drafted), and a label is only added if the repository already
has it: GitHub would otherwise create it.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

API = "https://api.github.com"
TIMEOUT_SECONDS = 20
OPS = ("comment", "add_labels", "remove_labels", "close", "convert_to_draft",
       "review", "request_review", "assign", "new_issue")
# Ops on an issue or PR that exists; new_issue has no number.
ON_ITEM = tuple(o for o in OPS if o != "new_issue")
ON_PULL = ("convert_to_draft", "review", "request_review")
# Never APPROVE: an approval can satisfy a branch's merge rules, so a person
# gives it on GitHub.
REVIEW_EVENTS = {"comment": "COMMENT", "request_changes": "REQUEST_CHANGES"}

REPO_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._][A-Za-z0-9._-]{0,99}\Z")
LOGIN_RE = re.compile(r"\A[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z")
MAX_BODY = 60_000


class GitHubError(Exception):
    """The write didn't happen, or (``partial``) only part of it did."""

    def __init__(self, message: str, partial: bool = False):
        super().__init__(message)
        self.partial = partial


class Changed(Exception):
    """The item isn't as it was when the proposal was drafted."""


def _client(token: str) -> httpx.Client:
    return httpx.Client(
        base_url=API, timeout=TIMEOUT_SECONDS, follow_redirects=False,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "governor"},
    )


def _call(c: httpx.Client, method: str, path: str, what: str, ok=(200, 201, 204), **kw) -> httpx.Response:
    try:
        r = c.request(method, path, **kw)
    except httpx.HTTPError as e:
        if method != "GET" and not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
            raise GitHubError(f"GitHub didn't answer when asked to {what}, so it may have happened. "
                              "Check there before trying again.", partial=True)
        raise GitHubError(f"Couldn't reach GitHub to {what} ({type(e).__name__})")
    if r.status_code in ok:
        return r
    if r.status_code == 401:
        raise GitHubError("GitHub rejected the token. It may have expired.")
    if r.status_code == 429 or (r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
        raise GitHubError("GitHub's rate limit for this token is used up. Try again later.")
    if r.status_code == 403:
        raise GitHubError(f"The token isn't allowed to {what}.")
    if r.status_code == 404:
        raise GitHubError(f"GitHub found nothing to {what}: it doesn't exist, or the token can't see it.")
    detail = ""
    try:
        detail = str(r.json().get("message") or "")[:200]
    except Exception:
        pass
    raise GitHubError(f"GitHub wouldn't {what} ({r.status_code}{': ' + detail if detail else ''}).")


def _item(c: httpx.Client, repo: str, number: int) -> Dict[str, Any]:
    d = _call(c, "GET", f"/repos/{repo}/issues/{number}", f"read {repo}#{number}").json()
    if not str(d.get("html_url") or "").lower().startswith(f"https://github.com/{repo}/".lower()):
        raise GitHubError(f"{repo}#{number} has moved to another repository.")
    return d


def _existing_labels(c: httpx.Client, repo: str, labels: List[str]) -> None:
    for name in labels:
        try:
            _call(c, "GET", f"/repos/{repo}/labels/{quote(name, safe='')}", f"find the label {name!r}")
        except GitHubError as e:
            if "found nothing" in str(e):
                raise GitHubError(f"{repo} has no label called {name!r}. Create it on GitHub first.")
            raise


def apply(token: str, p: Dict[str, Any], footer: str = "", force: bool = False) -> Dict[str, Any]:
    """Make one proposal's write. Returns ``{"url", "note", "item_updated_at"}``.

    ``p`` is a stored proposal: op, repo, number, body, labels, reviewers,
    issue_title, close_reason, review_event, item_updated_at. ``force`` posts although the
    item changed since it was drafted; it never reopens a closed question
    (a closed item is still not closed again, a draft not re-drafted).
    """
    op, repo = p.get("op"), str(p.get("repo") or "")
    if op not in OPS or not REPO_RE.match(repo):
        raise GitHubError("This proposal can't be posted from here.")
    body = str(p.get("body") or "").strip()
    if len(body) > MAX_BODY:
        raise GitHubError("The text is too long for GitHub.")
    text = f"{body}\n\n{footer}".strip() if body and footer else body
    labels = [str(x) for x in p.get("labels") or []]
    people = [str(x).lstrip("@") for x in p.get("reviewers") or []]
    if any(not LOGIN_RE.match(x) for x in people):
        raise GitHubError("A reviewer's name isn't a GitHub login.")

    with _client(token) as c:
        if op == "new_issue":
            title = str(p.get("issue_title") or "").strip()
            if not title or not body:
                raise GitHubError("A new issue needs a title and a body.")
            _existing_labels(c, repo, labels)
            d = _call(c, "POST", f"/repos/{repo}/issues", f"open an issue on {repo}",
                      json={"title": title[:256], "body": text, **({"labels": labels} if labels else {})}).json()
            return {"url": d.get("html_url"), "note": f"Opened #{d.get('number')}", "item_updated_at": None}

        number = p.get("number")
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise GitHubError("This proposal names no issue or pull request.")
        item = _item(c, repo, number)
        is_pull = bool(item.get("pull_request"))
        where = f"/repos/{repo}/issues/{number}"
        name = f"{repo}#{number}"
        if item.get("state") != "open":
            raise Changed(f"{name} is closed now.")
        drafted = p.get("item_updated_at")
        if drafted and item.get("updated_at") != drafted and not force:
            raise Changed(f"{name} has changed since this was drafted.")
        if op in ON_PULL and not is_pull:
            raise GitHubError(f"{name} is an issue, not a pull request.")

        url, note = item.get("html_url"), ""
        if op == "comment":
            if not body:
                raise GitHubError("A comment needs its text.")
            url = _call(c, "POST", f"{where}/comments", f"comment on {name}", json={"body": text}).json().get("html_url")
            note = "Commented"
        elif op == "add_labels":
            have = {str(x.get("name")) for x in item.get("labels") or [] if isinstance(x, dict)}
            new = [x for x in labels if x not in have]
            if not labels:
                raise GitHubError("No labels to add.")
            if new:
                _existing_labels(c, repo, new)
                _call(c, "POST", f"{where}/labels", f"label {name}", json={"labels": new})
            note = f"Added {', '.join(new)}" if new else "It already had the label"
        elif op == "remove_labels":
            if not labels:
                raise GitHubError("No labels to remove.")
            for lab in labels:
                _call(c, "DELETE", f"{where}/labels/{quote(lab, safe='')}", f"remove a label from {name}",
                      ok=(200, 204, 404))
            note = f"Removed {', '.join(labels)}"
        elif op == "close":
            if body:
                _call(c, "POST", f"{where}/comments", f"comment on {name}", json={"body": text})
            try:
                if is_pull:
                    _call(c, "PATCH", f"/repos/{repo}/pulls/{number}", f"close {name}", json={"state": "closed"})
                else:
                    reason = p.get("close_reason") if p.get("close_reason") in ("completed", "not_planned") else "not_planned"
                    _call(c, "PATCH", where, f"close {name}", json={"state": "closed", "state_reason": reason})
            except GitHubError as e:
                if body:
                    raise GitHubError(f"The comment was posted, but: {e}", partial=True)
                raise
            note = "Closed"
        elif op == "convert_to_draft":
            pull = _call(c, "GET", f"/repos/{repo}/pulls/{number}", f"read {name}").json()
            if pull.get("draft"):
                note = "It was already a draft"
            else:
                r = _call(c, "POST", "/graphql", f"convert {name} to a draft", json={
                    "query": "mutation($id:ID!){convertPullRequestToDraft(input:{pullRequestId:$id}){pullRequest{isDraft}}}",
                    "variables": {"id": pull.get("node_id")}}).json()
                if r.get("errors"):
                    raise GitHubError(f"GitHub wouldn't convert {name} to a draft: "
                                      f"{str(r['errors'][0].get('message') or '')[:200]}")
                note = "Converted to a draft"
        elif op == "review":
            if not body:
                raise GitHubError("A review needs its text.")
            event = REVIEW_EVENTS.get(p.get("review_event") or "comment")
            if not event:
                raise GitHubError("A review comments or requests changes; it never approves.")
            url = _call(c, "POST", f"/repos/{repo}/pulls/{number}/reviews", f"review {name}",
                        json={"body": text, "event": event}).json().get("html_url") or url
            note = "Requested changes" if event == "REQUEST_CHANGES" else "Reviewed"
        elif op == "request_review":
            if not people:
                raise GitHubError("No reviewers to ask.")
            _call(c, "POST", f"/repos/{repo}/pulls/{number}/requested_reviewers", f"request a review on {name}",
                  json={"reviewers": people})
            note = f"Asked {', '.join(people)} to review"
        elif op == "assign":
            if not people:
                raise GitHubError("Nobody to assign.")
            _call(c, "POST", f"{where}/assignees", f"assign {name}", json={"assignees": people})
            note = f"Assigned {', '.join(people)}"

        # What other proposals for this item should now compare against.
        try:
            after: Optional[str] = _item(c, repo, number).get("updated_at")
        except GitHubError:
            after = None
        return {"url": url, "note": note, "item_updated_at": after}
