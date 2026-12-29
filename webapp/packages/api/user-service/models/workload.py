"""A workload: a deployed agent a site admin publishes for projects (B11).

Committers launch it for a project they belong to, from the Workloads page,
setting only the inputs listed in ``inputs``. ``fixed_inputs`` (tokens,
model profiles, the output repository) are the admin's: they are added to
every run and never sent to anyone but site admins. Those that are secrets
aren't sent to site admins either, once saved: they can be replaced, not
read (services.workload_service.is_secret).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

INPUT_NAME_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
WORKLOAD_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{0,63}\Z")
# A project's name, as auth.project_access.PROJECT_RE (not imported, to
# keep models free of the auth package).
PROJECT_NAME_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{0,63}\Z")


class WorkloadInput(BaseModel):
    """One input a committer sets. ``repository`` inputs only take the
    project's own repositories (decision 4 of the self-serve design)."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    label: str
    kind: Literal["repository", "text", "choice"] = "text"
    default: Optional[str] = None
    choices: List[str] = Field(default_factory=list)
    # A choice input can instead list a folder of a public GitHub repository,
    # "owner/repo/folder@branch", minus the names matching choices_exclude
    # (services/github_choices.py). ``choices`` is then the fallback.
    choices_from: Optional[str] = Field(None, alias="choicesFrom", max_length=400)
    choices_exclude: List[str] = Field(default_factory=list, alias="choicesExclude", max_length=200)
    required: bool = True
    help: Optional[str] = None
    # For text inputs: what a value must match, whole (Python re). Without
    # one, a text value is a plain token: letters, digits and ._/+@:=-, no
    # "..", no "//", no leading or trailing slash.
    pattern: Optional[str] = Field(None, max_length=500)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not INPUT_NAME_RE.match(v):
            raise ValueError("input names are identifiers")
        return v

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            try:
                re.compile(v)
            except re.error as e:
                raise ValueError(f"pattern does not compile: {e}")
        return v

    @model_validator(mode="after")
    def _choices(self) -> "WorkloadInput":
        if self.choices_from is not None:
            from services.github_choices import check_spec
            if self.kind != "choice":
                raise ValueError("only a choice input can list a folder")
            self.choices_from = check_spec(self.choices_from)
            # The default is checked against the live list when it is used.
            return self
        if self.kind == "choice" and not self.choices:
            raise ValueError(f"choice input {self.name!r} needs choices")
        if self.kind == "choice" and self.default is not None and self.default not in self.choices:
            raise ValueError(f"default of {self.name!r} is not one of its choices")
        return self


