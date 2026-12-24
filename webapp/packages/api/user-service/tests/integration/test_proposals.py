"""Proposals: a workload run suggests GitHub actions; the PMC approves; Governor posts.

GitHub is a stub that records every request, so these also pin down exactly
what Governor sends: which paths, which methods, and nothing else.
"""
import json

import httpx
import pytest
from fastapi import HTTPException

from services import github_writer as gw
from services import proposal_service as ps
from services import workload_service as ws
from tests.integration.test_workloads import ADMIN, ALICE, ASVS, BOB, CAROL, PMC, _as, _publish, _wait, env  # noqa: F401

T1, T2 = "2026-12-01T10:00:00Z", "2026-12-02T10:00:00Z"
SETS = {
    "L1": [
        {"op": "comment", "repo": "apache/whimsy", "number": 7, "body": "Which version?", "group": "NEEDS-INFO",
         "why": "No version given.", "item_updated_at": T1, "title": "It breaks"},
        {"op": "add_labels", "repo": "apache/whimsy", "number": 7, "labels": ["needs-info"], "item_updated_at": T1},
        {"op": "add_labels", "repo": "apache/whimsy-site", "number": 3, "labels": ["good first issue"],
         "item_updated_at": T1, "checks": ["Mentions security terms."]},
        {"op": "close", "repo": "apache/whimsy", "number": 9, "body": "Closing as stale.", "item_updated_at": T1},
        {"op": "text", "repo": "apache/whimsy", "body": "[VOTE] Release 1.0", "title": "Vote email"},
        # None of these may be recorded:
        {"op": "comment", "repo": "apache/tomcat", "number": 1, "body": "another project's repository"},
        {"op": "merge", "repo": "apache/whimsy", "number": 7},
        {"op": "comment", "repo": "apache/whimsy", "number": 7},
        {"op": "comment", "repo": "apache/whimsy/../tomcat", "number": 7, "body": "x"},
        {"op": "request_review", "repo": "apache/whimsy", "number": 7, "reviewers": ["a/b"]},
        "not a proposal",
    ],
    # The same run a day later: #7 untouched, #9 has moved on.
    "L2": [
        {"op": "comment", "repo": "apache/whimsy", "number": 7, "body": "What version is this, please?", "item_updated_at": T2},
        {"op": "add_labels", "repo": "apache/whimsy", "number": 7, "labels": ["good first issue"], "item_updated_at": T2},
        {"op": "close", "repo": "apache/whimsy", "number": 9, "body": "Closing as stale.", "item_updated_at": T2},
    ],
    "L3": [
        {"op": "review", "repo": "apache/whimsy", "number": 12, "body": "The empty case has no test.", "review_event": "request_changes"},
        {"op": "review", "repo": "apache/whimsy", "number": 13, "body": "LGTM", "review_event": "approve"},
    ],
}
CODE = f'''
async def run(input_dict, tools):
    import json
    return {{"source": {{"skill": "issue-triage"}}, "proposals": json.loads({json.dumps(json.dumps(SETS))})[input_dict["level"]]}}
'''


