"""Worker-fault tolerance + no-duplicate-job tests (mock handlers, no paid APIs)."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio" / "server"))

import job_reliability as jr  # noqa: E402


class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def mk(**kw):
    clock = Clock()
    pol = jr.Policy(**{"max_attempts": 3, "backoff_base": 10, "lease_sec": 60, **kw})
    return jr.JobManager(jr.InMemoryJobStore(), pol, clock), clock


def test_idempotent_submit_no_duplicates():
    m, _ = mk()
    a = m.submit("t1", "shot_video", {"shot": 1, "p": "x"})
    b = m.submit("t1", "shot_video", {"p": "x", "shot": 1})  # key order irrelevant
    assert a["id"] == b["id"] and b["deduplicated"] and not a["deduplicated"]
    assert len(m.store.list()) == 1
    # other tenant is independent
    assert m.submit("t2", "shot_video", {"shot": 1, "p": "x"})["id"] != a["id"]


def test_concurrent_submits_create_one_job():
    m, _ = mk()
    ids = []
    ts = [threading.Thread(target=lambda: ids.append(m.submit("t", "k", {"a": 1})["id"])) for _ in range(20)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(set(ids)) == 1 and len(m.store.list()) == 1


def test_explicit_idempotency_key_and_resubmit_after_dead():
    m, _ = mk(max_attempts=1)
    a = m.submit("t", "k", {"n": 1}, "client-key")
    m.run_one("w", {"k": lambda p, c: 1 / 0})
    assert m.store.get(a["id"]).state == jr.DEAD
    b = m.submit("t", "k", {"n": 2}, "client-key")  # dead jobs don't block a fresh attempt
    assert b["created"] and b["id"] != a["id"]


def test_retry_with_backoff_then_success():
    m, clock = mk()
    j = m.submit("t", "k", {})
    calls = []
    def flaky(p, c):
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("boom")
        return "ok"
    assert m.run_one("w", {"k": flaky}) == jr.QUEUED
    assert m.run_one("w", {"k": flaky}) is None  # backoff not elapsed
    clock.t += 10
    assert m.run_one("w", {"k": flaky}) == jr.QUEUED
    clock.t += 20  # exponential: 10 then 20
    assert m.run_one("w", {"k": flaky}) == jr.SUCCEEDED
    assert m.store.get(j["id"]).attempts == 3


def test_dead_letter_after_max_attempts_and_requeue():
    m, clock = mk(max_attempts=2)
    j = m.submit("t", "k", {})
    def bad(p, c): raise RuntimeError("nope")
    m.run_one("w", {"k": bad}); clock.t += 100
    assert m.run_one("w", {"k": bad}) == jr.DEAD
    dl = m.dead_letters("t")
    assert len(dl) == 1 and len(dl[0]["history"]) == 2
    assert m.requeue_dead(j["id"]) and m.store.get(j["id"]).state == jr.QUEUED


def test_non_retryable_goes_straight_to_dead():
    m, _ = mk()
    m.submit("t", "k", {})
    def bad(p, c): raise jr.NonRetryable("bad prompt")
    assert m.run_one("w", {"k": bad}) == jr.DEAD
    assert m.run_one("w", {}) is None


def test_worker_crash_lease_expiry_requeues_and_stale_worker_ignored():
    m, clock = mk()
    j = m.submit("t", "k", {})
    job = m.claim("w1")           # w1 "crashes": never completes/heartbeats
    assert m.claim("w2") is None
    clock.t += 61
    assert m.reap() == 1
    clock.t += 10                 # past backoff
    job2 = m.claim("w2")
    assert job2.id == job.id and job2.attempts == 2
    # zombie w1 wakes up and tries to finish: must be rejected
    assert not m.store.complete(job.id, "w1", "late", clock())
    assert m.store.fail(job.id, "w1", "late", True, clock(), m.policy) == ""
    assert m.store.complete(job.id, "w2", "ok", clock())
    assert m.store.get(j["id"]).result == "ok"


def test_heartbeat_extends_lease():
    m, clock = mk()
    m.submit("t", "k", {})
    job = m.claim("w")
    clock.t += 50
    assert m.heartbeat(job, "w")
    clock.t += 50
    assert m.reap() == 0


def test_crash_on_last_attempt_dead_letters():
    m, clock = mk(max_attempts=1)
    j = m.submit("t", "k", {})
    m.claim("w"); clock.t += 61
    m.reap()
    assert m.store.get(j["id"]).state == jr.DEAD


def test_cancel_queued_and_running_and_tenant_scoped():
    m, _ = mk()
    a = m.submit("t", "k", {"i": 1})
    assert m.cancel("other", a["id"]) == "not_found"
    assert m.cancel("t", a["id"]) == jr.CANCELLED
    assert m.claim("w") is None
    b = m.submit("t", "k", {"i": 2})
    seen = {}
    def handler(p, is_cancelled):
        m.cancel("t", b["id"])
        seen["c"] = is_cancelled()
        return "partial"
    assert m.run_one("w", {"k": handler}) == jr.CANCELLED
    assert seen["c"] and m.store.get(b["id"]).state == jr.CANCELLED


def test_tenant_concurrency_cap_and_fairness():
    m, _ = mk(tenant_max_concurrent=1)
    for i in range(3):
        m.submit("A", "k", {"i": i})
    m.submit("B", "k", {"i": 0})
    j1 = m.claim("w1"); j2 = m.claim("w2")
    assert {j1.tenant, j2.tenant} == {"A", "B"}
    assert m.claim("w3") is None  # A capped at 1, B has nothing else


def test_tenant_queue_cap():
    m, _ = mk(tenant_max_queued=2)
    m.submit("t", "k", {"i": 1}); m.submit("t", "k", {"i": 2})
    with pytest.raises(jr.QuotaExceeded):
        m.submit("t", "k", {"i": 3})
    m.submit("u", "k", {"i": 3})


def test_locale_parity():
    d = ROOT / "studio" / "config" / "locales"
    keys = [set(json.loads((d / f"job_reliability.{l}.json").read_text("utf-8"))) for l in ("zh", "en", "vi")]
    assert keys[0] == keys[1] == keys[2]