class WorkloadBody(BaseModel):
    """What a site admin sends to publish or change a workload."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field("", max_length=2000)
    deployment: str = Field(..., min_length=1, max_length=200)
    # Project names, or ["*"] for every project.
    projects: List[str] = Field(default_factory=lambda: ["*"])
    inputs: List[WorkloadInput] = Field(default_factory=list)
    fixed_inputs: Dict[str, Any] = Field(default_factory=dict, alias="fixedInputs")
    # Fixed inputs to treat as secrets whatever they are called.
    secret_inputs: List[str] = Field(default_factory=list, alias="secretInputs", max_length=200)
    # Per project, the repositories a repository input offers. A project not
    # listed gets a free-text field checked against the naming rule.
    repositories: Dict[str, List[str]] = Field(default_factory=dict)
    produces: Optional[str] = Field(None, max_length=500)
    memory_domain_note: Optional[str] = Field(None, alias="memoryNote", max_length=200)
    typical_duration: Optional[str] = Field(None, alias="typicalDuration", max_length=100)
    enabled: bool = True
    # Its runs propose actions on GitHub (docs/proposals.md), so a project's
    # PMC can save its own tokens to post the approved ones with.
    proposes: bool = False
    # On the page of every project it is offered to, new ones included, until
    # that project's PMC takes it off.
    every_page: bool = Field(False, alias="everyPage")

    @model_validator(mode="after")
    def _no_overlap(self) -> "WorkloadBody":
        names = [i.name for i in self.inputs]
        if len(names) != len(set(names)):
            raise ValueError("input names repeat")
        overlap = set(names) & set(self.fixed_inputs)
        if overlap:
            raise ValueError(f"inputs both set by committers and fixed: {sorted(overlap)}")
        bad = [p for p in self.projects if p != "*" and not PROJECT_NAME_RE.match(p)]
        bad += [p for p in self.repositories if not PROJECT_NAME_RE.match(p)]
        if bad:
            raise ValueError(f"not project names: {sorted(set(bad))}")
        return self


class PublishBody(WorkloadBody):
    """WorkloadBody, and the projects whose Workloads pages get it now, so a
    site admin needn't wait for each PMC. Not stored on the workload, but for
    "*", which sets everyPage."""

    add_to: List[str] = Field(default_factory=list, alias="addTo", max_length=200)
    # Saved secrets to leave as they are; their values are never sent out, so
    # the form can't send them back. None: the caller doesn't know of this.
    keep_secrets: Optional[List[str]] = Field(None, alias="keepSecrets", max_length=200)

    @model_validator(mode="after")
    def _add_to(self) -> "PublishBody":
        if "*" in self.add_to:
            self.every_page = True
            self.add_to = [p for p in self.add_to if p != "*"]
        bad = [p for p in self.add_to if not PROJECT_NAME_RE.match(p)]
        if bad:
            raise ValueError(f"not project names: {sorted(set(bad))}")
        kept = set(self.keep_secrets or [])
        both = kept & (set(self.fixed_inputs) | {i.name for i in self.inputs})
        if both:
            raise ValueError(f"kept as saved, and also set another way: {sorted(both)}")
        if "*" not in self.projects:
            outside = sorted(set(self.add_to) - set(self.projects))
            if outside:
                raise ValueError(f"not offered to: {outside}")
        return self


class SecretSaved(BaseModel):
    """Who saved a secret and when: shown in place of its value."""
    by: str
    at: datetime


class Workload(WorkloadBody):
    id: str
    secrets_saved: Dict[str, SecretSaved] = Field(default_factory=dict, alias="secretsSaved")
    published_by: Optional[str] = Field(None, alias="publishedBy")
    published_at: Optional[datetime] = Field(None, alias="publishedAt")
    updated_at: Optional[datetime] = Field(None, alias="updatedAt")


class PostingTokenBody(BaseModel):
    """A project's own token to post to one of its repositories with."""
    project: str = Field(..., min_length=1, max_length=64)
    repository: str = Field(..., min_length=1, max_length=140)
    # Never in an error message: pydantic would quote the value back.
    token: SecretStr


class RunWorkloadBody(BaseModel):
    project: str = Field(..., min_length=1, max_length=64)
    inputs: Dict[str, Any] = Field(default_factory=dict)


class Cadence(BaseModel):
    """When a schedule fires: every day, or every week on one day, at a time
    of day in UTC. A scan takes hours, so nothing finer."""
    model_config = ConfigDict(extra="forbid")

    every: Literal["day", "week"]
    # Monday is 0, as Python counts. Required for "week", refused for "day".
    weekday: Optional[int] = Field(None, ge=0, le=6)
    time: str = Field(..., pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def _weekday(self) -> "Cadence":
        if self.every == "week" and self.weekday is None:
            raise ValueError("A weekly schedule needs a weekday")
        if self.every == "day" and self.weekday is not None:
            raise ValueError("A daily schedule takes no weekday")
        return self


class ScheduleBody(BaseModel):
    """A project's schedule for one workload on its page. The inputs are what
    a member would type in the run form; blanks take the project's defaults
    at each firing."""
    project: str = Field(..., min_length=1, max_length=64)
    cadence: Cadence
    inputs: Dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
