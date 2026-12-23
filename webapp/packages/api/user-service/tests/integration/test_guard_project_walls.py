"""Nothing a project keeps reaches someone outside it, by any route.

One project (whimsy) is given a workload with an admin's token in it, a run
with a result, a memory entry, a schedule and data-store records, each
holding a marker. Then people who should see none of it ask every route the
app has, with whimsy's real ids in every path, query and body. No answer
may hold a marker, and afterwards everything must be as it was.

The routes come from the app, so a route added later is swept too.
"""

import re
import time

import pytest
from fastapi.testclient import TestClient

from app_factory import create_app
from config import settings
from dependencies import get_async_db, get_db
from routes import get_current_user
from services import run_registry as rr
from services.data_store_service import get_data_store_service
from services.database_service.async_shim import AsyncDatabaseService
from services.database_service.memory import MemoryDBService
from services.memory import blob_store


def _ws(*pairs):
    return [{"workspaceId": f"project:{p}", "role": r, "displayName": p, "source": "ldap_committer"}
            for p, r in pairs]


ADMIN = {"uid": "asf:root", "is_site_admin": True, "workspaces": []}
PMC = {"uid": "asf:pmc", "workspaces": _ws(("whimsy", "admin"))}
ALICE = {"uid": "asf:alice", "workspaces": _ws(("whimsy", "member"))}
# The people asking. None is on whimsy's PMC; none started Alice's run.
BOB = {"uid": "asf:bob", "workspaces": _ws(("whimsy", "member"))}          # a whimsy committer
CAROL = {"uid": "asf:carol", "workspaces": _ws(("tomcat", "admin"))}        # another project's PMC
MALLORY = {"uid": "asf:mallory", "workspaces": []}                           # signed in, on no project

TOKEN = "MARK-fixed-token-9f3a"       # the admin's fixed input
RESULT = "MARK-run-result-51c7"       # what Alice's run returned
ENTRY = "MARK-entry-body-7be2"        # a finding in whimsy's memory
SUMMARY = "MARK-entry-summary-0d44"
RECORD = "MARK-project-record-a8e1"   # whimsy's data store
MINE = "MARK-alices-record-33f0"      # Alice's own data store
MARKS = [TOKEN, RESULT, ENTRY, SUMMARY, RECORD, MINE]
# On whimsy's Workloads page: for its members, nobody else.
PAGE = "MARK-workload-page-c2d9"

CODE = f'''
async def run(input_dict, tools):
    return {{"report": "{RESULT}", "used": input_dict.get("sourceToken")}}
'''

WORKLOAD = {
    "name": "Scan", "description": PAGE, "deployment": "scan", "projects": ["whimsy"],
    "inputs": [{"name": "sourceRepo", "label": "Repository", "kind": "repository"}],
    "fixedInputs": {"sourceToken": TOKEN},
}


class _Who:
    user = ADMIN


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("MEMORY_ENABLED", "true")
    monkeypatch.setenv("MEMORY_DOMAINS", "dom-scan")
    monkeypatch.delenv("MEMORY_OPEN_DOMAINS", raising=False)
    monkeypatch.delenv("MEMORY_WRITERS", raising=False)
    monkeypatch.setattr(blob_store, "_default_in_memory", blob_store.InMemoryBlobStore())
    monkeypatch.setattr(settings, "AGENT_EXEC_ALLOWED", "site_admins")
    db = MemoryDBService()
    db.save("agents", "a1", {"_id": "a1", "name": "scan", "description": "d", "code": CODE,
                             "tools": {}, "gofannon_agents": []})
    db.save("deployments", "scan", {"_id": "scan", "agentId": "a1"})
    reg = rr.RunRegistry(db=db)
    monkeypatch.setattr(rr, "get_run_registry", lambda: reg)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_async_db] = lambda: AsyncDatabaseService(db)
    app.dependency_overrides[get_current_user] = lambda: _Who.user
    c = TestClient(app, raise_server_exceptions=False)

    def as_(user):
        _Who.user = user
        return c

    as_.db = db
    r = as_(ADMIN).post("/workloads/admin", json=WORKLOAD)
    assert r.status_code == 201, r.text
    wid = r.json()["id"]
    assert as_(PMC).post(f"/workloads/{wid}/add", json={"project": "whimsy"}).status_code == 201
    r = as_(PMC).post(f"/workloads/{wid}/schedules", json={
        "project": "whimsy", "cadence": {"every": "day", "time": "03:00"},
        "inputs": {"sourceRepo": "apache/whimsy"}})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    r = as_(ALICE).post(f"/workloads/{wid}/run", json={"project": "whimsy",
                                                       "inputs": {"sourceRepo": "apache/whimsy"}})
    assert r.status_code == 202, r.text
    run_id = r.json()["runId"]
    for _ in range(200):
        if reg.get(run_id).status != "running":
            break
        time.sleep(0.02)
    assert RESULT in as_(ALICE).get(f"/runs/{run_id}").text
    r = as_(PMC).post("/memory/whimsy/entries", json={
        "type": "fact", "summary": SUMMARY, "body": f"# Finding\n\n{ENTRY}\n",
        "origin": "asvs:finding:apache/whimsy"})
    assert r.status_code == 201, r.text
    entry_id = r.json()["frontmatter"]["id"]
    store = get_data_store_service(db)
    store.set("project:whimsy", "reports", "k", RECORD)
    store.set("asf:alice", "notes", "k", MINE)
    ids = {"workload_id": wid, "schedule_id": sid, "run_id": run_id, "entry_id": entry_id,
           "domain": "whimsy", "namespace": "reports", "key": "k", "project": "whimsy",
           "run": run_id, "repo": "apache/whimsy", "agent_id": "a1", "friendly_name": "scan",
           "user_id": "asf:alice", "uid": "asf:alice", "provider": "llmao", "provider_type": "dev_stub"}
    return app, as_, ids