class GitHub:
    def __init__(self):
        self.calls, self.fail = [], {}
        self.items = {("apache/whimsy", 7): {"state": "open", "updated_at": T1, "labels": [{"name": "bug"}]},
                      ("apache/whimsy", 9): {"state": "open", "updated_at": T1, "labels": []},
                      ("apache/whimsy", 12): {"state": "open", "updated_at": T1, "labels": [], "pull_request": {"url": "x"}},
                      ("apache/whimsy-site", 3): {"state": "open", "updated_at": T1, "labels": []}}
        self.labels = {"needs-info", "good first issue"}
        self.clock = 0

    def __call__(self, r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content) if r.content else None
        self.calls.append((r.method, r.url.path, body, r.headers.get("authorization")))
        assert r.url.host == "api.github.com"
        if (r.method, r.url.path) in self.fail:
            return httpx.Response(self.fail[(r.method, r.url.path)], json={"message": "no"})
        parts = r.url.path.strip("/").split("/")
        repo = "/".join(parts[1:3])
        if parts[3] == "labels":
            return httpx.Response(200 if parts[4].replace("%20", " ") in self.labels else 404, json={})
        key = (repo, int(parts[4]))
        if key not in self.items:
            return httpx.Response(404, json={})
        item = self.items[key]
        if r.method != "GET":   # every write moves the item on
            self.clock += 1
            item["updated_at"] = f"2026-12-05T00:00:{self.clock:02d}Z"
        if r.method == "PATCH":
            item["state"] = body["state"]
        if r.method == "POST" and parts[-1] == "labels":
            item["labels"] += [{"name": n} for n in body["labels"]]
        url = f"https://github.com/{repo}/issues/{key[1]}"
        return httpx.Response(201 if r.method == "POST" else 200,
                              json={**item, "html_url": url + ("#issuecomment-1" if parts[-1] == "comments" else "")})

    def writes(self):
        return [(m, p, b) for m, p, b, _ in self.calls if m != "GET"]


@pytest.fixture
def gh(monkeypatch):
    stub, real = GitHub(), httpx.Client
    monkeypatch.setattr(gw.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(stub), **k))
    return stub


@pytest.fixture
def site(env, gh):  # noqa: F811
    """A project with the workload on its page and a posting token saved on it."""
    db, reg, c = env
    db.dbs["agents"]["a1"]["code"] = CODE
    wid = _publish(c, fixedInputs={**ASVS["fixedInputs"], "postingToken": "write-token"})

    def run(level="L1"):
        _as(ALICE)
        r = c.post(f"/workloads/{wid}/run", json={"project": "whimsy", "inputs": {"sourceRepo": "apache/whimsy", "level": level}})
        assert r.status_code == 202, r.text
        assert _wait(reg, r.json()["runId"]).status == "success"
        return r.json()["runId"]

    def listed(status="open", **q):
        _as(PMC)
        d = c.get("/proposals", params={"project": "whimsy", **q}).json()
        return {p["key"]: p for k in (("open", "decided") if status == "all" else (status,)) for p in d[k]}

    def post(path, keys, **kw):
        ids = [listed("all")[k]["id"] for k in keys]
        r = c.post(f"/proposals/{path}", json={"project": "whimsy", "ids": ids, **kw})
        assert r.status_code == 200, r.text
        return r.json()["results"]

    gh.calls.clear()
    # One event loop for the whole test: a run records its proposals on a
    # thread after its request has returned, and the test client otherwise
    # stops each request's loop as soon as the response is out.
    with c:
        yield type("Site", (), {"db": db, "c": c, "run": staticmethod(run), "listed": staticmethod(listed),
                                "post": staticmethod(post), "gh": gh, "wid": wid})


C7, L7, L3, X9 = "apache/whimsy#7:comment", "apache/whimsy#7:add_labels", "apache/whimsy-site#3:add_labels", "apache/whimsy#9:close"


def test_a_run_records_only_sound_proposals_for_its_project(site):
    run_id = site.run()
    got = site.listed()
    assert set(got) == {C7, L7, L3, X9, next(k for k in got if ":text:" in k)}
    assert got[C7]["status"] == "pending" and got[C7]["source"] == "issue-triage" and got[C7]["run_id"] == run_id
    assert got[C7]["postable"] and not next(p for k, p in got.items() if ":text:" in k)["postable"]
    assert site.gh.writes() == []                       # recording posts nothing
    out = site.c.get("/proposals", params={"project": "whimsy"}).json()
    assert out["canApprove"] and out["counts"] == {"open": 5, "decided": 0}
    assert "write-token" not in json.dumps(out)


