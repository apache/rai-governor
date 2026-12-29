"""Published workloads (B11): storage, who sees them, and the inputs a run gets.

Kept in the ``workloads`` collection. Committers see a workload only for
projects it is published to, and never its fixed inputs; site admins see
and change everything but saved secrets, which they can only replace.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException

from models.workload import SecretSaved, Workload, WorkloadBody
from services.github_choices import choices_for

WORKLOADS_DB = "workloads"
# Which published workloads each project has added to its page, with the
# project's own defaults. One doc per pair: "<project>:<workload id>".
PROJECT_WORKLOADS_DB = "project_workloads"

# What a run record keeps in place of an admin-set input's value.
FIXED_PLACEHOLDER = "(set by a site admin)"

MAX_TEXT_INPUT = 500

# A text input's value without an admin pattern: something an agent can put
# in a URL path or a config line without changing what it addresses. Run
# inputs reach agents that build GitHub URLs and line-based configs from
# them, with the admin's tokens: "../../other/tarball/main" or a newline and
# "repo: apache/other" would aim those tokens elsewhere.
TEXT_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._/+@:=-]{0,199}\Z")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")

# Path segments that name the API's own routes, not a workload: "/admin",
# "/projects", and the "/add" and "/run" after an id ("/admin/add" would
# otherwise be read as workload "admin" + "/add").
RESERVED_IDS = {"admin", "projects", "add", "run"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "workload"
    return s if s[0].isalnum() else "w" + s


def list_workloads(db) -> List[Workload]:
    out = []
    for doc in db.list_all(WORKLOADS_DB):
        try:
            out.append(Workload(**_strip(doc)))
        except Exception:
            continue
    out.sort(key=lambda w: w.name.lower())
    return out


def get_workload(db, workload_id: str) -> Workload:
    try:
        return Workload(**_strip(db.get(WORKLOADS_DB, workload_id)))
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(status_code=404, detail="No such workload")
        raise


def _strip(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in doc.items() if not k.startswith("_")}


def _dump(w: Workload) -> Dict[str, Any]:
    return w.model_dump(mode="json", by_alias=True)


def _settle_secrets(body: WorkloadBody, uid: str, old: Optional[Workload] = None) -> Dict[str, Any]:
    """The workload's fields from ``body``, with the saved secrets it keeps
    put back from ``old``.

    A secret's value never leaves the server, so nothing here may turn one
    into a value that does: a kept secret stays marked as one, and can't be
    kept while the workload is pointed at another agent, which would be
    handed it.
    """
    fields = {k: v for k, v in body.model_dump(by_alias=True).items() if k not in ("addTo", "keepSecrets")}
    fixed = dict(fields["fixedInputs"])
    saved = {k: old.fixed_inputs[k] for k in secret_names(old)} if old else {}
    keep = getattr(body, "keep_secrets", None)
    if keep is None:
        lost = sorted(set(saved) - set(fixed))
        if lost:
            # A page loaded before secrets were kept back: it doesn't know
            # they exist, and saving would drop them.
            raise HTTPException(status_code=409, detail=(
                f"This page is out of date and would drop {', '.join(lost)}. Reload it and try again."))
    missing = sorted(set(keep or []) - set(saved))
    if missing:
        raise HTTPException(status_code=400, detail=f"No saved value for {', '.join(missing)}: enter one")
    if keep and body.deployment != old.deployment:
        raise HTTPException(status_code=400, detail=(
            f"The agent changed, so enter {', '.join(sorted(keep))} again"))
    marked = set(fields["secretInputs"]) | set(keep or [])
    fixed.update({k: saved[k] for k in keep or []})
    for k in marked & set(fixed):
        if not isinstance(fixed[k], str):
            raise HTTPException(status_code=400, detail=f"{k} is a secret, so it must be text")
    fields["fixedInputs"] = fixed
    fields["secretInputs"] = sorted(marked & set(fixed))
    now = _now()
    fields["secretsSaved"] = {
        k: (old.secrets_saved.get(k) if k in (keep or []) else SecretSaved(by=uid, at=now))
        for k, v in fixed.items() if is_secret(k, v, marked)}
    fields["secretsSaved"] = {k: v for k, v in fields["secretsSaved"].items() if v}
    return fields


def create_workload(db, body: WorkloadBody, uid: str) -> Workload:
    fields = _settle_secrets(body, uid)
    base = _slug(body.name)
    if base in RESERVED_IDS:
        base = f"w-{base}"
    existing = {w.id for w in list_workloads(db)}
    wid = base if base not in existing else f"{base}-{secrets.token_hex(2)}"
    now = _now()
    w = Workload(**fields, id=wid, publishedBy=uid, publishedAt=now, updatedAt=now)
    db.save(WORKLOADS_DB, wid, _dump(w))
    return w


def update_workload(db, workload_id: str, body: WorkloadBody, uid: str) -> Workload:
    old = get_workload(db, workload_id)
    w = Workload(**_settle_secrets(body, uid, old), id=old.id, publishedBy=old.published_by,
                 publishedAt=old.published_at, updatedAt=_now())
    doc = _dump(w)
    try:
        doc["_rev"] = db.get(WORKLOADS_DB, workload_id).get("_rev")
    except Exception:
        pass
    db.save(WORKLOADS_DB, workload_id, doc)
    # Projects it's no longer offered to lose it from their page, so offering
    # it to them again later doesn't put it back without their PMC adding it.
    # (Switching it off keeps them: that's a pause.)
    if "*" not in w.projects:
        for entry in _entries(db, workload_id=workload_id):
            if entry.get("project") not in w.projects:
                remove_from_project(db, entry["project"], workload_id, missing_ok=True)
    return w


def delete_workload(db, workload_id: str) -> None:
    get_workload(db, workload_id)
    db.delete(WORKLOADS_DB, workload_id)
    # Projects that added it lose the module; their runs stay.
    for entry in _entries(db, workload_id=workload_id):
        remove_from_project(db, entry["project"], workload_id, missing_ok=True)


# --- a project's page: the workloads it has added -----------------------------

# The project's own tokens to post approved proposals with, on its entry for
# the workload: {repository, lower case: {repository, value, by, at}}. Read
# only by project_posting_token; entry_view leaves them out.
ENTRY_TOKENS = "posting_tokens"
PRINTABLE_RE = re.compile(r"\A[\x21-\x7e]{20,1000}\Z")


def entry_view(doc: Dict[str, Any]) -> Dict[str, Any]:
    """A page entry as it may be sent out."""
    return {k: v for k, v in _strip(doc).items() if k != ENTRY_TOKENS}


def posting_tokens_view(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """For which repositories the project saved a token, by whom and when."""
    return [{k: t.get(k) for k in ("repository", "by", "at")}
            for _, t in sorted((entry.get(ENTRY_TOKENS) or {}).items())]


def takes_posting_tokens(w: Workload) -> bool:
    return w.proposes or any(is_posting_token(k) for k in w.fixed_inputs)


def set_posting_token(db, w: Workload, project: str, repo: str, token: Optional[str], uid: str) -> List[Dict[str, Any]]:
    """Save, replace or (None) remove the project's token for a repository."""
    doc = _page_doc(db, w, project)
    tokens = dict(doc.get(ENTRY_TOKENS) or {})
    if token is None:
        # Whatever the rules say now: a token can always be taken back.
        if tokens.pop(repo.lower(), None) is None:
            raise HTTPException(status_code=404, detail=f"No token saved for {repo}")
    else:
        if not takes_posting_tokens(w):
            raise HTTPException(status_code=400, detail=f"{w.name} doesn't propose actions on GitHub")
        if not repo_allowed(w, project, repo):
            raise HTTPException(status_code=403, detail=f"{repo} is not one of {project}'s repositories")
        token = token.strip()
        if not PRINTABLE_RE.match(token):
            raise HTTPException(status_code=400, detail="That doesn't look like a GitHub token")
        tokens[repo.lower()] = {"repository": repo, "value": token, "by": uid, "at": _now().isoformat()}
    doc[ENTRY_TOKENS] = tokens
    db.save(PROJECT_WORKLOADS_DB, _pw_id(project, w.id), doc)
    return posting_tokens_view(doc)


