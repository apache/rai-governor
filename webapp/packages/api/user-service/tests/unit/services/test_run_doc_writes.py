"""Writes to a run doc from different places must not undo each other.

The event checkpoint (ISSUE-017), completion, stop requests from another
worker, and the orphan sweep (ISSUE-022) all write the same CouchDB doc.
Each one reads, changes and saves; on a revision conflict it reads again and
decides again. The fake below behaves like CouchDB: it returns copies and
answers a save with a stale ``_rev`` with 409. ``between`` runs another
writer between a reader's get and its save, which is the race.
"""

import copy
from datetime import timedelta

import pytest
from fastapi import HTTPException

from services import run_registry as rr
from time_utils import naive_utc_now


class RevDB:
    def __init__(self):
        self.docs = {}
        self.between = []  # one-shot callbacks, run just before a save

    def get(self, db, doc_id):
        if (db, doc_id) not in self.docs:
            raise HTTPException(status_code=404, detail="not found")
        return copy.deepcopy(self.docs[(db, doc_id)])

    def save(self, db, doc_id, doc):
        if self.between:
            self.between.pop(0)()
        return self.raw_save(db, doc_id, doc)

    def raw_save(self, db, doc_id, doc):
        current = self.docs.get((db, doc_id))
        if current is not None and doc.get("_rev") != current["_rev"]:
            raise HTTPException(status_code=409, detail="conflict")
        doc = copy.deepcopy(doc)
        doc["_id"] = doc_id
        doc["_rev"] = str(int(current["_rev"]) + 1 if current else 1)
        self.docs[(db, doc_id)] = doc
        return {"id": doc_id, "rev": doc["_rev"]}

    def find(self, db, selector=None, limit=None, **_):
        out = []
        for (name, _id), doc in self.docs.items():
            if name == db and all(doc.get(k) == v for k, v in (selector or {}).items()):
                out.append(copy.deepcopy(doc))
        return out

    def delete(self, db, doc_id):
        self.docs.pop((db, doc_id), None)

    def ensure_index(self, *a, **k):
        pass

    def stored(self, run_id):
        return self.docs[(rr.RUN_REGISTRY_DB, run_id)]


def _other_writer(db, run_id, **changes):
    """Another worker updating the doc on the current revision."""
    def write():
        doc = db.get(rr.RUN_REGISTRY_DB, run_id)
        doc.update(changes)
        db.raw_save(rr.RUN_REGISTRY_DB, run_id, doc)
    return write


@pytest.fixture
def setup():
    db = RevDB()
    reg = rr.RunRegistry(db=db)
    record = reg.new_record(user_id="u", agent_name="a")
    record.trace.append({"n": 1})
    return db, reg, record


def test_a_checkpoint_does_not_reopen_a_run_finished_meanwhile(setup):
    db, reg, record = setup
    db.between.append(_other_writer(db, record.run_id, status="success", result="ok"))

    assert reg.checkpoint_events() == 0
    assert db.stored(record.run_id)["status"] == "success"
    assert db.stored(record.run_id)["result"] == "ok"


def test_completion_lands_after_a_checkpoint_wrote_in_between(setup):
    db, reg, record = setup
    db.between.append(_other_writer(db, record.run_id, events=[{"n": 1}]))

    reg.mark_complete(record, status="success", result="ok")
    stored = db.stored(record.run_id)
    assert stored["status"] == "success"
    assert stored["result"] == "ok"


def test_a_stop_request_survives_a_checkpoint(setup):
    db, reg, record = setup
    other = rr.RunRegistry(db=db)
    # The stop request from another worker lands between the checkpoint's
    # read and its save.
    db.between.append(lambda: other.request_stop(record.run_id, "u"))

    assert reg.checkpoint_events() == 1
    stored = db.stored(record.run_id)
    assert stored["stop_requested"] is True
    assert stored["events"] == [{"n": 1, "seq": 1}]  # numbered by the trace


def test_completion_keeps_a_stop_request_made_elsewhere(setup):
    db, reg, record = setup
    db.between.append(_other_writer(db, record.run_id, stop_requested=True))

    reg.mark_complete(record, status="stopped")
    stored = db.stored(record.run_id)
    assert stored["status"] == "stopped"
    assert stored["stop_requested"] is True


def test_the_sweep_does_not_close_a_run_that_finished_meanwhile(setup, monkeypatch):
    db, reg, _ = setup
    monkeypatch.setattr(rr, "WORKER_DEAD_AFTER_SECONDS", 120.0)
    now = naive_utc_now()
    db.raw_save(rr.RUN_REGISTRY_DB, "r-x", {
        "type": "run", "run_id": "r-x", "user_id": "u", "agent_name": "a",
        "status": "running", "worker_id": "gone",
        "started_at": (now - timedelta(seconds=600)).isoformat(),
    })
    db.between.append(_other_writer(db, "r-x", status="success"))

    assert reg.reconcile_orphans(now=now) == 0
    assert db.stored("r-x")["status"] == "success"


