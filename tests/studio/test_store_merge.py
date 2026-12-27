"""A slow worker saving a stale copy must not wipe what the customer saved meanwhile."""
from __future__ import annotations

import pytest

from store import ProjectStore, merge3


@pytest.fixture()
def store(tmp_path):
    return ProjectStore(tmp_path)


def _project(store):
    st = store.create_project(title="t", brief="b", genre="g", visual_style="s", ratio="9:16")
    pid = st["project"]["id"]
    with store.transaction(pid) as s:
        s["shots"] = [{"id": "s1", "shotOrder": 1, "dialogue": "old", "status": "pending"}, {"id": "s2", "shotOrder": 2, "status": "pending"}]
        s["entities"] = [{"id": "e1", "name": "Lan", "kind": "character", "description": "d"}]
    return pid


def test_worker_save_keeps_customer_edit_and_new_entity(store):
    pid = _project(store)
    worker = store.load(pid)  # slow job starts here
    customer = store.load(pid)
    customer["shots"][0]["dialogue"] = "new line"
    customer["entities"].append({"id": "e2", "name": "Minh", "kind": "character", "description": "d"})
    store.save(customer)
    worker["shots"][1]["status"] = "success"  # job finishes minutes later
    worker["shots"][1]["videoPath"] = "media/videos/a.mp4"
    store.save(worker)
    final = store.load(pid)
    assert final["shots"][0]["dialogue"] == "new line"
    assert {e["id"] for e in final["entities"]} == {"e1", "e2"}
    assert final["shots"][1]["status"] == "success" and final["shots"][1]["videoPath"]


def test_three_workers_finishing_together_all_keep_their_clip(store):
    pid = _project(store)
    a, b = store.load(pid), store.load(pid)
    a["shots"][0]["status"] = "success"
    b["shots"][1]["status"] = "success"
    store.save(a)
    store.save(b)
    final = store.load(pid)
    assert [s["status"] for s in final["shots"]] == ["success", "success"]


def test_second_save_by_same_writer_still_merges(store):
    pid = _project(store)
    worker = store.load(pid)
    worker["shots"][0]["status"] = "generating"
    store.save(worker)
    other = store.load(pid)
    other["shots"][1]["status"] = "failed"
    store.save(other)
    worker["shots"][0]["status"] = "success"
    store.save(worker)
    final = store.load(pid)
    assert [s["status"] for s in final["shots"]] == ["success", "failed"]


def test_deletes_and_plain_dicts():
    base = {"shots": [{"id": "a"}, {"id": "b"}]}
    mine = {"shots": [{"id": "a"}]}  # I deleted b
    cur = {"shots": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}  # someone added c
    assert merge3(base, mine, cur) == {"shots": [{"id": "a"}, {"id": "c"}]}


def test_postgres_failure_is_not_reported_as_saved(store, monkeypatch):
    pid = _project(store)
    store._pg = True
    import pg_backend

    def boom(_):
        raise RuntimeError("db down")

    monkeypatch.setattr(pg_backend, "upsert_project", boom)
    with pytest.raises(RuntimeError):
        store.save(store.load(pid))
