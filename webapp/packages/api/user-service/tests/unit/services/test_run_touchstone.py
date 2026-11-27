"""A run's Touchstone verdict reaches run lists without their reading results.

The ASVS orchestrator returns Touchstone's evaluation as result["touchstone"].
Lists read only LIST_FIELDS, so the record stores a cut-down copy beside the
result, and summaries carry it."""
from __future__ import annotations

import pytest

from services.run_registry import LIST_FIELDS, RunRecord, touchstone_summary

pytestmark = pytest.mark.unit

FLAGGED = {
    "verdict": "out_of_bounds",
    "kinds": ["broken", "range", "made_up"],
    "reasons": ["3 sections skipped", "recall 0.41 below 0.62-0.80"] + [f"r{i}" for i in range(20)],
    "metrics": {"recall": {"value": 0.41, "low": 0.33, "high": 0.5}},
}


def test_the_summary_keeps_verdict_kinds_and_a_few_reasons():
    t = touchstone_summary({"findings": 12, "touchstone": FLAGGED})
    assert t["verdict"] == "out_of_bounds"
    assert t["kinds"] == ["broken", "range"]                   # unknown kinds dropped
    assert t["reasons"][:2] == ["3 sections skipped", "recall 0.41 below 0.62-0.80"]
    assert len(t["reasons"]) == 8 and "metrics" not in t


@pytest.mark.parametrize("result", [None, "text", {}, {"touchstone": "ok"},
                                    {"touchstone": {"verdict": "great"}}])
def test_no_summary_without_a_known_verdict(result):
    assert touchstone_summary(result) is None


def test_a_listed_run_carries_its_verdict():
    rec = RunRecord(run_id="r1", user_id="asf:akm", agent_name="asvs_orchestrate", project="tooling")
    rec.result = {"touchstone": FLAGGED}
    doc = rec.to_couch_doc()
    listed = {k: doc[k] for k in LIST_FIELDS if k in doc}        # what a list query returns
    assert "result" not in listed
    summary = RunRecord.from_couch_doc(listed).to_summary()
    assert summary["touchstone"]["verdict"] == "out_of_bounds"
    assert rec.to_summary()["touchstone"] == summary["touchstone"]


def test_a_run_without_touchstone_lists_as_before():
    rec = RunRecord(run_id="r2", user_id="asf:akm", agent_name="asvs_orchestrate")
    rec.result = {"findings": 3}
    assert "touchstone" not in rec.to_couch_doc() and "touchstone" not in rec.to_summary()
