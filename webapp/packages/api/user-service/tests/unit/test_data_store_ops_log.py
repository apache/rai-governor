"""A run's data-store ops log keeps its start and its end, like its trace,
so a long pipeline's log doesn't outgrow the run document."""

from services.data_store_service import AgentDataStoreProxy
from services.database_service.memory import MemoryDBService
from services.data_store_service import get_data_store_service


def test_the_ops_log_keeps_its_start_and_end_and_counts_the_rest(monkeypatch):
    monkeypatch.setattr(AgentDataStoreProxy, "OPS_KEPT", 50)
    monkeypatch.setattr(AgentDataStoreProxy, "OPS_HEAD_KEPT", 10)
    log = []
    store = AgentDataStoreProxy(get_data_store_service(MemoryDBService()), "asf:akm", "asvs", ops_log=log)
    files = store.use_namespace("files:apache/steve")
    for i in range(200):
        (files if i % 2 else store).set(f"k{i}", i)
    assert len(log) == 51
    assert [e["key"] for e in log[:10]] == [f"k{i}" for i in range(10)]
    marker = log[10]
    assert marker["op"] == "truncated" and marker["dropped"] == 150
    assert "150 operations not kept here" in marker["message"]
    assert [e["key"] for e in log[11:]] == [f"k{i}" for i in range(160, 200)]
    # Every write still reached the store.
    assert files.get("k199") == 199 and store.get("k0") == 0


def test_a_short_log_is_kept_whole():
    log = []
    store = AgentDataStoreProxy(get_data_store_service(MemoryDBService()), "u", "a", ops_log=log)
    for i in range(5):
        store.set(f"k{i}", i)
    assert [e["key"] for e in log] == [f"k{i}" for i in range(5)]