def test_who_reads_and_who_decides(site):
    run_id = site.run()                                  # Alice, a committer, started it
    pid = site.listed()[C7]["id"]
    q = {"project": "whimsy"}
    for who in (ALICE, BOB, CAROL):                      # nobody but the PMC reads the project's
        _as(who)
        assert site.c.get("/proposals", params=q).status_code == 404
        for path in ("apply", "dismiss", "later", "restore"):
            assert site.c.post(f"/proposals/{path}", json={**q, "ids": [pid]}).status_code == 404
        assert site.c.put(f"/proposals/{pid}", json={**q, "body": "x"}).status_code == 404
    # Whoever may see the run may read what it proposed.
    _as(ALICE)
    mine = site.c.get("/proposals", params={**q, "run": run_id}).json()
    assert not mine["canApprove"] and mine["counts"]["open"] == 5
    assert site.c.get("/proposals", params={"project": "tomcat", "run": run_id}).status_code == 404
    for who in (BOB, CAROL):
        _as(who)
        assert site.c.get("/proposals", params={**q, "run": run_id}).status_code == 404
    assert site.gh.writes() == []


def test_a_posting_token_never_reaches_a_run_or_a_member(site):
    w = ws.get_workload(site.db, site.wid)
    run_inputs, stored = ws.resolve_inputs(w, "whimsy", {"sourceRepo": "apache/whimsy"})
    assert "sourceToken" in run_inputs and not any(ws.is_posting_token(k) for k in [*run_inputs, *stored])
    assert "write-token" not in json.dumps([run_inputs, ws.public_view(w, "whimsy"), ws.admin_view(w)])
    assert ws.public_view(w, "whimsy")["fixedInputNames"] == ["outputRepo", "sourceToken"]
    assert "postingToken" in [x["name"] for x in ws.admin_view(w)["savedSecrets"]]


def test_each_repository_can_have_its_own_token(site):
    w = site.db.get(ws.WORKLOADS_DB, site.wid)
    w["fixedInputs"] = {"postingToken:apache/Whimsy": "only-whimsy"}
    site.db.save(ws.WORKLOADS_DB, site.wid, w)
    site.run()
    site.post("apply", [C7])
    assert {a for *_, a in site.gh.calls} == {"Bearer only-whimsy"}
    n = len(site.gh.calls)
    (r,) = site.post("apply", [L3])                      # none for whimsy-site: said, and GitHub isn't asked
    assert "No token to post to apache/whimsy-site" in r["error"] and len(site.gh.calls) == n
    assert site.listed()[L3]["status"] == "pending"


def test_the_pmc_saves_its_own_token(site):
    T = "github_pat_" + "p" * 40
    url, at = f"/workloads/{site.wid}/posting-token", {"project": "whimsy", "repository": "apache/Whimsy"}
    w = site.db.get(ws.WORKLOADS_DB, site.wid)
    w["repositories"] = {"whimsy": ["apache/whimsy", "apache/Whimsy"]}
    site.db.save(ws.WORKLOADS_DB, site.wid, w)

    def page(who):
        _as(who)
        return site.c.get("/workloads", params={"project": "whimsy"})

    for who, code in ((ALICE, 403), (CAROL, 403)):       # a committer, another project's
        _as(who)
        assert site.c.put(url, json={**at, "token": T}).status_code == code
        assert site.c.delete(url, params=at).status_code == code
    _as(PMC)
    assert site.c.put(url, json={**at, "repository": "apache/tomcat", "token": T}).status_code == 403
    for bad in ("", "short", "has a space " + T, T + "\nX: y"):
        r = site.c.put(url, json={**at, "token": bad})
        assert r.status_code == 400 and "GitHub token" in r.json()["detail"]
    r = site.c.put(url, json={**at, "token": T})
    assert r.status_code == 200 and [(x["repository"], x["by"]) for x in r.json()["postingTokens"]] == [("apache/Whimsy", "asf:pmc")]
    # The PMC sees that it is saved. Nobody sees the token, whatever they call.
    assert page(PMC).json()["workloads"][0]["postingTokens"][0]["repository"] == "apache/Whimsy"
    assert "postingTokens" not in page(ALICE).json()["workloads"][0]
    _as(PMC)
    out = [r.text, page(PMC).text, page(ALICE).text]
    _as(PMC)
    out.append(site.c.put(f"/workloads/{site.wid}/add", json={"project": "whimsy", "defaults": {"level": "L2"}}).text)
    out.append(site.c.get(f"/workloads/{site.wid}", params={"project": "whimsy"}).text)
    _as(ADMIN)
    out.append(site.c.get("/workloads/admin").text)
    assert T not in "".join(out)
    # It outlives a change of defaults, and goes before the site admin's.
    run_id = site.run()
    assert T not in site.c.get(f"/runs/{run_id}").text
    assert site.post("apply", [C7])[0]["status"] == "applied"
    assert {a for *_, a in site.gh.calls} == {f"Bearer {T}"}
    site.gh.calls.clear()
    _as(PMC)
    assert site.c.delete(url, params=at).json() == {"postingTokens": []}
    assert site.c.delete(url, params=at).status_code == 404
    site.post("apply", [L7])
    assert {a for *_, a in site.gh.calls} == {"Bearer write-token"}


