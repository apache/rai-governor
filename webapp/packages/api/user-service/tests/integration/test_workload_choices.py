"""A workload's dropdown listed live from a public GitHub folder."""
import httpx
import pytest

from services import github_choices as gc
from tests.integration.test_workloads import ADMIN, ALICE, ASVS, PMC, _as, _publish, _wait, env  # noqa: F401

SPEC = "apache/magpie/skills@main"
SKILL = {"name": "level", "label": "Skill", "kind": "choice", "choices": ["typed"], "default": "issue-triage",
         "choicesFrom": SPEC, "choicesExclude": ["setup*"]}


@pytest.fixture
def folder(monkeypatch):
    """The folder's entries; .down makes GitHub unreachable."""
    class F:
        entries, down, calls = ["issue-triage", "pr-stale-sweep", "setup", "setup-status"], False, []

    def get(url, **kw):
        F.calls.append((url, kw))
        if F.down:
            raise httpx.ConnectError("down")
        body = [{"name": n, "type": "symlink"} for n in F.entries] + [{"name": "README.md", "type": "file"}]
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))
    F.calls = []
    monkeypatch.setattr(gc.httpx, "get", get)
    gc.clear_cache()
    yield F
    gc.clear_cache()


def _expire():
    for k, (_, v) in list(gc._cache.items()):
        gc._cache[k] = (0.0, v)


def _seen(c):
    return next(i for i in c.get("/workloads", params={"project": "whimsy"}).json()["workloads"][0]["inputs"] if i["name"] == "level")


def test_the_list_follows_the_folder(env, folder):  # noqa: F811
    _, reg, c = env
    wid = _publish(c, inputs=[SKILL])
    _as(ALICE)
    i = _seen(c)
    assert i["choices"] == ["issue-triage", "pr-stale-sweep"] and i["default"] == "issue-triage"
    assert "choices_from" not in i and "choicesFrom" not in i
    run = lambda v: c.post(f"/workloads/{wid}/run", json={"project": "whimsy", "inputs": {"level": v}})  # noqa: E731
    assert run("brand-new").status_code == 400 and run("setup").status_code == 400
    folder.entries = ["brand-new", "pr-stale-sweep"]
    _expire()
    assert _seen(c)["choices"] == ["brand-new", "pr-stale-sweep"] and _seen(c)["default"] is None
    ok = run("brand-new")
    assert ok.status_code == 202
    assert _wait(reg, ok.json()["runId"]).status == "success"
    assert len(folder.calls) == 2   # cached in between
    url, kw = folder.calls[0]
    assert url == "https://api.github.com/repos/apache/magpie/contents/skills" and kw["params"] == {"ref": "main"}
    assert "Authorization" not in kw["headers"]


def test_github_down(env, folder):  # noqa: F811
    _, _, c = env
    folder.down = True
    _publish(c, inputs=[SKILL])
    _as(ALICE)
    assert _seen(c)["choices"] == ["typed"]        # never read: the typed ones
    n = len(folder.calls)
    _seen(c)
    assert len(folder.calls) == n                  # and it doesn't ask again at once
    folder.down = False
    _expire()
    assert "issue-triage" in _seen(c)["choices"]
    folder.down = True
    _expire()
    assert "issue-triage" in _seen(c)["choices"]   # the last list still serves


@pytest.mark.parametrize("over", [
    {"choicesFrom": "apache/magpie"}, {"choicesFrom": "https://evil.example/x/y"}, {"choicesFrom": "a/b/../../c"},
    {"choicesFrom": "a/b/c@x?y"}, {"kind": "text"},
])
def test_bad_folders_are_refused(env, folder, over):  # noqa: F811
    _, _, c = env
    _as(ADMIN)
    assert c.post("/workloads/admin", json={**ASVS, "inputs": [{**SKILL, **over}]}).status_code == 422
    assert folder.calls == []


def test_the_admin_keeps_the_setting_when_editing(env, folder):  # noqa: F811
    _, _, c = env
    _publish(c, inputs=[SKILL], add_to=None)
    _as(ADMIN)
    i = c.get("/workloads/admin").json()["workloads"][0]["inputs"][0]
    assert i["choicesFrom"] == SPEC and i["choicesExclude"] == ["setup*"]


async def test_a_schedule_checks_the_folder_off_the_event_loop(env, folder, monkeypatch):  # noqa: F811
    import threading
    from services import schedule_service as schedules
    from tests.integration.test_workload_schedules import MON_0600, _finished, _made_at, _schedule, _tick
    db, reg, c = env
    s = _schedule(c, _publish(c, inputs=[SKILL]), inputs={"level": "issue-triage"})
    _made_at(db, s["id"], MON_0600.replace(day=7))
    _expire()
    asked_on, ask = [], gc.httpx.get
    monkeypatch.setattr(gc.httpx, "get", lambda url, **kw: (asked_on.append(threading.current_thread()), ask(url, **kw))[1])
    assert await _tick(db, MON_0600) == ["started"]
    assert asked_on and threading.main_thread() not in asked_on
    run_id = db.get(schedules.SCHEDULES_DB, s["id"])["last_run_id"]
    assert (await _finished(reg, run_id)).status == "success"
