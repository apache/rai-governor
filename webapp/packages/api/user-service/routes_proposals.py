"""Proposals: what workload runs suggest doing on GitHub, for a project's PMC
to approve (services/proposal_service.py). Someone who can see a run but
isn't on the PMC may read what that run proposed, and decides nothing."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth.project_access import PROJECT_RE, can_see_run, is_admin
from dependencies import get_db
from routes import get_current_user
from services import proposal_service as ps
from services.rate_limit import per_user

router = APIRouter(prefix="/proposals", tags=["proposals"])

_write_limit = [per_user("proposal_write", get_current_user)]


def _pmc(user: dict, project: str) -> str:
    """The project, for its PMC and site admins. 404 for anyone else, the
    same as for a project that isn't there."""
    if not PROJECT_RE.match(project or "") or not is_admin(user, project):
        raise HTTPException(status_code=404, detail="No such project")
    return project


def _sees_run(user: dict, project: str, run_id: Optional[str]) -> bool:
    from services.run_registry import get_run_registry

    if not run_id:
        return False
    try:
        rec = get_run_registry().get(run_id)
    except Exception:
        return False
    return bool(rec and rec.project == project and can_see_run(user, rec.user_id, rec.project))


@router.get("", dependencies=[per_user("memory_search", get_current_user)])
def list_proposals(
    project: str = Query(..., max_length=64),
    run: Optional[str] = Query(None, max_length=64),
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
) -> Dict[str, Any]:
    """A project's proposals, waiting and decided; ``run``: one run's. A
    committer may read those of a run they started."""
    can = bool(PROJECT_RE.match(project)) and is_admin(user, project)
    if not can and not _sees_run(user, project, run):
        raise HTTPException(status_code=404, detail="No such project")
    return {"project": project, "canApprove": can, **ps.list_for(db, project, run)}


class Ids(BaseModel):
    project: str = Field(..., min_length=1, max_length=64)
    ids: List[str] = Field(..., min_length=1, max_length=ps.MAX_PER_REQUEST)


class Apply(Ids):
    # Post although the issue or PR changed since the draft.
    force: bool = False


class Edit(BaseModel):
    project: str = Field(..., min_length=1, max_length=64)
    body: str = Field(..., max_length=60_000)


def _each(fn, db, project: str, ids: List[str], *args, **kw) -> Dict[str, Any]:
    """One after another: one that can't be done doesn't stop the rest."""
    out = []
    for pid in dict.fromkeys(ids):
        try:
            out.append(fn(db, project, pid, *args, **kw))
        except HTTPException as e:
            out.append({"id": pid, "status": "skipped", "error": str(e.detail)})
    return {"results": out}


@router.post("/apply", dependencies=_write_limit)
def apply(body: Apply, user: dict = Depends(get_current_user), db=Depends(get_db)) -> Dict[str, Any]:
    """Approve these: post each to GitHub. Each comes back with its state."""
    return _each(ps.apply_one, db, _pmc(user, body.project), body.ids, user, force=body.force)


@router.post("/dismiss", dependencies=_write_limit)
def dismiss(body: Ids, user: dict = Depends(get_current_user), db=Depends(get_db)) -> Dict[str, Any]:
    return _each(ps.set_status, db, _pmc(user, body.project), body.ids, user, "dismissed")


@router.post("/later", dependencies=_write_limit)
def later(body: Ids, user: dict = Depends(get_current_user), db=Depends(get_db)) -> Dict[str, Any]:
    return _each(ps.set_status, db, _pmc(user, body.project), body.ids, user, "later")


@router.post("/restore", dependencies=_write_limit)
def restore(body: Ids, user: dict = Depends(get_current_user), db=Depends(get_db)) -> Dict[str, Any]:
    return _each(ps.set_status, db, _pmc(user, body.project), body.ids, user, "pending")


@router.put("/{proposal_id}", dependencies=_write_limit)
def edit(proposal_id: str, body: Edit, user: dict = Depends(get_current_user), db=Depends(get_db)) -> Dict[str, Any]:
    """Change a waiting proposal's text before posting it."""
    return ps.edit_body(db, _pmc(user, body.project), proposal_id, user, body.body)