def test_one_projects_token_is_not_anothers(site):
    w = ws.get_workload(site.db, site.wid)
    w = w.model_copy(update={"projects": ["*"], "fixed_inputs": {}, "proposes": True,
                             "repositories": {"tomcat": ["apache/whimsy"]}})
    ws.add_to_project(site.db, w, "tomcat", "asf:root", {})
    ws.set_posting_token(site.db, w, "tomcat", "apache/whimsy", "t" * 40, "asf:root")
    assert ws.project_posting_token(site.db, w, "tomcat", "apache/WHIMSY") == "t" * 40
    assert ws.project_posting_token(site.db, w, "whimsy", "apache/whimsy") == ""
    ws.remove_from_project(site.db, "tomcat", w.id)      # and it goes with the workload
    assert ws.project_posting_token(site.db, w, "tomcat", "apache/whimsy") == ""


def test_a_workload_that_proposes_nothing_takes_no_token(site):
    w = ws.get_workload(site.db, site.wid).model_copy(update={"fixed_inputs": {}})
    with pytest.raises(HTTPException) as e:
        ws.set_posting_token(site.db, w, "whimsy", "apache/whimsy", "t" * 40, "asf:pmc")
    assert e.value.status_code == 400


def test_approving_posts_exactly_that(site):
    site.run()
    (r,) = site.post("apply", [C7])
    assert r["status"] == "applied" and r["decided_by"] == "asf:pmc" and r["result_url"].endswith("#issuecomment-1")
    (w,) = site.gh.writes()
    assert w[:2] == ("POST", "/repos/apache/whimsy/issues/7/comments")
    assert w[2]["body"].startswith("Which version?") and "issue-triage" in w[2]["body"] and "approved by pmc" in w[2]["body"]
    assert {a for *_, a in site.gh.calls} == {"Bearer write-token"}
    # The label for the same issue isn't thrown off by our own comment.
    (r,) = site.post("apply", [L7])
    assert r["status"] == "applied" and r["result_note"] == "Added needs-info"
    assert site.post("apply", [C7])[0]["status"] == "skipped"      # not twice
    assert len(site.gh.writes()) == 2
    assert set(site.listed("decided")) == {C7, L7}


def test_an_item_that_changed_waits_for_a_second_look(site):
    site.run()
    site.gh.items[("apache/whimsy", 7)]["updated_at"] = T2          # someone commented
    (r,) = site.post("apply", [C7])
    assert r["status"] == "pending" and "changed since" in r["changed"] and site.gh.writes() == []
    assert site.post("apply", [C7], force=True)[0]["status"] == "applied"
    site.gh.items[("apache/whimsy", 9)]["state"] = "closed"         # closed by hand meanwhile
    (r,) = site.post("apply", [X9], force=True)
    assert r["status"] == "pending" and "closed now" in r["changed"] and len(site.gh.writes()) == 1


