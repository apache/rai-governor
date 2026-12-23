"""Ids from requests reach CouchDB only as document ids.

GET /runs/_all_docs, a memory entry called _changes, or an empty id in a
batch asked CouchDB for something that is not a document: the list of
every id in the database, its change feed, the database itself.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from services.database_service.couchdb import CouchDBService

pytestmark = pytest.mark.unit

RESERVED = ["_all_docs", "_changes", "_security", "_index", "_design/x", "_local/x", "_find", "_", ""]


class _Db:
    """What python-couchdb would answer: anything asked for exists."""

    def __init__(self):
        self.asked = []

    def get(self, doc_id):
        self.asked.append(("get", doc_id))
        return {"total_rows": 3, "rows": [{"id": "someone-elses"}]} if doc_id.startswith("_") or not doc_id \
            else {"_id": doc_id, "v": 1}

    def save(self, doc):
        self.asked.append(("save", doc["_id"]))
        return doc["_id"], "1-x"

    def __contains__(self, doc_id):
        self.asked.append(("head", doc_id))
        return True

    def __getitem__(self, doc_id):
        return {"_id": doc_id}

    def delete(self, doc):
        self.asked.append(("delete", doc["_id"]))


@pytest.fixture
def svc():
    s = CouchDBService.__new__(CouchDBService)
    s._db = _Db()
    s._get_or_create_db = lambda name: s._db
    return s


@pytest.mark.parametrize("doc_id", RESERVED)
def test_reserved_and_empty_ids_never_reach_couchdb(svc, doc_id):
    for call, code in ((lambda: svc.get("runs", doc_id), 404),
                       (lambda: svc.save("runs", doc_id, {"v": 1}), 400),
                       (lambda: svc.delete("runs", doc_id), 404)):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == code
    assert svc._db.asked == []


def test_ordinary_ids_still_do(svc):
    for doc_id in ("r-1", "asf:alice:ns:a2V5", "whimsy:asvs-audit", "mem-whimsy-ab12cd34", "a_b", "x/_all_docs"):
        assert svc.get("runs", doc_id)["_id"] == doc_id
        assert svc.save("runs", doc_id, {"v": 1})["id"] == doc_id
        svc.delete("runs", doc_id)
