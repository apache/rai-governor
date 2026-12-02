"""Triage: dispositions, guidance, proposals and the digest (scans that remember).

A disposition applies the trust action it implies and keeps the kind and
reason on the finding's index row. "Needs context" and "by design" write a
guidance entry as the person, one per repo however many findings it covers.
Undo puts the findings back and withdraws the guidance. Scans load a
person's guidance at any tier, an agent's only once curated, and a digest
only once a person has accepted it.
"""

import pytest
from fastapi.testclient import TestClient

from app_factory import create_app
from dependencies import get_db, get_user_service_dep
from routes import get_current_user
from services.database_service.memory import MemoryDBService
from services.memory import blob_store
from services.memory.agent_proxy import AgentMemory
from services.memory.index import INDEX_DB


def _ws(*pairs):
    return [{"workspaceId": f"project:{p}", "role": r, "displayName": p, "source": "ldap_committer"}
            for p, r in pairs]


PMC = {"uid": "asf:pmc", "workspaces": _ws(("tooling", "admin"))}
COMMITTER = {"uid": "asf:alice", "workspaces": _ws(("tooling", "member"))}
OTHER_PMC = {"uid": "asf:tpmc", "workspaces": _ws(("tomcat", "admin"))}
REPO = "apache/tooling-trusted-releases"


class _Who:
    user = PMC


def _as(u):
    _Who.user = u


@pytest.fixture
def c(monkeypatch):
    monkeypatch.setenv("MEMORY_ENABLED", "true")
    monkeypatch.setenv("MEMORY_DOMAINS", "dom-scan")
    monkeypatch.delenv("MEMORY_OPEN_DOMAINS", raising=False)
    monkeypatch.setattr(blob_store, "_default_in_memory", blob_store.InMemoryBlobStore())
    app = create_app()
    db = MemoryDBService()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: _Who.user
    app.dependency_overrides[get_user_service_dep] = lambda: None
    client = TestClient(app)
    client.db = db
    client.mem = AgentMemory(db, "asvs_consolidate", user_id="asf:root", is_site_admin=True,
                             project="tooling")
    return client


async def _finding(c, title="PubSub URL not validated", repo=REPO + "/atr"):
    return await c.mem.write(summary=f"Low in {repo}: {title}", body=f"# {title}\n",
                             origin=f"asvs:finding:{repo}", model="qwen3.8-27b", title=title)


def _fm(c, eid):
    _as(PMC)
    return c.get(f"/memory/entries/{eid}").json()["frontmatter"]


def _row(c, eid):
    return c.db.get(INDEX_DB, eid)


