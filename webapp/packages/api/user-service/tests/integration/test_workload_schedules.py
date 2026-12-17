"""Scheduled workload runs: a project's PMC runs a workload on its page every
day or every week, at a time in UTC. The run goes out as the project
(schedule:<project>), so it is the PMC's to see, and keeps running when the
person who set it leaves. One slot starts one run, however many workers tick.
"""

import asyncio
import json
from datetime import datetime, timedelta

import pytest

from models.workload import Cadence
from routes import start_deployment_run
from services import schedule_service as sched
from services.observability_service import get_observability_service
from services.workload_service import FIXED_PLACEHOLDER

from tests.integration.test_workloads import ADMIN, ALICE, CAROL, PMC, _as, _publish, env  # noqa: F401

LOG = get_observability_service()
WEEKLY = {"every": "week", "weekday": 0, "time": "06:00"}   # Mondays 06:00 UTC
MON_0600 = datetime(2026, 12, 14, 6, 0)


def _schedule(c, wid, cadence=WEEKLY, inputs=None, **over):
    _as(PMC)
    r = c.post(f"/workloads/{wid}/schedules",
               json={"project": "whimsy", "cadence": cadence,
                     "inputs": inputs if inputs is not None else {"sourceRepo": "apache/whimsy", "level": "L2"},
                     **over})
    assert r.status_code == 201, r.text
    return r.json()


def _made_at(db, sid, when):
    """Pretend the schedule was set at ``when``: slots up to then are behind it."""
    doc = db.get(sched.SCHEDULES_DB, sid)
    doc["last_slot"] = sched.latest_slot(Cadence(**doc["cadence"]), when).isoformat()
    db.save(sched.SCHEDULES_DB, sid, doc)


async def _tick(db, now):
    return await sched.tick(db, LOG, start_deployment_run, now=now)


async def _finished(reg, run_id):
    for _ in range(200):
        rec = reg.get(run_id)
        if rec and rec.status not in ("running", "queued"):
            return rec
        await asyncio.sleep(0.05)
    raise AssertionError("run did not finish")


# --- when a cadence fires -----------------------------------------------------

@pytest.mark.parametrize("cadence,now,latest,nxt", [
    ({"every": "day", "time": "06:00"}, "2026-12-17T05:59", "2026-12-16T06:00", "2026-12-17T06:00"),
    ({"every": "day", "time": "06:00"}, "2026-12-17T06:00", "2026-12-17T06:00", "2026-12-18T06:00"),
    # Thursday the 17th: last Monday was the 14th, the next the 21st.
    (WEEKLY, "2026-12-17T12:00", "2026-12-14T06:00", "2026-12-21T06:00"),
    (WEEKLY, "2026-12-14T05:00", "2026-12-07T06:00", "2026-12-14T06:00"),
    ({"every": "week", "weekday": 6, "time": "23:30"}, "2026-12-31T00:00", "2026-12-27T23:30", "2027-01-03T23:30"),
])
def test_slots(cadence, now, latest, nxt):
    c, t = Cadence(**cadence), datetime.fromisoformat(now)
    assert sched.latest_slot(c, t).isoformat(timespec="minutes") == latest
    assert sched.next_slot(c, t).isoformat(timespec="minutes") == nxt


@pytest.mark.parametrize("cadence", [
    {"every": "week", "time": "06:00"},
    {"every": "day", "weekday": 1, "time": "06:00"},
    {"every": "hour", "time": "06:00"},
    {"every": "day", "time": "6:00"},
    {"every": "day", "time": "24:00"},
])
def test_cadences_are_checked(env, cadence):
    _, _, c = env
    wid = _publish(c)
    _as(PMC)
    r = c.post(f"/workloads/{wid}/schedules", json={"project": "whimsy", "cadence": cadence})
    assert r.status_code == 422


# --- who -------------------------------------------------------------------------

def test_the_pmc_and_site_admins_set_schedules_members_see_them(env):
    _, _, c = env
    wid = _publish(c)
    body = {"project": "whimsy", "cadence": WEEKLY, "inputs": {"sourceRepo": "apache/whimsy"}}
    _as(ALICE)
    assert c.post(f"/workloads/{wid}/schedules", json=body).status_code == 403
    _as(ADMIN)
    assert c.post(f"/workloads/{wid}/schedules", json=body).status_code == 201
    s = _schedule(c, wid)
    assert s["runsAs"] == "schedule:whimsy" and s["createdBy"] == "asf:pmc" and s["nextRunAt"]

    _as(ALICE)
    out = c.get(f"/workloads/{wid}/schedules", params={"project": "whimsy"}).json()
    assert len(out["schedules"]) == 2 and out["canManage"] is False
    assert c.put(f"/workloads/{wid}/schedules/{s['id']}", json={**body, "enabled": False}).status_code == 403
    assert c.delete(f"/workloads/{wid}/schedules/{s['id']}", params={"project": "whimsy"}).status_code == 403

    # Another project's member learns nothing of them.
    _as(CAROL)
    assert c.get(f"/workloads/{wid}/schedules", params={"project": "whimsy"}).status_code == 403
    assert c.get(f"/workloads/{wid}/schedules", params={"project": "tomcat"}).status_code == 404