def test_a_stored_copy_of_a_running_run_is_read_again(setup):
    db, _, record = setup
    reader = rr.RunRegistry(db=db)  # another worker
    assert reader.get(record.run_id).status == "running"
    _other_writer(db, record.run_id, status="success")()
    assert reader.get(record.run_id).status == "success"
    assert not reader.is_live_here(reader.get(record.run_id))


def _fail(status):
    def boom():
        raise HTTPException(status_code=status, detail="down")
    return boom


def test_a_stop_that_cannot_be_saved_is_reported_not_claimed(setup):
    db, _, record = setup
    other = rr.RunRegistry(db=db)  # another worker: no local record
    db.between.append(_fail(500))
    assert other.request_stop(record.run_id, "u") == "persist_failed"
    assert not db.stored(record.run_id).get("stop_requested")


def test_a_failed_read_is_not_reported_as_not_found(setup, monkeypatch):
    db, _, record = setup
    other = rr.RunRegistry(db=db)
    monkeypatch.setattr(db, "get", lambda *a: _fail(500)())
    assert other.request_stop(record.run_id, "u") == "persist_failed"


def test_a_stop_from_another_worker_is_still_persisted(setup):
    db, _, record = setup
    other = rr.RunRegistry(db=db)
    assert other.request_stop(record.run_id, "u") == "persisted_remote"
    assert db.stored(record.run_id)["stop_requested"] is True


# --- a run too large to store ------------------------------------------------

class SmallDB(RevDB):
    """CouchDB's max_document_size: a bigger doc is refused with 413, the
    way couchdb-python reports it."""

    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def raw_save(self, db, doc_id, doc):
        import json
        import couchdb.http
        if len(json.dumps(doc, default=str)) > self.limit:
            raise couchdb.http.ServerError((413, ("document_too_large", doc_id)))
        return super().raw_save(db, doc_id, doc)


def test_a_finished_run_too_large_to_store_is_cut_to_fit_and_stored_finished(monkeypatch):
    import json
    db = SmallDB(200_000)
    monkeypatch.setattr(rr, "RUN_DOC_FIT_BYTES", 150_000)
    reg = rr.RunRegistry(db=db)
    record = reg.new_record(user_id="u", agent_name="asvs_orchestrate", project="whimsy")
    for i in range(1500):
        record.trace.append({"type": "log", "message": f"section {i} " + "x" * 200})
    result = {"report": "y" * 300_000, "summary": "349 succeeded",
              "touchstone": {"verdict": "ok", "kinds": [], "reasons": []}}
    reg.mark_complete(record, status="success", result=result)

    doc = db.stored(record.run_id)
    assert doc["status"] == "success" and doc["completed_at"]
    assert len(json.dumps(doc, default=str)) <= 200_000
    assert doc["result"]["summary"] == "349 succeeded"
    assert doc["result"]["report"]["omitted"] and doc["result"]["report"]["bytes"] > 300_000
    assert doc["touchstone"]["verdict"] == "ok" and doc["result"]["touchstone"]["verdict"] == "ok"
    events = doc["events"]
    assert events[0]["message"].startswith("section 0 ")
    assert events[-1]["message"].startswith("section 1499 ")
    assert any(e.get("type") == "trace_truncated" and "too large" in e["message"] for e in events)
    assert rr.RunRecord.from_couch_doc(doc).status == "success"


def test_a_result_with_no_small_parts_is_replaced_by_its_size(monkeypatch):
    db = SmallDB(50_000)
    monkeypatch.setattr(rr, "RUN_DOC_FIT_BYTES", 40_000)
    reg = rr.RunRegistry(db=db)
    record = reg.new_record(user_id="u", agent_name="a")
    reg.mark_complete(record, status="success", result=["z" * 100_000])
    doc = db.stored(record.run_id)
    assert doc["status"] == "success" and doc["result"]["omitted"] and doc["result"]["bytes"] > 100_000


def test_a_doc_that_fits_is_stored_whole():
    db = SmallDB(1_000_000)
    reg = rr.RunRegistry(db=db)
    record = reg.new_record(user_id="u", agent_name="a")
    record.trace.append({"type": "log", "message": "one"})
    reg.mark_complete(record, status="success", result={"a": 1})
    doc = db.stored(record.run_id)
    assert doc["result"] == {"a": 1} and "stored_cut" not in doc
    assert [e.get("message") for e in doc["events"]][-1] == "one"