@pytest.mark.asyncio
async def test_needs_context_demotes_and_writes_guidance_scans_load(c):
    f = await _finding(c)
    _as(PMC)
    r = c.post(f"/memory/entries/{f}/disposition", json={
        "kind": "fp_context", "why": "fixed in #1683",
        "guidance": {"text": "PubSub transport is enforced in atr/pubsub.py.\n\nDon't report it."}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["applied"] == [f] and len(out["guidance"]) == 1
    gid = out["guidance"][0]
    assert _fm(c, f)["status"] == "demoted"
    assert _row(c, f)["disposition"] == "fp_context"
    assert _row(c, f)["decision"]["guidance_id"] == gid
    g = _fm(c, gid)
    assert g["origin"] == f"guidance:{REPO}" and g["type"] == "convention"
    # Curated as written: the PMC member reviews this domain, so it waits
    # for no second person, and its history says why.
    assert g["author"] == "human:asf:pmc" and g["trust_tier"] == "curated"
    rec = c.get(f"/memory/entries/{gid}/history").json()["reviews"]
    assert [(r["action"], r["by"]) for r in rec] == [("curate", "human:asf:pmc")]
    assert rec[0]["why"].startswith("Curated on writing")
    assert g["source"] == [f] and g["review_by"]
    assert g["summary"] == "PubSub transport is enforced in atr/pubsub.py."

    # The finding is out of plain search, and found again by disposition.
    hits = c.get("/memory/tooling/search", params={"include_inactive": "true",
                                                    "disposition": "fp_context"}).json()["hits"]
    assert [h["id"] for h in hits] == [f]
    assert hits[0]["why"] == "fixed in #1683" and hits[0]["decided_by"] == "human:asf:pmc"

    # A scan of the repo loads it, raw as it is, because a person wrote it.
    loaded = await c.mem.guidance(REPO, "asvs")
    assert [e["id"] for e in loaded["entries"]] == [gid]
    assert loaded["entries"][0]["body"].startswith("PubSub transport")
    # And can see the earlier decision on the finding.
    seen = await c.mem.search(None, origin=f"asvs:finding:{REPO}/atr", include_inactive=True)
    assert seen[0]["disposition"] == "fp_context"


@pytest.mark.asyncio
async def test_a_batch_writes_one_guidance_entry_and_undo_takes_it_all_back(c):
    fs = [await _finding(c, t, repo=REPO) for t in ("OIDC nonce", "state cookie", "pending states")]
    _as(PMC)
    out = c.post("/memory/dispositions/batch", json={
        "ids": fs, "kind": "fp_context", "why": "belongs to asfquart",
        "guidance": {"text": "Code under src/asfquart/ is audited in its own scans.",
                     "scope": "asvs", "always": True}}).json()
    assert sorted(out["applied"]) == sorted(fs) and len(out["guidance"]) == 1
    gid = out["guidance"][0]
    g = _fm(c, gid)
    assert g["origin"] == f"guidance:asvs:{REPO}" and g["type"] == "policy"
    assert sorted(g["source"]) == sorted(fs)
    assert (await c.mem.guidance(REPO, "glasswing"))["entries"] == []   # ASVS only

    u = c.post(f"/memory/reviews/batch/{out['batch']}/undo").json()
    assert sorted(u["undone"]) == sorted(fs) and u["withdrawn"] == [gid]
    for f in fs:
        assert "status" not in _fm(c, f)
        assert "disposition" not in _row(c, f) and "decision" not in _row(c, f)
    assert _fm(c, gid)["status"] == "demoted"
    assert (await c.mem.guidance(REPO, "asvs"))["entries"] == []


@pytest.mark.asyncio
async def test_kinds_and_their_rules(c):
    a, b = await _finding(c, "a"), await _finding(c, "b")
    _as(PMC)
    r = c.post(f"/memory/entries/{a}/disposition", json={"kind": "valid", "why": "real",
                                                          "filed_as": "https://x/advisory"})
    assert r.status_code == 200
    assert _fm(c, a)["trust_tier"] == "verified" and _row(c, a)["decision"]["filed_as"] == "https://x/advisory"
    # No guidance for valid; a duplicate says what it duplicates.
    assert r.json()["guidance"] == []
    assert c.post(f"/memory/entries/{b}/disposition",
                  json={"kind": "duplicate", "why": "same"}).status_code == 400
    r = c.post(f"/memory/entries/{b}/disposition",
               json={"kind": "duplicate", "why": "same flag", "duplicate_of": a})
    assert r.status_code == 200 and _fm(c, b)["status"] == "demoted"
    # A decided finding is decided: undo first.
    r = c.post(f"/memory/entries/{b}/disposition", json={"kind": "fp_wrong", "why": "x"})
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_the_reason_and_the_guidance_are_optional(c):
    a, b, d = await _finding(c, "a"), await _finding(c, "b"), await _finding(c, "d")
    _as(PMC)
    for eid, kind in ((a, "valid"), (b, "fp_wrong"), (d, "by_design")):
        r = c.post(f"/memory/entries/{eid}/disposition", json={"kind": kind})
        assert r.status_code == 200 and r.json()["applied"] == [eid] and r.json()["guidance"] == []
        assert _row(c, eid)["disposition"] == kind and _row(c, eid)["decision"]["why"] == ""
    assert _fm(c, a)["trust_tier"] == "verified" and _fm(c, b)["status"] == "demoted"
    assert _fm(c, d)["trust_tier"] == "verified"
    # The review record still says what was decided.
    reviews = c.get(f"/memory/entries/{b}/history").json()["reviews"]
    assert reviews[-1]["why"] == "Triaged as a false positive: wrong"
    # Blank guidance text writes no guidance.
    e = await _finding(c, "e")
    r = c.post(f"/memory/entries/{e}/disposition", json={"kind": "fp_context", "guidance": {"text": "  "}})
    assert r.status_code == 200 and r.json()["guidance"] == []


@pytest.mark.asyncio
async def test_who_may_decide(c):
    f = await _finding(c)
    for who in (COMMITTER, OTHER_PMC):     # can't read it at all: findings are the PMC's
        _as(who)
        assert c.post(f"/memory/entries/{f}/disposition",
                      json={"kind": "fp_wrong", "why": "x"}).status_code == 404
    _as(PMC)
    mine = c.post("/memory/tooling/entries", json={"summary": "mine", "body": "# m\n",
                                                   "origin": f"asvs:finding:{REPO}"}).json()["frontmatter"]["id"]
    assert c.post(f"/memory/entries/{mine}/disposition",
                  json={"kind": "fp_wrong", "why": "x"}).status_code == 403


@pytest.mark.asyncio
async def test_agent_guidance_counts_only_once_curated(c):
    gid = await c.mem.write(summary="Forms are validated by Pydantic", body="Don't report it.\n",
                            origin=f"guidance:{REPO}", type="convention", model="m")
    assert (await c.mem.guidance(REPO))["entries"] == []
    _as(PMC)
    c.post(f"/memory/entries/{gid}/review", json={"action": "curate", "why": "checked"})
    assert [e["id"] for e in (await c.mem.guidance(REPO))["entries"]] == [gid]


@pytest.mark.asyncio
async def test_proposals_become_the_persons_guidance_or_are_rejected(c):
    p1 = await c.mem.write(summary="PAT reminders were declined in #1657", body="Declined in #1657.\n",
                           origin=f"proposal:guidance:{REPO}", type="decision", model="m",
                           source=["https://github.com/apache/tooling-trusted-releases/issues/1657"])
    p2 = await c.mem.write(summary="listen() reconnects", body="Back-off exists.\n",
                           origin=f"proposal:guidance:{REPO}", type="convention", model="m")
    assert (await c.mem.guidance(REPO))["entries"] == []              # proposals never load
    _as(PMC)
    out = c.post("/memory/proposals/accept", json={
        "ids": [p1], "edits": {p1: {"text": "PAT expiry reminders were declined (#1657).", "scope": "all"}}}).json()
    assert out["accepted"][0]["proposal"] == p1
    gid = out["accepted"][0]["guidance"]
    g = _fm(c, gid)
    assert g["author"] == "human:asf:pmc" and g["type"] == "decision" and g["supersedes"] == p1
    assert g["trust_tier"] == "curated"
    assert g["source"][0] == p1 and "issues/1657" in g["source"][1]
    assert _fm(c, p1)["status"] == "superseded"
    assert [e["id"] for e in (await c.mem.guidance(REPO))["entries"]] == [gid]

    assert c.post("/memory/proposals/reject", json={"ids": [p2], "why": ""}).status_code == 422
    out = c.post("/memory/proposals/reject", json={"ids": [p2], "why": "no back-off exists"}).json()
    assert out["rejected"] == [p2] and _fm(c, p2)["status"] == "demoted"

    listed = c.get("/memory/tooling/guidance", params={"repo": REPO}).json()
    assert [e["id"] for e in listed["entries"]] == [gid] and listed["proposals"] == []
    assert c.get("/memory/tooling/guidance-repos").json()["repos"] == [REPO]


@pytest.mark.asyncio
async def test_a_digest_loads_once_accepted_and_replaces_the_last(c):
    d1 = await c.mem.write(summary="Digest v1", body="## Rules\n- A\n- B\n",
                           origin=f"guidance:digest:{REPO}", type="convention", model="m")
    assert (await c.mem.guidance(REPO))["digest"] is None
    _as(PMC)
    view = c.get("/memory/tooling/digest", params={"repo": REPO}).json()
    assert view["current"] is None and view["draft"]["id"] == d1
    assert c.post(f"/memory/digests/{d1}/accept", json={}).status_code == 200
    assert (await c.mem.guidance(REPO))["digest"]["id"] == d1

    d2 = await c.mem.write(summary="Digest v2", body="## Rules\n- A\n- C\n",
                           origin=f"guidance:digest:{REPO}", type="convention", model="m")
    # Until v2 is accepted, scans keep v1.
    assert (await c.mem.guidance(REPO))["digest"]["id"] == d1
    view = c.get("/memory/tooling/digest", params={"repo": REPO}).json()
    assert view["draft"]["id"] == d2
    assert view["diff"] == {"added": ["- C"], "removed": ["- B"], "kept": ["- A"]}
    out = c.post(f"/memory/digests/{d2}/accept", json={}).json()
    assert out["superseded"] == d1
    assert (await c.mem.guidance(REPO))["digest"]["id"] == d2
    assert _fm(c, d1)["status"] == "superseded" and _fm(c, d2)["supersedes"] == d1
    assert c.post(f"/memory/digests/{d2}/accept", json={}).status_code == 409


@pytest.mark.asyncio
async def test_evidence_survives_a_review_and_use_is_counted(c):
    f = await _finding(c)
    await c.mem.annotate(f, {"matches": [{"kind": "issue", "number": 1683, "state": "closed"}],
                             "suggested": {"kind": "fp_context", "confidence": "high"}})
    _as(PMC)
    c.post(f"/memory/entries/{f}/review", json={"action": "curate", "why": "read it"})
    hit = c.get("/memory/tooling/search").json()["hits"][0]
    assert hit["evidence"]["suggested"]["kind"] == "fp_context" and hit["trust_tier"] == "curated"

    g = c.post(f"/memory/entries/{f}/disposition", json={
        "kind": "by_design", "why": "declined", "guidance": {"text": "Declined."}}).json()["guidance"][0]
    assert _row(c, f)["evidence"]["matches"][0]["number"] == 1683     # still there after the disposition
    assert await c.mem.used([g, g], "loaded") == 1
    assert await c.mem.used([g], "cited") == 1
    listed = c.get("/memory/tooling/guidance", params={"repo": REPO}).json()
    assert listed["usage"][g] == {"loaded": 1, "cited": 1}
    with pytest.raises(ValueError):
        await c.mem.annotate(f, {"x": "y" * 20000})


ADMIN = {"uid": "asf:root", "is_site_admin": True, "workspaces": []}


@pytest.mark.asyncio
async def test_a_projects_scans_remember_only_their_own_triage(c, monkeypatch):
    # A scan of the same repo by an admin run for no project lands in
    # dom-scan, with its own decision and guidance.
    shared = AgentMemory(c.db, "asvs_consolidate", user_id="asf:root", is_site_admin=True)
    assert shared.domains == ["dom-scan"]
    sf = await shared.write(summary="Low: shared", body="# shared\n",
                            origin=f"asvs:finding:{REPO}/atr", title="shared")
    _as(ADMIN)
    sg = c.post(f"/memory/entries/{sf}/disposition", json={
        "kind": "by_design", "why": "shared", "guidance": {"text": "Shared guidance."}}).json()["guidance"][0]

    # The project's run writes to the project's domain and reads only it.
    pf = await _finding(c)
    _as(PMC)
    pg = c.post(f"/memory/entries/{pf}/disposition", json={
        "kind": "by_design", "why": "ours", "guidance": {"text": "Our guidance."}}).json()["guidance"][0]
    assert c.mem.domains == ["tooling"] and _fm(c, pf)["domain"] == "tooling"
    assert [e["id"] for e in (await c.mem.guidance(REPO))["entries"]] == [pg]
    seen = await c.mem.search(None, domain="*", include_inactive=True, disposition="any", limit=100)
    assert {h["id"] for h in seen} == {pf} and {h["domain"] for h in seen} == {"tooling"}
    assert await c.mem.get(sf) is None

    # The run for no project keeps to dom-scan, as before.
    assert [e["id"] for e in (await shared.guidance(REPO))["entries"]] == [sg]

    # The project's findings are its PMC's and site admins', not its
    # committers' or everyone's who reads dom-scan.
    monkeypatch.setenv("MEMORY_WRITERS", "asf:writer")
    writer = {"uid": "asf:writer", "workspaces": []}
    _as(writer)
    assert c.get(f"/memory/entries/{sf}").status_code == 200
    for who, code in ((PMC, 200), (ADMIN, 200), (COMMITTER, 404), (OTHER_PMC, 404), (writer, 404)):
        _as(who)
        assert c.get(f"/memory/entries/{pf}").status_code == code


@pytest.mark.asyncio
async def test_the_digest_counts_only_decisions_a_draft_would_use(c):
    # The orchestrator drafts a digest from guidance and from dispositions
    # other than valid; the count the panel shows must agree with it.
    a, b, d = await _finding(c, "a", repo=REPO), await _finding(c, "b", repo=REPO), await _finding(c, "d", repo=REPO)
    _as(PMC)
    c.post(f"/memory/entries/{a}/disposition", json={"kind": "valid"})
    assert c.get("/memory/tooling/digest", params={"repo": REPO}).json()["pending"] == 0
    c.post(f"/memory/entries/{b}/disposition", json={"kind": "fp_wrong"})
    assert c.get("/memory/tooling/digest", params={"repo": REPO}).json()["pending"] == 1
    c.post(f"/memory/entries/{d}/disposition", json={"kind": "by_design", "guidance": {"text": "Declined."}})
    # The by-design disposition and the guidance it wrote.
    assert c.get("/memory/tooling/digest", params={"repo": REPO}).json()["pending"] == 3


@pytest.mark.asyncio
async def test_a_held_out_decision_is_recorded_but_not_counted_for_scans(c):
    # Held out for evaluation: triage shows the decision, and the decision
    # says so, so the pipeline's "already decided" list and the digest can
    # skip it; the panel's count skips it too.
    a, b = await _finding(c, "a", repo=REPO), await _finding(c, "b", repo=REPO)
    _as(PMC)
    r = c.post(f"/memory/entries/{a}/disposition", json={"kind": "fp_wrong", "holdout": True})
    assert r.status_code == 200 and r.json()["applied"] == [a]
    assert _row(c, a)["disposition"] == "fp_wrong" and _row(c, a)["decision"]["holdout"] is True
    hit = [h for h in c.get("/memory/tooling/search", params={"disposition": "any", "include_inactive": True})
           .json()["hits"] if h["id"] == a][0]
    assert hit["decision"]["holdout"] is True
    assert c.get("/memory/tooling/digest", params={"repo": REPO}).json()["pending"] == 0
    c.post(f"/memory/entries/{b}/disposition", json={"kind": "fp_wrong"})
    assert "holdout" not in _row(c, b)["decision"]
    assert c.get("/memory/tooling/digest", params={"repo": REPO}).json()["pending"] == 1


@pytest.mark.asyncio
async def test_a_held_out_decision_writes_no_guidance(c):
    a = await _finding(c, "a", repo=REPO)
    _as(PMC)
    r = c.post(f"/memory/entries/{a}/disposition",
               json={"kind": "by_design", "holdout": True, "guidance": {"text": "Declined."}})
    assert r.status_code == 400 and "held-out" in r.json()["detail"]
    assert not _row(c, a).get("disposition")


@pytest.mark.asyncio
async def test_reopen_takes_back_one_old_decision_after_later_scans(c):
    """Batch undo refuses once a later scan has touched the finding; reopen
    still works, keeps what the scan added, and leaves shared guidance."""
    f1, f2 = await _finding(c, "A"), await _finding(c, "B")
    _as(PMC)
    out = c.post("/memory/dispositions/batch", json={
        "ids": [f1, f2], "kind": "fp_context", "why": "disputed",
        "guidance": {"text": "Don't report double-encoding."}}).json()
    gid = out["guidance"][0]
    assert _fm(c, f1)["status"] == "demoted"
    await c.mem.annotate(f1, {"matches": [{"kind": "issue", "number": 7, "state": "open"}]})

    r = c.post(f"/memory/entries/{f1}/reopen", json={"why": "nobody checked this"})
    assert r.status_code == 200, r.text
    assert r.json()["guidance_id"] == gid and r.json()["decision"]["kind"] == "fp_context"
    fm = _fm(c, f1)
    assert fm.get("status") is None and fm["trust_tier"] == "raw"
    row = _row(c, f1)
    assert not row.get("decision") and not row.get("disposition")
    assert _fm(c, f2)["status"] == "demoted" and _row(c, f2)["decision"]["kind"] == "fp_context"
    assert _fm(c, gid).get("status") is None
    hits = c.get("/memory/tooling/search", params={"disposition": "none"}).json()["hits"]
    assert f1 in [h["id"] for h in hits]
    assert c.get(f"/memory/entries/{f1}/history").json()["reviews"][-1]["action"] == "reopen"
    assert c.post(f"/memory/reviews/batch/{r.json()['batch']}/undo").status_code == 404

    # Decided again, as anything.
    again = c.post(f"/memory/entries/{f1}/disposition", json={"kind": "valid", "why": "real"})
    assert again.status_code == 200 and _row(c, f1)["decision"]["kind"] == "valid"


@pytest.mark.asyncio
async def test_reopen_needs_a_decision_and_a_reviewer(c):
    f = await _finding(c)
    _as(PMC)
    assert c.post(f"/memory/entries/{f}/reopen", json={}).status_code == 409
    c.post(f"/memory/entries/{f}/disposition", json={"kind": "fp_wrong"})
    for who in (COMMITTER, OTHER_PMC):
        _as(who)
        assert c.post(f"/memory/entries/{f}/reopen", json={}).status_code == 404
    assert _row(c, f)["decision"]["kind"] == "fp_wrong"


@pytest.mark.asyncio
async def test_a_digest_draft_lists_what_each_rule_cites(c):
    """Each draft rule comes with the entries it cites and their decisions,
    so a rule can be checked against what it was drafted from."""
    f1, f2 = await _finding(c, "A"), await _finding(c, "B")
    admin = AgentMemory(c.db, "asvs_consolidate", user_id="asf:root", is_site_admin=True)
    elsewhere = await admin.write(summary="x", body="x", domain="dom-scan")
    _as(PMC)
    c.post(f"/memory/entries/{f1}/disposition", json={"kind": "fp_wrong", "why": "disputed"})
    rule = f"- Don't report double-encoding. [{f1}, {f2}, {elsewhere}, mem-tooling-gone]"
    d = await c.mem.write(summary="Digest v1", body=f"## Rules\n{rule}\n- No cites here\n",
                          origin=f"guidance:digest:{REPO}", type="convention", model="m")
    view = c.get("/memory/tooling/digest", params={"repo": REPO}).json()
    assert view["draft"]["id"] == d
    assert view["cites"] == {rule: [f1, f2, elsewhere, "mem-tooling-gone"], "- No cites here": []}
    assert sorted(view["sources"]) == sorted([f1, f2])
    s1 = view["sources"][f1]
    assert s1["title"] == "A" and s1["disposition"] == "fp_wrong" and s1["why"] == "disputed"
    assert view["sources"][f2]["disposition"] is None and "evidence" not in s1


@pytest.mark.asyncio
async def test_triage_lists_page_and_count_across_runs_and_repos(c):
    """Triage works on the whole domain, not only one run: each list is
    paged, oldest first, with every list's count and the repos there are."""
    from services.memory.service import bind_run
    bind_run("run-a")
    a = [await _finding(c, f"A{i}") for i in range(5)]
    await c.mem.annotate(a[1], {"suggested": {"kind": "fp_wrong"}})
    await c.mem.annotate(a[2], {"patch": {"status": "unlocated"}})
    bind_run("run-b")
    b = await _finding(c, "B0", repo="apache/other")
    p = await c.mem.write(summary="Proposal", body="x", origin=f"proposal:guidance:{REPO}", model="m")
    profile = await c.mem.write(summary="Profile", body="x", origin=f"asvs:profile:{REPO}", model="m")
    bind_run(None)
    _as(PMC)
    c.post(f"/memory/entries/{a[0]}/disposition", json={"kind": "valid"})

    def page(**params):
        return c.get("/memory/tooling/triage", params=params).json()

    out = page()
    assert out["counts"] == {"needs": 5, "suggested": 1, "later": 0, "proposals": 1, "decided": 1, "unlocated": 1}
    assert out["repos"] == ["apache/other", REPO]
    assert [h["id"] for h in out["hits"]] == a[1:] + [b] and out["total"] == 5
    assert profile not in [h["id"] for h in out["hits"]]

    first, second = page(limit=2), page(limit=2, offset=2)
    assert [h["id"] for h in first["hits"] + second["hits"]] == a[1:]
    assert first["total"] == 5 and first["counts"]["needs"] == 5

    assert [h["id"] for h in page(view="suggested")["hits"]] == [a[1]]
    assert [h["id"] for h in page(view="unlocated")["hits"]] == [a[2]]
    assert [h["id"] for h in page(view="decided")["hits"]] == [a[0]]
    assert [h["id"] for h in page(view="proposals")["hits"]] == [p]

    other = page(repo="apache/other")
    assert [h["id"] for h in other["hits"]] == [b] and other["counts"]["needs"] == 1
    assert other["repos"] == ["apache/other", REPO]   # every repo, for the picker

    run_b = page(run="run-b")
    assert [h["id"] for h in run_b["hits"]] == [b] and run_b["counts"]["proposals"] == 1

    counts = {d["domain"]: d for d in c.get("/memory/domains").json()["domains"]}["tooling"]
    assert counts["triage"] == 5
    assert c.get("/memory/tooling/triage", params={"view": "bogus"}).status_code == 422


@pytest.mark.asyncio
async def test_decisions_import_from_a_file_for_one_run(c):
    """A file of decisions by the report's FINDING ids, for one run: a
    preview first, then recorded as the caller. Ids are a report's, so the
    run picks the findings; one matching nothing or two entries is refused."""
    from services.memory.service import bind_run
    bind_run("run-1")
    f1 = await _finding(c, "Session cookie survives logout")
    await c.mem.annotate(f1, {"finding": {"global_id": "FINDING-003", "commit": "421acec"}})
    f2 = await _finding(c, "Token on stdout")
    await c.mem.annotate(f2, {"finding": {"global_id": "FINDING-013", "commit": "421acec"}})
    f3 = await _finding(c, "MD5 for integrity")
    await c.mem.annotate(f3, {"finding": {"global_id": "FINDING-022", "commit": "421acec"}})
    # Another run of the same commit numbers its findings the same way.
    bind_run("run-2")
    other = await _finding(c, "Something else")
    await c.mem.annotate(other, {"finding": {"global_id": "FINDING-003", "commit": "421acec"}})
    bind_run(None)
    _as(PMC)
    c.post(f"/memory/entries/{f3}/disposition", json={"kind": "valid", "why": "real"})

    lines = [
        {"finding": "FINDING-003", "kind": "valid", "why": "Old cookies stay valid."},
        {"finding": "FINDING-013", "kind": "fp_context", "why": "Only in dev.",
         "guidance": {"text": "The stdout token print is a dev-only path.", "scope": "all"}},
        {"finding": "FINDING-022", "kind": "valid"},
        {"finding": "FINDING-099", "kind": "fp_wrong"},
    ]
    body = {"run": "run-1", "file": {"decided_by": "tn", "dispositions": lines}}
    preview = c.post("/memory/tooling/dispositions/import", json=body).json()
    assert [(l["finding"], l["status"]) for l in preview["lines"]] == [
        ("FINDING-003", "ready"), ("FINDING-013", "ready"),
        ("FINDING-022", "already decided"), ("FINDING-099", "not found")]
    assert preview["lines"][0]["entry"] == f1 and preview["applied"] is False
    assert not _row(c, f1).get("disposition")

    done = c.post("/memory/tooling/dispositions/import", json={**body, "apply": True}).json()
    assert done["counts"] == {"recorded": 2, "already decided": 1, "not found": 1}
    d1 = _row(c, f1)["decision"]
    assert d1["kind"] == "valid" and d1["why"] == "Old cookies stay valid. (triaged by tn)"
    assert d1["by"] == "human:asf:pmc"
    assert _row(c, f2)["decision"]["guidance_id"]
    assert not _row(c, other).get("disposition")

    # Decided another way already: refused, not overwritten.
    again = c.post("/memory/tooling/dispositions/import", json={"run": "run-1", "apply": True, "file": {
        "dispositions": [{"finding": "FINDING-003", "kind": "fp_wrong"}]}}).json()
    assert again["lines"][0]["status"] == "refused" and _row(c, f1)["decision"]["kind"] == "valid"

    # The report must be the run's.
    wrong = c.post("/memory/tooling/dispositions/import", json={"run": "run-1", "file": {
        "report": "ASVS/somewhere/else", "dispositions": lines}})
    assert wrong.status_code == 409 and "isn't the one" in wrong.json()["detail"]
    assert c.post("/memory/tooling/dispositions/import", json={"run": "run-1", "file": {
        "dispositions": [{"kind": "valid"}]}}).status_code == 422
    _as(COMMITTER)
    assert c.post("/memory/tooling/dispositions/import", json=body).status_code == 404


@pytest.mark.asyncio
async def test_decisions_import_finds_what_the_run_found_again(c):
    """A finding the run matched to an earlier entry is that entry: the
    report's id is in its seen_again."""
    from services.memory.service import bind_run
    bind_run("run-old")
    old = await _finding(c, "Session not rotated")
    await c.mem.annotate(old, {"finding": {"global_id": "FINDING-020"}})
    bind_run(None)
    row = c.db.get(INDEX_DB, old)
    c.db.save(INDEX_DB, old, {**row, "seen_in_runs": ["run-new"],
                              "evidence": {**row["evidence"], "seen_again": [{"commit": "abc", "finding_id": "FINDING-007"}]}})
    _as(PMC)
    out = c.post("/memory/tooling/dispositions/import", json={"run": "run-new", "file": {
        "dispositions": [{"finding": "FINDING-007", "kind": "by_design"}]}}).json()
    assert out["lines"][0]["status"] == "ready" and out["lines"][0]["entry"] == old


@pytest.mark.asyncio
async def test_an_import_writes_the_same_guidance_once(c):
    """Several findings explained by one fact carry the same guidance: one
    guidance entry, not one per line."""
    from services.memory.service import bind_run
    bind_run("run-g")
    fs = []
    for n in (37, 70, 116):
        f = await _finding(c, f"LDAP path {n}")
        await c.mem.annotate(f, {"finding": {"global_id": f"FINDING-{n:03d}"}})
        fs.append(f)
    bind_run(None)
    _as(PMC)
    g = {"text": "Basic auth  is off in BAT.", "scope": "all"}
    lines = [{"finding": f"FINDING-{n:03d}", "kind": "fp_context", "why": "unreachable",
              "guidance": {**g, "text": g["text"].replace("  ", " ") if n == 70 else g["text"]}}
             for n in (37, 70, 116)]
    out = c.post("/memory/tooling/dispositions/import",
                 json={"run": "run-g", "apply": True, "file": {"dispositions": lines}}).json()
    assert [l.get("detail") for l in out["lines"]] == [
        None, "guidance as on line 1, written once", "guidance as on line 1, written once"]
    gids = {_row(c, f)["decision"].get("guidance_id") for f in fs}
    assert len(gids - {None}) == 1
    listed = c.get("/memory/tooling/guidance", params={"repo": REPO}).json()
    assert len(listed["entries"]) == 1


@pytest.mark.asyncio
async def test_an_import_matches_by_title_when_the_run_recorded_no_ids(c):
    """A run whose entries carry no report ids (a pipeline bug) can still be
    imported: each line's title picks the finding, exactly, within the run."""
    from services.memory.service import bind_run
    bind_run("run-t")
    a = await _finding(c, "Logout Does Not Invalidate Previously Issued Session Cookies")
    await _finding(c, "Twice")
    await _finding(c, "Twice")
    bind_run("run-other")
    await _finding(c, "Missing Referrer-Policy header")
    bind_run(None)
    _as(PMC)
    lines = [
        {"finding": "FINDING-003", "title": "logout does not invalidate  previously issued session cookies",
         "kind": "valid"},
        {"finding": "FINDING-004", "title": "Twice", "kind": "valid"},
        {"finding": "FINDING-018", "title": "Missing Referrer-Policy header", "kind": "valid"},
        {"finding": "FINDING-019", "kind": "valid"},
    ]
    out = c.post("/memory/tooling/dispositions/import",
                 json={"run": "run-t", "file": {"dispositions": lines}}).json()
    got = [(l["finding"], l["status"], l.get("matched_by")) for l in out["lines"]]
    assert got == [("FINDING-003", "ready", "title"), ("FINDING-004", "ambiguous", None),
                   ("FINDING-018", "not found", None), ("FINDING-019", "not found", None)]
    assert out["lines"][0]["entry"] == a
    assert "give each line its title" in out["lines"][3]["detail"]

    # A run that does record ids matches by id only: a title doesn't override it.
    bind_run("run-i")
    f = await _finding(c, "Same title")
    await c.mem.annotate(f, {"finding": {"global_id": "FINDING-001"}})
    bind_run(None)
    _as(PMC)
    out = c.post("/memory/tooling/dispositions/import", json={"run": "run-i", "file": {"dispositions": [
        {"finding": "FINDING-002", "title": "Same title", "kind": "valid"}]}}).json()
    assert out["lines"][0]["status"] == "not found" and "detail" not in out["lines"][0]


@pytest.mark.asyncio
async def test_later_sets_findings_aside_without_deciding_them(c):
    """Later moves undecided findings out of Needs into their own list. It
    isn't a decision: no review record, no trust change, nothing a scan is
    told, and a decision recorded afterwards takes it out."""
    from services.memory.service import bind_run
    bind_run("run-a")
    a = [await _finding(c, f"A{i}") for i in range(4)]
    p = await c.mem.write(summary="Proposal", body="x", origin=f"proposal:guidance:{REPO}", model="m")
    bind_run(None)
    _as(PMC)
    c.post(f"/memory/entries/{a[3]}/disposition", json={"kind": "valid"})
    before = c.get(f"/memory/entries/{a[0]}/history").json()["reviews"]

    out = c.post("/memory/later", json={"ids": [a[0], a[1], a[3], p, "mem-tooling-nothere1"]}).json()
    assert out["applied"] == [a[0], a[1]]
    assert {s["id"]: s["reason"] for s in out["skipped"]} == {
        a[3]: "Decided already", p: "Only a scan's findings go to Later",
        "mem-tooling-nothere1": "No such entry"}
    assert _row(c, a[0])["later"]["by"] == "human:asf:pmc"

    def page(**params):
        return c.get("/memory/tooling/triage", params=params).json()

    out = page()
    assert [h["id"] for h in out["hits"]] == [a[2]]
    assert out["counts"]["needs"] == 1 and out["counts"]["later"] == 2
    later = page(view="later")
    assert [h["id"] for h in later["hits"]] == [a[0], a[1]] and later["hits"][0]["later"]["by"] == "human:asf:pmc"
    assert [h["id"] for h in page(run="run-a", view="later")["hits"]] == [a[0], a[1]]
    counts = {d["domain"]: d for d in c.get("/memory/domains").json()["domains"]}["tooling"]
    assert counts["triage"] == 1
    _as(ADMIN)    # every run, those without a run record too
    runs = {r["run"]: r for r in c.get("/memory/runs").json()["runs"]}
    assert runs["run-a"]["domains"][0]["needs"] == 1 and runs["run-a"]["domains"][0]["later"] == 2
    _as(PMC)

    # Not a decision: no review record, no trust change, and scans see it undecided.
    assert c.get(f"/memory/entries/{a[0]}/history").json()["reviews"] == before
    assert _fm(c, a[0])["trust_tier"] == "raw"
    hits = await c.mem.search(None, origin=f"asvs:finding:{REPO}/atr", disposition="any", limit=50)
    assert {h["id"] for h in hits} == {a[3]}

    # Twice is skipped; back to Needs; a decision takes it out of Later.
    again = c.post("/memory/later", json={"ids": [a[0]]}).json()
    assert again["applied"] == [] and again["skipped"][0]["reason"] == "In Later already"
    back = c.post("/memory/later", json={"ids": [a[0]], "on": False}).json()
    assert back["applied"] == [a[0]] and "later" not in _row(c, a[0])
    assert c.post(f"/memory/entries/{a[1]}/disposition", json={"kind": "fp_wrong"}).status_code == 200
    out = page()
    assert out["counts"]["later"] == 0 and out["counts"]["decided"] == 2
    # Reopened, it goes back to Needs, not Later.
    assert c.post(f"/memory/entries/{a[1]}/reopen", json={}).status_code == 200
    assert a[1] in [h["id"] for h in page()["hits"]]

    # Who may: the PMC; a committer and another project's PMC can't see them.
    for who in (COMMITTER, OTHER_PMC):
        _as(who)
        out = c.post("/memory/later", json={"ids": [a[2]]}).json()
        assert out["applied"] == [] and out["skipped"][0]["reason"] == "No such entry"
    assert c.get("/memory/tooling/triage", params={"view": "later"}).status_code == 404