def project_posting_token(db, w: Workload, project: str, repo: str) -> str:
    """The token to post to a repository with, or "": the project's own, or
    else a site admin's (posting_token)."""
    mine = ((added_one(db, project, w.id) or {}).get(ENTRY_TOKENS) or {}).get(repo.lower()) or {}
    return mine.get("value") or posting_token(w, repo)

def _pw_id(project: str, workload_id: str) -> str:
    return f"{project}:{workload_id}"


def _entries(db, **match: str) -> List[Dict[str, Any]]:
    """Page entries matching every field given (project=, workload_id=)."""
    docs = db.find(PROJECT_WORKLOADS_DB, dict(match))
    # A backend's find may be looser than asked; keep only exact matches.
    return [_strip(d) for d in docs if all(d.get(k) == v for k, v in match.items())]


def adopters(db) -> Dict[str, List[str]]:
    """For each workload id, the projects that have it on their page."""
    out: Dict[str, List[str]] = {}
    for d in db.list_all(PROJECT_WORKLOADS_DB):
        if d.get("workload_id") and d.get("project") and not d.get("removed"):
            out.setdefault(d["workload_id"], []).append(d["project"])
    return {k: sorted(v) for k, v in out.items()}


def _implied(w: Workload, project: str) -> Optional[Dict[str, Any]]:
    """The entry a project has without one being stored: the workload is on
    every page."""
    if not (w.every_page and ("*" in w.projects or project in w.projects)):
        return None
    return {"project": project, "workload_id": w.id, "added_by": w.published_by,
            "added_at": w.published_at.isoformat() if w.published_at else None, "defaults": {}}