def test_inputs_are_held_to_the_run_forms_rules(env):
    _, _, c = env
    wid = _publish(c)
    _as(PMC)
    for bad in ({"level": "L9", "sourceRepo": "apache/whimsy"},
                {"sourceRepo": "apache/tomcat"},
                {"sourceToken": "mine"}):
        r = c.post(f"/workloads/{wid}/schedules", json={"project": "whimsy", "cadence": WEEKLY, "inputs": bad})
        assert r.status_code in (400, 403), bad


# --- firing ----------------------------------------------------------------------

async def test_a_schedule_runs_as_the_project_with_its_inputs(env):
    db, reg, c = env
    wid = _publish(c)
    s = _schedule(c, wid)
    _made_at(db, s["id"], MON_0600 - timedelta(days=1))

    assert await _tick(db, MON_0600 + timedelta(minutes=1)) == ["started"]
    doc = db.get(sched.SCHEDULES_DB, s["id"])
    rec = await _finished(reg, doc["last_run_id"])
    assert rec.status == "success"
    assert (rec.user_id, rec.project, rec.workload_id, rec.schedule_id) == ("schedule:whimsy", "whimsy", wid, s["id"])
    # The admin's fixed values reached the run and not what it shows.
    assert rec.result["saw"]["sourceToken"] == FIXED_PLACEHOLDER
    assert rec.result["saw"]["outputRepo"] == "apache/tooling-runbooks"
    assert rec.input_dict["sourceToken"] == FIXED_PLACEHOLDER
    assert rec.input_dict["level"] == "L2" and rec.input_dict["commit"] == "latest"

    # The PMC sees the run; a member does not, nor does the person who set it
    # once they are off the PMC.
    _as(PMC)
    seen = c.get(f"/runs/{rec.run_id}")
    assert seen.status_code == 200 and "SECRET" not in json.dumps(seen.json())
    assert seen.json()["scheduleId"] == s["id"]
    _as(ALICE)
    assert c.get(f"/runs/{rec.run_id}").status_code in (403, 404)

    _as(PMC)
    last = c.get(f"/workloads/{wid}/schedules", params={"project": "whimsy"}).json()["schedules"][0]["last"]
    assert last == {"slot": MON_0600.isoformat(), "outcome": "started", "runId": rec.run_id, "detail": None}


async def test_one_slot_starts_one_run_however_many_workers_tick(env, monkeypatch):
    db, reg, c = env
    # As CouchDB does: saving a document that exists, without its revision, is
    # a conflict. The in-memory store would overwrite it.
    import threading
    from fastapi import HTTPException
    real, lock = db.save, threading.Lock()

    def couch_save(name, doc_id, doc):
        with lock:
            if name == sched.FIRINGS_DB and not doc.get("_rev") and doc_id in db.dbs.get(name, {}):
                raise HTTPException(status_code=409, detail="conflict")
            return real(name, doc_id, doc)
    monkeypatch.setattr(db, "save", couch_save)
    # Every worker has looked before any has written: only the write decides.
    monkeypatch.setattr(db, "get", lambda name, i, _g=db.get: (_ for _ in ()).throw(HTTPException(404))
                        if name == sched.FIRINGS_DB else _g(name, i))
    wid = _publish(c)
    s = _schedule(c, wid)
    _made_at(db, s["id"], MON_0600 - timedelta(days=1))
    now = MON_0600 + timedelta(minutes=2)
    got = await asyncio.gather(*(_tick(db, now) for _ in range(4)))
    assert sum(len(g) for g in got) == 1
    assert await _tick(db, now + timedelta(hours=1)) == []
    await _finished(reg, db.get(sched.SCHEDULES_DB, s["id"])["last_run_id"])
    _as(PMC)
    runs = c.get("/runs", params={"project": "whimsy", "workload_id": wid}).json()["runs"]
    assert len(runs) == 1 and runs[0]["scheduleId"] == s["id"] and runs[0]["userId"] == "schedule:whimsy"


async def test_a_new_schedule_waits_for_its_next_slot(env):
    db, _, c = env
    wid = _publish(c)
    s = _schedule(c, wid)
    # Set just now: the slot that passed before it is not its to fire.
    assert await _tick(db, datetime.fromisoformat(s["createdAt"]) + timedelta(minutes=1)) == []


async def test_a_slot_missed_by_hours_is_skipped_and_says_so(env):
    db, reg, c = env
    wid = _publish(c)
    s = _schedule(c, wid)
    _made_at(db, s["id"], MON_0600 - timedelta(days=1))
    assert await _tick(db, MON_0600 + timedelta(hours=7)) == ["skipped"]
    doc = db.get(sched.SCHEDULES_DB, s["id"])
    assert "missed" in doc["last_detail"] and not doc.get("last_run_id")
    _as(PMC)
    assert c.get("/runs", params={"project": "whimsy", "workload_id": wid}).json()["runs"] == []