def test_closing_comments_then_closes(site):
    site.run()
    assert site.post("apply", [X9])[0]["status"] == "applied"
    assert [(m, p) for m, p, _ in site.gh.writes()] == [("POST", "/repos/apache/whimsy/issues/9/comments"),
                                                         ("PATCH", "/repos/apache/whimsy/issues/9")]
    assert site.gh.writes()[1][2] == {"state": "closed", "state_reason": "not_planned"}


def test_a_review_comments_or_requests_changes_and_never_approves(site):
    site.run("L3")
    (key,) = site.listed()                               # the approving one wasn't recorded
    (r,) = site.post("apply", [key])
    assert r["status"] == "applied" and r["result_note"] == "Requested changes"
    ((m, p, b),) = site.gh.writes()
    assert (m, p, b["event"]) == ("POST", "/repos/apache/whimsy/pulls/12/reviews", "REQUEST_CHANGES")


def test_no_answer_to_a_write_warns_that_it_may_be_there(site, monkeypatch):
    site.run()
    stub = site.gh

    def cut_off(self, r):
        if r.method == "POST":
            raise httpx.ReadTimeout("slow", request=r)
        return stub_call(stub, r)
    stub_call = GitHub.__call__
    with monkeypatch.context() as m:
        m.setattr(GitHub, "__call__", cut_off)
        (r,) = site.post("apply", [C7])
    assert r["status"] == "failed" and r["partial"] and "may have happened" in r["error"]
    site.run()                                           # the next run doesn't wipe the warning
    assert site.listed()[C7]["status"] == "failed" and site.listed()[C7]["partial"]


def test_failures_say_what_happened_and_can_be_retried(site):
    site.run()
    site.gh.labels.clear()
    (r,) = site.post("apply", [L7])
    assert r["status"] == "failed" and "no label called 'needs-info'" in r["error"] and site.gh.writes() == []
    site.gh.fail[("POST", "/repos/apache/whimsy/issues/7/comments")] = 403
    assert "isn't allowed" in site.post("apply", [C7])[0]["error"]
    site.gh.fail.clear()
    assert site.post("apply", [C7])[0]["status"] == "applied"
    site.gh.fail[("PATCH", "/repos/apache/whimsy/issues/9")] = 403
    (r,) = site.post("apply", [X9])
    assert r["status"] == "failed" and r["partial"] and r["error"].startswith("The comment was posted, but")


def test_what_cannot_be_approved(site):
    site.run()
    text = next(k for k in site.listed() if ":text:" in k)
    assert "text to copy" in site.post("apply", [text])[0]["error"]
    pid = site.listed()[C7]["id"]
    _as(ADMIN)   # a site admin may act for any project, but an id is only its own project's
    r = site.c.post("/proposals/apply", json={"project": "tomcat", "ids": [pid]}).json()["results"][0]
    assert r["status"] == "skipped" and r["error"] == "No such proposal"
    assert site.c.post("/proposals/apply", json={"project": "whimsy", "ids": ["x"] * 51}).status_code == 422
    # The admin narrows the project's repositories: what was drafted for the other one can't be posted.
    w = site.c.get("/workloads/admin").json()["workloads"][0]
    assert site.c.put(f"/workloads/admin/{site.wid}", json={**{k: w[k] for k in ASVS}, "keepSecrets": ["sourceToken", "postingToken"], "repositories": {"whimsy": ["apache/whimsy"]}}).status_code == 200
    assert site.c.post("/proposals/apply", json={"project": "whimsy", "ids": [site.listed()[L3]["id"]]}).json()["results"][0]["error"] \
        == "apache/whimsy-site is not one of whimsy's repositories"
    assert site.gh.writes() == []