def added(db, project: str) -> List[Dict[str, Any]]:
    """The project's added workloads, in the order they were added."""
    docs = _entries(db, project=project)
    own = {d["workload_id"] for d in docs}
    docs = [d for d in docs if not d.get("removed")]
    docs += [d for w in list_workloads(db) if w.id not in own and (d := _implied(w, project))]
    docs.sort(key=lambda d: d.get("added_at") or "")
    return docs


def added_one(db, project: str, workload_id: str) -> Optional[Dict[str, Any]]:
    try:
        doc = _strip(db.get(PROJECT_WORKLOADS_DB, _pw_id(project, workload_id)))
    except HTTPException as e:
        if e.status_code != 404:
            raise
        try:
            return _implied(get_workload(db, workload_id), project)
        except HTTPException as gone:
            if gone.status_code == 404:
                return None
            raise
    return None if doc.get("removed") else doc


def check_defaults(w: Workload, project: str, defaults: Dict[str, Any]) -> Dict[str, str]:
    """A project's defaults for a workload: only its committer inputs, each
    held to the same rules as a run's value. Blank means no default."""
    names = {i.name: i for i in w.inputs}
    extra = sorted(set(defaults or {}) - set(names))
    if extra:
        raise HTTPException(status_code=400, detail=f"Not inputs of this workload: {', '.join(extra)}")
    out = {}
    for k, v in (defaults or {}).items():
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        out[k] = check_value(w, names[k], project, v)
    return out


def add_to_project(db, w: Workload, project: str, uid: str, defaults: Dict[str, Any]) -> Dict[str, Any]:
    if added_one(db, project, w.id):
        raise HTTPException(status_code=409, detail=f"{w.name} is already on {project}'s page")
    doc = {"project": project, "workload_id": w.id, "added_by": uid,
           "added_at": _now().isoformat(), "defaults": check_defaults(w, project, defaults)}
    db.save(PROJECT_WORKLOADS_DB, _pw_id(project, w.id), {**doc, **_rev(db, project, w.id)})
    return doc


def _rev(db, project: str, workload_id: str) -> Dict[str, str]:
    """What CouchDB wants to write over an entry marked removed."""
    try:
        rev = db.get(PROJECT_WORKLOADS_DB, _pw_id(project, workload_id)).get("_rev")
    except HTTPException as e:
        if e.status_code == 404:
            return {}
        raise
    return {"_rev": rev} if rev else {}


def _page_doc(db, w: Workload, project: str) -> Dict[str, Any]:
    """The project's entry for a workload, to change and save."""
    doc = added_one(db, project, w.id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"{w.name} isn't on {project}'s page")
    return {**doc, **_rev(db, project, w.id)}


def keep_on_page(db, w: Workload, project: str) -> None:
    """Store the entry of a workload that is on every page, once the project
    relies on it: it stays if the site admin ends that."""
    doc = _page_doc(db, w, project)
    if "_rev" not in doc:
        db.save(PROJECT_WORKLOADS_DB, _pw_id(project, w.id), doc)


def set_project_defaults(db, w: Workload, project: str, defaults: Dict[str, Any]) -> Dict[str, Any]:
    doc = _page_doc(db, w, project)
    doc["defaults"] = check_defaults(w, project, defaults)
    db.save(PROJECT_WORKLOADS_DB, _pw_id(project, w.id), doc)
    return entry_view(doc)