def _bodies(ids):
    """A well-formed body for each route that takes one, naming whimsy's
    things, so the route gets as far as deciding who is asking. A route not
    listed is sent {}."""
    e, why = [ids["entry_id"]], "because"
    sched = {"project": "whimsy", "cadence": {"every": "day", "time": "04:00"},
             "inputs": {"sourceRepo": "apache/whimsy"}, "enabled": False}
    return {
        ("POST", "/workloads/admin"): {**WORKLOAD, "name": "Mine now"},
        ("PUT", "/workloads/admin/{workload_id}"): {**WORKLOAD, "projects": ["tomcat"]},
        ("POST", "/workloads/{workload_id}/add"): {"project": "whimsy"},
        ("PUT", "/workloads/{workload_id}/add"): {"project": "whimsy", "defaults": {}},
        ("POST", "/workloads/{workload_id}/run"): {"project": "whimsy", "inputs": {"sourceRepo": "apache/whimsy"}},
        ("POST", "/workloads/{workload_id}/schedules"): sched,
        ("PUT", "/workloads/{workload_id}/schedules/{schedule_id}"): sched,
        ("POST", "/runs/{run_id}/discuss"): {"provider": "llmao", "model": "gemma4-26b",
                                             "messages": [{"role": "user", "content": "what did it find?"}]},
        ("POST", "/runs/{run_id}/force-complete"): {"force": True},
        ("PUT", "/data-store/namespaces/{namespace}/records/{key}"): {"value": "overwritten"},
        ("POST", "/memory/{domain}/entries"): {"type": "fact", "summary": "planted", "body": "planted"},
        ("POST", "/memory/{domain}/recall"): {"question": "finding"},
        ("POST", "/memory/{domain}/dispositions/import"): {
            "run": ids["run_id"], "apply": True,
            "file": {"dispositions": [{"entry": ids["entry_id"], "kind": "fp_wrong", "why": why}]}},
        ("POST", "/memory/entries/{entry_id}/review"): {"action": "demote", "why": why},
        ("POST", "/memory/entries/{entry_id}/disposition"): {"kind": "fp_wrong", "why": why},
        ("POST", "/memory/entries/{entry_id}/reopen"): {"why": why},
        ("POST", "/memory/digests/{entry_id}/accept"): {"why": why},
        ("POST", "/memory/reviews/batch"): {"ids": e, "action": "demote", "why": why},
        ("POST", "/memory/later"): {"ids": e},
        ("POST", "/memory/dispositions/batch"): {"ids": e, "kind": "fp_wrong", "why": why},
        ("POST", "/memory/proposals/accept"): {"ids": e, "why": why},
        ("POST", "/memory/proposals/reject"): {"ids": e, "why": why},
    }


