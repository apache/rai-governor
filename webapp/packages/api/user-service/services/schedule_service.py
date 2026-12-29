"""Scheduled workload runs: a project's PMC sets a workload on its page to
run every day, or every week on one day, at a time in UTC.

A run fires as the project, ``schedule:<project>``, not as the person who
set the schedule: it keeps running when they leave the PMC, and the run is
the PMC's to see, like any run for the project. The schedule records who
set and last changed it.

Every API worker ticks (``tick``); one firing starts one run because a
worker first claims the slot by creating ``<schedule id>@<slot>`` in
``workload_schedule_firings``, which fails for every other worker. Those
documents are also the schedule's history.

A firing is skipped, and says why on the schedule, when the previous
scheduled run is still going, when it is more than SCHEDULE_MAX_LATE_HOURS
late (the service was down), or when the workload can no longer run here.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import HTTPException

from models.workload import Cadence, ScheduleBody
from time_utils import naive_utc_now

SCHEDULES_DB = "workload_schedules"
FIRINGS_DB = "workload_schedule_firings"

# A slot missed by more than this (the service was down) is skipped, not
# started late: a scan nobody expected at that hour is worse than none.
MAX_LATE = timedelta(hours=float(os.getenv("SCHEDULE_MAX_LATE_HOURS", "6")))
# How often each worker looks for schedules that are due.
TICK_SECONDS = float(os.getenv("SCHEDULE_TICK_SECONDS", "60"))
# A project may keep this many schedules on one workload.
MAX_PER_WORKLOAD = 10

LIVE = ("running", "queued")


def runner_uid(project: str) -> str:
    """Who a scheduled run goes out as: the project, never a person."""
    return f"schedule:{project}"


def runner_user(project: str) -> Dict[str, Any]:
    name = f"{project} schedule"
    return {"uid": runner_uid(project), "name": name, "displayName": name,
            "email": None, "is_site_admin": False, "workspaces": []}


# --- when ---------------------------------------------------------------------

def _period(c: Cadence) -> timedelta:
    return timedelta(days=1 if c.every == "day" else 7)


def latest_slot(c: Cadence, now: datetime) -> datetime:
    """The last time at or before ``now`` the cadence names."""
    hh, mm = (int(x) for x in c.time.split(":"))
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if c.every == "week":
        slot -= timedelta(days=(now.weekday() - c.weekday) % 7)
    if slot > now:
        slot -= _period(c)
    return slot


def next_slot(c: Cadence, now: datetime) -> datetime:
    """The first time after ``now`` the cadence names."""
    return latest_slot(c, now) + _period(c)


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.isoformat() if t else None


def _parse(s: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(s) if s else None


# --- storage ------------------------------------------------------------------

def _strip(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in ("_id", "_rev")} | {"id": doc["_id"]}


def list_for(db, project: Optional[str] = None, workload_id: Optional[str] = None) -> List[Dict[str, Any]]:
    out = []
    for d in db.list_all(SCHEDULES_DB):
        if project is not None and d.get("project") != project:
            continue
        if workload_id is not None and d.get("workload_id") != workload_id:
            continue
        out.append(_strip(d))
    out.sort(key=lambda s: s.get("created_at") or "")
    return out


def get(db, schedule_id: str, project: str, workload_id: str) -> Dict[str, Any]:
    """The schedule, if it is this project's for this workload: the same 404
    otherwise, so ids say nothing about other projects."""
    try:
        doc = db.get(SCHEDULES_DB, schedule_id)
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(status_code=404, detail="No such schedule")
        raise
    if doc.get("project") != project or doc.get("workload_id") != workload_id:
        raise HTTPException(status_code=404, detail="No such schedule")
    return doc


def _save(db, doc: Dict[str, Any], change: Callable[[Dict[str, Any]], None], tries: int = 4) -> Dict[str, Any]:
    """Apply ``change`` and save, re-reading and re-applying on a conflict:
    a firing and a PMC member may write the same schedule at once."""
    for attempt in range(tries):
        change(doc)
        try:
            saved = db.save(SCHEDULES_DB, doc["_id"], doc)
            doc["_rev"] = saved.get("rev", doc.get("_rev"))
            return doc
        except HTTPException as e:
            if e.status_code != 409 or attempt == tries - 1:
                raise
            doc = db.get(SCHEDULES_DB, doc["_id"])
    return doc


def create(db, workload_id: str, body: ScheduleBody, inputs: Dict[str, Any], uid: str,
           now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or naive_utc_now()
    if len(list_for(db, body.project, workload_id)) >= MAX_PER_WORKLOAD:
        raise HTTPException(status_code=400, detail=f"A workload can have at most {MAX_PER_WORKLOAD} schedules")
    sid = str(uuid.uuid4())
    doc = {
        "_id": sid,
        "project": body.project,
        "workload_id": workload_id,
        "cadence": body.cadence.model_dump(),
        "inputs": inputs,
        "enabled": body.enabled,
        "created_by": uid, "created_at": _iso(now),
        "updated_by": uid, "updated_at": _iso(now),
        # Slots up to now are behind it: a new schedule waits for the next.
        "last_slot": _iso(latest_slot(body.cadence, now)),
    }
    saved = db.save(SCHEDULES_DB, sid, doc)
    doc["_rev"] = saved.get("rev")
    return doc


def update(db, doc: Dict[str, Any], body: ScheduleBody, inputs: Dict[str, Any], uid: str,
           now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or naive_utc_now()
    resume = body.enabled and not doc.get("enabled")
    recadence = body.cadence.model_dump() != doc.get("cadence")

    def change(d):
        d.update(cadence=body.cadence.model_dump(), inputs=inputs, enabled=body.enabled,
                 updated_by=uid, updated_at=_iso(now))
        # A new time, or switching it back on, never fires for a slot that
        # passed before the change.
        if resume or recadence:
            d["last_slot"] = _iso(max(latest_slot(body.cadence, now), _parse(d.get("last_slot")) or datetime.min))
    return _save(db, doc, change)


def delete(db, schedule_id: str) -> None:
    db.delete(SCHEDULES_DB, schedule_id)


def delete_for(db, project: str, workload_id: str) -> None:
    """A workload off a project's page takes its schedules with it."""
    for s in list_for(db, project, workload_id):
        try:
            db.delete(SCHEDULES_DB, s["id"])
        except HTTPException as e:
            if e.status_code != 404:
                raise