def test_a_nightly_run_does_not_repeat_itself(site):
    first = site.run()
    site.post("dismiss", [C7])
    site.post("apply", [X9])
    second = site.run()                                  # the same again
    assert C7 not in site.listed() and X9 not in site.listed()
    assert site.listed()[L7]["seen"] == 2 and site.listed()[L7]["run_id"] == second
    # Worded otherwise, on an issue that has moved on since (our own comment
    # moves it): still the same thing asked, so still decided.
    third = site.run("L2")
    assert C7 not in site.listed() and X9 not in site.listed()
    assert site.listed("decided")[C7]["body"] == "Which version?"
    # A different label is a different ask.
    assert site.listed()[L7]["labels"] == ["good first issue"]
    # Each run's page shows what it proposed, decided or not.
    assert set(site.listed("all", run=third)) == {C7, L7, X9}
    assert L3 in site.listed("all", run=first) and L3 not in site.listed("all", run=third)
    assert site.post("restore", [C7])[0]["status"] == "pending"


def test_our_own_comment_never_brings_another(site):
    site.run()
    site.post("apply", [C7])
    for _ in range(3):
        site.run("L2")
        assert C7 not in site.listed()
    assert sum(p.endswith("/issues/7/comments") for _, p, _ in site.gh.writes()) == 1


def test_after_a_month_it_may_be_proposed_again(site):
    site.run()
    site.post("apply", [C7])
    d = site.db.get(ps.PROPOSALS_DB, site.listed("decided")[C7]["id"])
    d["decided_at"] = "2026-01-01T00:00:00Z"
    site.db.save(ps.PROPOSALS_DB, d["id"], d)
    site.run("L2")
    again = site.listed()[C7]
    assert again["status"] == "pending" and again["previous"]["status"] == "applied" and "result_url" not in again


def test_set_aside_for_later(site):
    site.run()
    assert site.post("later", [C7])[0]["later"]["by"] == "asf:pmc"
    assert ps.waiting_counts(site.db) == {"whimsy": 4} == ps.waiting_counts(site.db, ["whimsy", "tomcat"])
    site.run()                                           # another run leaves it there
    assert site.listed()[C7]["later"] and list(site.listed())[-1] == C7
    assert "later" not in site.post("restore", [C7])[0]
    site.post("later", [C7])
    assert site.post("apply", [C7])[0]["status"] == "applied"


def test_editing_before_posting(site):
    site.run()
    pid = site.listed()[C7]["id"]
    r = site.c.put(f"/proposals/{pid}", json={"project": "whimsy", "body": "Which version, please?"})
    assert r.status_code == 200 and r.json()["edited_by"] == "asf:pmc"
    site.run()                                           # the run drafts the same: the edit stays
    assert site.listed()[C7]["body"] == "Which version, please?"
    site.post("apply", [C7])
    assert site.gh.writes()[0][2]["body"].startswith("Which version, please?")
    assert site.c.put(f"/proposals/{pid}", json={"project": "whimsy", "body": "again"}).status_code == 409
    assert site.c.put(f"/proposals/{site.listed()[L7]['id']}", json={"project": "whimsy", "body": "x"}).status_code == 400


def test_runs_outside_a_workload_propose_nothing(site):
    from services.run_registry import RunRecord
    rec = RunRecord(run_id="r", user_id="u", agent_name="a", project="whimsy")
    assert sum(ps.record_from_run(site.db, rec, {"proposals": SETS["L1"]}).values()) == 0


def test_a_post_cut_off_midway_says_so_and_can_be_retried(site):
    site.run()
    pid = site.listed()[C7]["id"]
    doc = site.db.get(ps.PROPOSALS_DB, pid)
    doc.update(status="applying", applying_since=ps._now())
    site.db.save(ps.PROPOSALS_DB, pid, doc)
    assert site.post("apply", [C7])[0]["status"] == "skipped"            # someone is posting it right now
    doc = site.db.get(ps.PROPOSALS_DB, pid)
    doc.update(applying_since="2026-01-01T00:00:00Z")
    site.db.save(ps.PROPOSALS_DB, pid, doc)
    stuck = site.listed()[C7]
    assert stuck["status"] == "failed" and "may or may not be on GitHub" in stuck["error"]
    assert site.post("apply", [C7])[0]["status"] == "applied"