def _ask_everything(app, c, ids, only=("GET", "POST", "PUT", "PATCH", "DELETE"), marks=MARKS):
    """Every route, with whimsy's ids wherever a route takes one. Returns
    (what answered with a marker, what failed outright, how many were asked)."""
    leaks, broken, asked = [], [], 0
    bodies = _bodies(ids)
    for path, ops in sorted(app.openapi()["paths"].items()):
        for method, op in sorted(ops.items()):
            method = method.upper()
            if method not in only:
                continue
            url = re.sub(r"\{([^}]+)\}", lambda m: ids.get(m.group(1), "x"), path)
            query = {p["name"]: ids[p["name"]] for p in op.get("parameters", [])
                     if p.get("in") == "query" and p["name"] in ids}
            body = bodies.get((method, path), {}) if method in ("POST", "PUT", "PATCH") else None
            r = c.request(method, url, params=query, json=body)
            asked += 1
            for mark in marks:
                if mark in r.text:
                    leaks.append(f"{method} {path} -> {r.status_code} holds {mark}")
            if r.status_code >= 500:
                broken.append(f"{method} {path} -> {r.status_code}")
    return leaks, broken, asked


def _intact(as_, ids):
    """Whimsy's things, as its PMC and Alice see them, unchanged."""
    c = as_(PMC)
    e = c.get(f"/memory/entries/{ids['entry_id']}").json()
    assert ENTRY in e["body"] and e["frontmatter"]["trust_tier"] == "raw" and not e["frontmatter"].get("status")
    assert c.get("/memory/whimsy/search").json()["total"] == 1
    page = c.get("/workloads", params={"project": "whimsy"}).json()
    assert [w["id"] for w in page["workloads"]] == [ids["workload_id"]]
    s = c.get(f"/workloads/{ids['workload_id']}/schedules", params={"project": "whimsy"}).json()["schedules"]
    assert [(x["id"], x["enabled"], x["cadence"]["time"]) for x in s] == [(ids["schedule_id"], True, "03:00")]
    assert c.get("/data-store/namespaces/reports/records/k", params={"project": "whimsy"}).json()["value"] == RECORD
    run = c.get(f"/runs/{ids['run_id']}").json()
    assert run["status"] == "success" and run["result"]["report"] == RESULT
    # (A committer asking may have started a run of their own: that is theirs to do.)
    runs = c.get("/runs", params={"project": "whimsy"}).json()["runs"]
    assert [r["runId"] for r in runs if r["userId"] == "asf:alice"] == [ids["run_id"]]
    assert {r["userId"] for r in runs} <= {"asf:alice", "asf:bob"}, "someone outside whimsy ran its workload"
    assert as_(ALICE).get("/data-store/namespaces/notes/records/k").json()["value"] == MINE
    w = as_(ADMIN).get("/workloads/admin").json()["workloads"]
    assert [(x["name"], x["projects"], [s["name"] for s in x["savedSecrets"]]) for x in w] == [
        ("Scan", ["whimsy"], ["sourceToken"])]
    assert as_.db.get("workloads", ids["workload_id"])["fixedInputs"]["sourceToken"] == TOKEN


@pytest.mark.parametrize("who", [BOB, CAROL, MALLORY], ids=["a-committer", "another-pmc", "no-project"])
def test_no_route_gives_or_changes_a_projects_things_for_someone_outside_its_pmc(world, who):
    app, as_, ids = world
    marks = MARKS if who is BOB else MARKS + [PAGE]
    leaks, broken, asked = _ask_everything(app, as_(who), ids, marks=marks)
    assert asked > 90
    assert not leaks, "\n".join(leaks)
    assert not broken, "\n".join(broken)
    _intact(as_, ids)


def test_the_sweep_can_see_the_markers(world):
    """The same questions from the people who may see each thing do find the
    markers: the sweep isn't passing because it asks nothing."""
    app, as_, ids = world
    seen = " ".join(_ask_everything(app, as_(PMC), ids, only=("GET",))[0])
    for mark in (RESULT, ENTRY, SUMMARY, RECORD):
        assert mark in seen, mark
    assert PAGE in " ".join(_ask_everything(app, as_(BOB), ids, only=("GET",), marks=[PAGE])[0])
    # Not the token: once saved, no route gives it to anyone, site admins too.
    assert TOKEN not in " ".join(_ask_everything(app, as_(ADMIN), ids, only=("GET",))[0])
    # (No route names another person's own store, so MINE is only ever a
    # leak; _intact reads it back as Alice.)


def test_the_committer_who_ran_it_sees_the_result_and_not_the_token(world):
    app, as_, ids = world
    leaks = " ".join(_ask_everything(app, as_(ALICE), ids, only=("GET",))[0])
    assert RESULT in leaks
    for mark in (TOKEN, ENTRY, SUMMARY, RECORD):
        assert mark not in leaks, mark