def view(s: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or naive_utc_now()
    c = Cadence(**s["cadence"])
    return {
        "id": s.get("id") or s["_id"],
        "project": s["project"],
        "workloadId": s["workload_id"],
        "cadence": s["cadence"],
        "inputs": s.get("inputs") or {},
        "enabled": bool(s.get("enabled")),
        "runsAs": runner_uid(s["project"]),
        "createdBy": s.get("created_by"), "createdAt": s.get("created_at"),
        "updatedBy": s.get("updated_by"), "updatedAt": s.get("updated_at"),
        "nextRunAt": _iso(next_slot(c, now)) if s.get("enabled") else None,
        "last": ({"slot": s.get("last_fired_slot"), "outcome": s.get("last_outcome"),
                  "runId": s.get("last_run_id"), "detail": s.get("last_detail")}
                 if s.get("last_outcome") else None),
    }


# --- firing -------------------------------------------------------------------

def claim(db, schedule_id: str, slot: datetime) -> bool:
    """Whether this worker gets to fire this slot. Creating the firing
    document without a revision fails for every worker but the first."""
    fid = f"{schedule_id}@{_iso(slot)}"
    try:
        db.get(FIRINGS_DB, fid)
        return False
    except HTTPException as e:
        if e.status_code != 404:
            raise
    try:
        db.save(FIRINGS_DB, fid, {"_id": fid, "schedule_id": schedule_id, "slot": _iso(slot),
                                  "claimed_at": _iso(naive_utc_now())})
        return True
    except HTTPException as e:
        if e.status_code == 409:
            return False
        raise


def _record(db, schedule_id: str, slot: datetime, outcome: str, detail: Optional[str] = None,
            run_id: Optional[str] = None, disable: bool = False) -> None:
    def change(d):
        d.update(last_slot=_iso(max(slot, _parse(d.get("last_slot")) or datetime.min)),
                 last_fired_slot=_iso(slot), last_outcome=outcome, last_detail=detail)
        if run_id:
            d["last_run_id"] = run_id
        if disable:
            d["enabled"] = False
    try:
        doc = db.get(SCHEDULES_DB, schedule_id)
    except HTTPException as e:
        if e.status_code == 404:
            return  # deleted while it fired
        raise
    _save(db, doc, change)
    fid = f"{schedule_id}@{_iso(slot)}"
    try:
        f = db.get(FIRINGS_DB, fid)
        f.update(outcome=outcome, detail=detail, run_id=run_id)
        db.save(FIRINGS_DB, fid, f)
    except HTTPException:
        pass  # the history line is a nicety; the schedule holds the outcome


def _still_going(run_id: Optional[str]) -> bool:
    if not run_id:
        return False
    from services.run_registry import get_run_registry
    rec = get_run_registry().get(run_id)
    return bool(rec and rec.status in LIVE)


Starter = Callable[..., Awaitable[Dict[str, Any]]]


async def fire_if_due(db, s: Dict[str, Any], now: datetime, start: Starter, logger) -> Optional[str]:
    """Start the schedule's run if a slot is due and this worker claims it.
    Returns the outcome, or None when there was nothing to do here."""
    import asyncio
    from services import workload_service as ws

    c = Cadence(**s["cadence"])
    slot = latest_slot(c, now)
    last = _parse(s.get("last_slot"))
    if last is not None and slot <= last:
        return None
    if not await asyncio.to_thread(claim, db, s["id"], slot):
        return None

    async def done(outcome, detail=None, run_id=None, disable=False):
        await asyncio.to_thread(_record, db, s["id"], slot, outcome, detail, run_id, disable)
        logger.log("workload_schedule", f"Schedule {s['id']} ({s['project']}): {outcome}"
                   + (f": {detail}" if detail else ""),
                   level="INFO" if outcome == "started" else "WARNING",
                   metadata={"schedule_id": s["id"], "project": s["project"], "slot": _iso(slot),
                             "outcome": outcome, "run_id": run_id})
        return outcome

    if now - slot > MAX_LATE:
        return await done("skipped", f"missed: due at {_iso(slot)}, the service was not running")
    if await asyncio.to_thread(_still_going, s.get("last_run_id")):
        return await done("skipped", "the previous scheduled run was still going")
    project = s["project"]
    try:
        w = await asyncio.to_thread(ws.get_workload, db, s["workload_id"])
    except HTTPException as e:
        if e.status_code == 404:
            return await done("failed", "the workload is no longer published", disable=True)
        raise
    entry = await asyncio.to_thread(ws.added_one, db, project, w.id)
    if entry is None or not ws.published_for(w, project):
        # Switched off in the catalog is a pause: try again next time.
        return await done("skipped", "the workload is switched off or not offered to this project")
    try:
        # Off the event loop: a choice may be checked against a list on GitHub.
        run_inputs, stored = await asyncio.to_thread(
            ws.resolve_inputs, w, project, s.get("inputs") or {}, entry.get("defaults"))
    except HTTPException as e:
        return await done("failed", f"its inputs no longer fit the workload: {e.detail}")
    try:
        out = await start(w.deployment, run_inputs, runner_user(project), db, logger,
                          project=project, workload_id=w.id, stored_inputs=stored,
                          secrets=ws.secret_values(w), schedule_id=s["id"])
    except HTTPException as e:
        return await done("failed", str(e.detail))
    except Exception as e:  # recorded, so the slot doesn't stay claimed with no outcome
        await done("failed", f"could not start: {type(e).__name__}")
        raise
    return await done("started", run_id=out["runId"])


async def tick(db, logger, start: Starter, now: Optional[datetime] = None) -> List[str]:
    """Fire every enabled schedule that is due. One schedule's trouble never
    stops the others."""
    import asyncio
    now = now or naive_utc_now()
    out = []
    for s in await asyncio.to_thread(list_for, db):
        if not s.get("enabled"):
            continue
        try:
            got = await fire_if_due(db, s, now, start, logger)
        except Exception as exc:
            logger.log("workload_schedule_error", f"Schedule {s.get('id')} failed to fire: {exc}",
                       level="WARNING", metadata={"schedule_id": s.get("id")})
            continue
        if got:
            out.append(got)
    return out