def remove_from_project(db, project: str, workload_id: str, missing_ok: bool = False) -> None:
    # Its schedules go with it, however it leaves the page.
    from services import schedule_service
    schedule_service.delete_for(db, project, workload_id)
    if not missing_ok:   # its PMC takes it off, rather than the workload going
        if added_one(db, project, workload_id) is None:
            raise HTTPException(status_code=404, detail="Not on this project's page")
        if _implied(get_workload(db, workload_id), project):
            # Remembered, or it would be back at once.
            db.save(PROJECT_WORKLOADS_DB, _pw_id(project, workload_id), {
                "project": project, "workload_id": workload_id, "removed": True, "removed_at": _now().isoformat(),
                **_rev(db, project, workload_id)})
            return
    try:
        db.delete(PROJECT_WORKLOADS_DB, _pw_id(project, workload_id))
    except HTTPException as e:
        if e.status_code == 404:
            return
        raise


def live_defaults(w: Workload, project: str, defaults: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The project's stored defaults that still hold: for inputs members
    still set, and passing today's checks. The admin may have changed the
    inputs, the choices, a pattern or the repository list since the PMC set
    them; a stale one is dropped, so the page shows and the run uses the
    same fallback."""
    inputs = {i.name: i for i in w.inputs}
    out = {}
    for k, v in (defaults or {}).items():
        i = inputs.get(k)
        if i is None or v is None or (isinstance(v, str) and not v.strip()):
            continue
        try:
            out[k] = check_value(w, i, project, v)
        except HTTPException:
            continue
    return out


def published_for(w: Workload, project: str) -> bool:
    return w.enabled and ("*" in w.projects or project in w.projects)


# Fixed inputs holding the GitHub tokens that approved proposals are posted
# with (services.proposal_service): "postingToken:owner/name" for one
# repository, "postingToken" for any without its own. They can write, so no
# run is given one and members aren't told of them.
POSTING_TOKEN = "postingToken"


def is_posting_token(name: str) -> bool:
    return name == POSTING_TOKEN or name.startswith(f"{POSTING_TOKEN}:")


def posting_token(w: Workload, repo: str) -> str:
    """The token to post to a repository with, or "". GitHub's repository
    names ignore case."""
    mine = f"{POSTING_TOKEN}:{repo}".lower()
    for k, v in w.fixed_inputs.items():
        if k.lower() == mine and isinstance(v, str) and v.strip():
            return v.strip()
    v = w.fixed_inputs.get(POSTING_TOKEN)
    return v.strip() if isinstance(v, str) else ""


def repo_allowed(w: Workload, project: str, repo: str) -> bool:
    """Whether a repository is the project's, for this workload: on the
    admin's list for the project if there is one, else by the naming rule."""
    listed = w.repositories.get(project)
    return (repo in listed) if listed else bool(repository_rule(project).match(repo))


def repository_rule(project: str) -> re.Pattern:
    """A project's repositories by ASF naming: apache/<project> and
    apache/<project>-<anything>."""
    return re.compile(rf"\Aapache/{re.escape(project)}(-[A-Za-z0-9._-]+)?\Z")


def public_view(w: Workload, project: str, project_defaults: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What a project member sees: no deployment, no fixed values. The
    project's own defaults, where it set them, replace the workload's."""
    project_defaults = live_defaults(w, project, project_defaults)
    repos = list(w.repositories.get(project) or [])
    inputs = []
    for i in w.inputs:
        d = i.model_dump()
        if i.kind == "choice":
            d["choices"] = choices_for(i)
            if d.get("default") not in d["choices"]:
                d["default"] = None   # a listed folder no longer has it
        # Where the list comes from is the admin's business.
        d.pop("choices_from", None)
        d.pop("choices_exclude", None)
        d["workloadDefault"] = d.get("default")
        if project_defaults and project_defaults.get(i.name):
            d["default"] = project_defaults[i.name]
        if i.kind == "repository":
            d["choices"] = repos
            d["pattern"] = repository_rule(project).pattern[2:-2]
            if d.get("default") and repos and d["default"] not in repos:
                d["default"] = repos[0]
            if not d.get("default") and repos:
                d["default"] = repos[0]
        inputs.append(d)
    return {
        "id": w.id,
        "name": w.name,
        "description": w.description,
        "inputs": inputs,
        "fixedInputNames": sorted(k for k in w.fixed_inputs if not is_posting_token(k)),
        "produces": w.produces,
        "memoryNote": w.memory_domain_note,
        "typicalDuration": w.typical_duration,
    }


def catalog_entry(w: Workload, project: str) -> Dict[str, Any]:
    """A workload a project could add: enough to choose it and set its
    defaults."""
    v = public_view(w, project)
    return {k: v[k] for k in ("id", "name", "description", "inputs", "fixedInputNames", "produces", "typicalDuration")}


SECRET_NAME_RE = re.compile(r"token|secret|password|passwd|pwd|passphrase|key|pat\b|credential|auth", re.I)


def is_secret(name: str, value: Any, marked) -> bool:
    """A fixed input that is a secret: marked as one, or text whose name says
    so (``maxTokens: 5`` isn't). One left blank has nothing to keep back."""
    return isinstance(value, str) and bool(value) and (name in marked or bool(SECRET_NAME_RE.search(name)))


def secret_names(w: Workload) -> List[str]:
    return sorted(k for k, v in w.fixed_inputs.items() if is_secret(k, v, w.secret_inputs))


def secret_values(w: Workload) -> List[str]:
    """The fixed inputs to keep out of everything a run shows its project
    (result, error, ops log, trace): the secrets. The rest (an
    output repository, a directory) stay readable, so members can find what
    the run published; all of them are names only in the run's inputs."""
    return [w.fixed_inputs[k] for k in secret_names(w) if len(w.fixed_inputs[k]) >= 6]


def admin_view(w: Workload) -> Dict[str, Any]:
    """What a site admin sees: all of it but the secrets' values. For each of
    those, that it is saved, by whom and when (null for one saved before
    that was recorded)."""
    v = _dump(w)
    saved = v.pop("secretsSaved")
    v["savedSecrets"] = [{"name": k, "by": (saved.get(k) or {}).get("by"), "at": (saved.get(k) or {}).get("at")}
                         for k in secret_names(w)]
    for k in secret_names(w):
        del v["fixedInputs"][k]
    return v


def check_value(w: Workload, i, project: str, v: Any) -> str:
    """One committer input's value, checked: text, no control characters,
    a choice among its choices, a repository the project's, other text
    matching the admin's pattern or else a plain token."""
    if not isinstance(v, str):
        raise HTTPException(status_code=400, detail=f"{i.label} must be text")
    v = v.strip()
    if len(v) > MAX_TEXT_INPUT:
        raise HTTPException(status_code=400, detail=f"{i.label} is too long")
    if CONTROL_RE.search(v):
        raise HTTPException(status_code=400, detail=f"{i.label} has a control character")
    if i.kind == "choice":
        offered = choices_for(i)
        if v not in offered:
            some = ", ".join(offered[:20]) + (", …" if len(offered) > 20 else "")
            raise HTTPException(status_code=400, detail=f"{i.label} must be one of {some}")
    elif i.kind == "repository":
        # An admin's list is the whole rule; without one, the naming rule.
        if not repo_allowed(w, project, v):
            raise HTTPException(status_code=403, detail=f"{v} is not one of {project}'s repositories")
    elif i.pattern:
        if not re.fullmatch(i.pattern, v):
            raise HTTPException(status_code=400, detail=f"{i.label} is not in the form this workload takes")
    elif not TEXT_RE.match(v) or ".." in v or "//" in v or v.endswith("/"):
        raise HTTPException(status_code=400,
                            detail=f"{i.label} may hold letters, digits and . _ / + @ : = - only, without .. or //")
    return v


def resolve_inputs(w: Workload, project: str, given: Dict[str, Any],
                   project_defaults: Optional[Dict[str, str]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The run's input dict, and what its record keeps.

    Refuses inputs the workload doesn't list (so a committer can't set or
    override a fixed one), fills defaults (the project's, then the
    workload's), checks every value.
    """
    names = {i.name for i in w.inputs}
    extra = sorted(set(given) - names)
    if extra:
        raise HTTPException(status_code=400, detail=f"Not inputs of this workload: {', '.join(extra)}")
    project_defaults = live_defaults(w, project, project_defaults)
    out: Dict[str, Any] = {}
    for i in w.inputs:
        v = given.get(i.name)
        if v is None or (isinstance(v, str) and not v.strip()):
            v = (project_defaults or {}).get(i.name) or i.default
            if i.kind == "repository" and not v and w.repositories.get(project):
                v = w.repositories[project][0]
        if v is None or (isinstance(v, str) and not v.strip()):
            if i.required:
                raise HTTPException(status_code=400, detail=f"{i.label} is required")
            continue
        out[i.name] = check_value(w, i, project, v)
    fixed = {k: v for k, v in w.fixed_inputs.items() if not is_posting_token(k)}
    run_inputs = {**out, **fixed}
    # (The run scrubs the fixed values from what it shows: secret_values.)
    stored = {**out, **{k: FIXED_PLACEHOLDER for k in fixed}}
    return run_inputs, stored