async def test_no_second_run_while_the_last_is_still_going(env):
    db, reg, c = env
    wid = _publish(c)
    s = _schedule(c, wid)
    going = reg.new_record(user_id="schedule:whimsy", agent_name="asvs_orchestrate", project="whimsy")
    doc = db.get(sched.SCHEDULES_DB, s["id"])
    doc["last_run_id"] = going.run_id
    db.save(sched.SCHEDULES_DB, s["id"], doc)
    _made_at(db, s["id"], MON_0600 - timedelta(days=1))
    assert await _tick(db, MON_0600 + timedelta(minutes=1)) == ["skipped"]
    assert "still going" in db.get(sched.SCHEDULES_DB, s["id"])["last_detail"]


async def test_paused_schedules_wait_and_resuming_skips_what_passed(env):
    db, _, c = env
    wid = _publish(c)
    s = _schedule(c, wid)
    _made_at(db, s["id"], MON_0600 - timedelta(days=1))
    _as(PMC)
    body = {"project": "whimsy", "cadence": WEEKLY, "inputs": s["inputs"]}
    r = c.put(f"/workloads/{wid}/schedules/{s['id']}", json={**body, "enabled": False})
    assert r.status_code == 200 and r.json()["nextRunAt"] is None
    assert await _tick(db, MON_0600 + timedelta(minutes=1)) == []
    # Switched back on later: Monday's slot passed while paused, and stays passed.
    assert c.put(f"/workloads/{wid}/schedules/{s['id']}", json={**body, "enabled": True}).status_code == 200
    assert await _tick(db, MON_0600 + timedelta(minutes=5)) == []


async def test_inputs_that_stop_fitting_fail_the_firing_not_the_others(env):
    db, _, c = env
    wid = _publish(c)
    broken = _schedule(c, wid)
    fine = _schedule(c, wid, inputs={"sourceRepo": "apache/whimsy"})
    for sid in (broken["id"], fine["id"]):
        _made_at(db, sid, MON_0600 - timedelta(days=1))
    # The admin drops L2 from the choices after the schedule was set.
    _as(ADMIN)
    from tests.integration.test_workloads import ASVS
    inputs = [dict(i, choices=["L1", "L3"]) if i["name"] == "level" else i for i in ASVS["inputs"]]
    assert c.put(f"/workloads/admin/{wid}", json={**ASVS, "inputs": inputs}).status_code == 200
    assert sorted(await _tick(db, MON_0600 + timedelta(minutes=1))) == ["failed", "started"]
    assert "no longer fit" in db.get(sched.SCHEDULES_DB, broken["id"])["last_detail"]


async def test_a_start_that_crashes_is_recorded_and_the_next_slot_still_fires(env):
    db, _, c = env
    wid = _publish(c)
    s = _schedule(c, wid)
    _made_at(db, s["id"], MON_0600 - timedelta(days=1))

    async def crash(*a, **k):
        raise RuntimeError("boom")

    assert await sched.tick(db, LOG, crash, now=MON_0600 + timedelta(minutes=1)) == []
    doc = db.get(sched.SCHEDULES_DB, s["id"])
    assert doc["last_outcome"] == "failed" and "RuntimeError" in doc["last_detail"]
    assert doc["last_slot"] == MON_0600.isoformat()
    assert await _tick(db, MON_0600 + timedelta(days=7, minutes=1)) == ["started"]


async def test_off_the_page_or_unpublished_takes_the_schedules_with_it(env):
    db, _, c = env
    wid = _publish(c)
    _schedule(c, wid)
    _as(PMC)
    assert c.delete(f"/workloads/{wid}/add", params={"project": "whimsy"}).status_code == 204
    assert sched.list_for(db) == []

    wid2 = _publish(c)
    _schedule(c, wid2)
    _as(ADMIN)
    assert c.delete(f"/workloads/admin/{wid2}").status_code == 204
    assert sched.list_for(db) == []


def test_a_pmc_of_one_project_cannot_touch_anothers_schedule(env):
    db, _, c = env
    wid = _publish(c, projects=["whimsy", "tomcat"])
    s = _schedule(c, wid)
    tomcat_pmc = {"uid": "asf:tpmc", "workspaces": [{"workspaceId": "project:tomcat", "role": "admin",
                                                       "displayName": "tomcat", "source": "ldap_committer"}]}
    _as(ADMIN)
    assert c.post(f"/workloads/{wid}/add", json={"project": "tomcat"}).status_code == 201
    _as(tomcat_pmc)
    body = {"project": "tomcat", "cadence": WEEKLY, "inputs": {"sourceRepo": "apache/tomcat"}}
    assert c.put(f"/workloads/{wid}/schedules/{s['id']}", json=body).status_code == 404
    assert c.delete(f"/workloads/{wid}/schedules/{s['id']}", params={"project": "tomcat"}).status_code == 404
    assert json.dumps(sched.list_for(db, "whimsy"))
