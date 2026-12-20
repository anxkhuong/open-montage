"""Reliable media-job core: idempotency, retry/backoff, dead-letter, cancel, per-tenant caps.

Self-contained and storage-agnostic. ``InMemoryJobStore`` is the reference
implementation (tests, single process); a Redis/Postgres store only has to honour
the same ``JobStore`` methods. Wiring into ``job_queue.enqueue`` / ``media_worker``
is listed under "dependencies" in docs/saas/job-reliability.md (shared files, not edited here).

Job states: queued -> running -> succeeded | failed(terminal=dead) | cancelled
A crashed worker simply stops heartbeating; ``reap_expired`` requeues (or dead-letters).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

QUEUED, RUNNING, SUCCEEDED, DEAD, CANCELLED = "queued", "running", "succeeded", "dead", "cancelled"
ACTIVE = frozenset({QUEUED, RUNNING})


class QuotaExceeded(RuntimeError):
    """Per-tenant queued-job cap reached."""

    code = "tenant_queue_full"


class NonRetryable(Exception):
    """Raise from a handler to dead-letter immediately (bad input, auth failure...)."""


@dataclass(frozen=True)
class Policy:
    max_attempts: int = 3
    backoff_base: float = 5.0
    backoff_max: float = 300.0
    lease_sec: float = 120.0
    idempotency_ttl: float = 86400.0
    tenant_max_concurrent: int = 2
    tenant_max_queued: int = 50

    @classmethod
    def from_config(cls) -> "Policy":
        d: dict[str, Any] = {}
        try:
            from platform_config import load_platform_config

            d = ((load_platform_config() or {}).get("defaults") or {}).get("jobReliability") or {}
        except Exception:
            pass
        g = lambda k, dv: type(dv)(d.get(k, dv))  # noqa: E731
        return cls(
            max_attempts=g("maxAttempts", 3),
            backoff_base=g("backoffBaseSec", 5.0),
            backoff_max=g("backoffMaxSec", 300.0),
            lease_sec=g("leaseSec", 120.0),
            idempotency_ttl=g("idempotencyTtlSec", 86400.0),
            tenant_max_concurrent=g("tenantMaxConcurrent", 2),
            tenant_max_queued=g("tenantMaxQueued", 50),
        )

    def backoff(self, attempt: int) -> float:
        return min(self.backoff_max, self.backoff_base * (2 ** max(0, attempt - 1)))


def idempotency_key(tenant: str, kind: str, payload: dict[str, Any]) -> str:
    """Deterministic key: same tenant + kind + payload => same job."""
    blob = json.dumps([tenant, kind, payload], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


@dataclass
class Job:
    id: str
    tenant: str
    kind: str
    payload: dict[str, Any]
    key: str
    state: str = QUEUED
    attempts: int = 0
    not_before: float = 0.0
    lease_until: float = 0.0
    worker: str = ""
    cancel_requested: bool = False
    error: str = ""
    result: Any = None
    created: float = 0.0
    finished: float = 0.0
    history: list[dict[str, Any]] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "tenant": self.tenant, "kind": self.kind, "state": self.state,
            "attempts": self.attempts, "error": self.error, "cancelRequested": self.cancel_requested,
        }


class JobStore:
    """Interface a persistent backend must implement (all methods atomic)."""

    def submit(self, tenant, kind, payload, key, now, policy) -> tuple[Job, bool]: ...
    def claim(self, worker, now, policy) -> Job | None: ...
    def heartbeat(self, job_id, worker, now, policy) -> bool: ...
    def complete(self, job_id, worker, result, now) -> bool: ...
    def fail(self, job_id, worker, error, retryable, now, policy) -> str: ...
    def cancel(self, job_id, tenant, now) -> str: ...
    def reap_expired(self, now, policy) -> int: ...
    def get(self, job_id) -> Job | None: ...
    def list(self, tenant=None, state=None) -> list[Job]: ...
    def requeue_dead(self, job_id, now) -> bool: ...


class InMemoryJobStore(JobStore):
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._keys: dict[tuple[str, str], str] = {}  # (tenant, key) -> job id

    def submit(self, tenant, kind, payload, key, now, policy):
        with self._lock:
            jid = self._keys.get((tenant, key))
            if jid:
                ex = self._jobs[jid]
                live = ex.state in ACTIVE or (
                    ex.state == SUCCEEDED and now - ex.finished < policy.idempotency_ttl
                )
                if live:
                    return ex, False
            queued = sum(1 for j in self._jobs.values() if j.tenant == tenant and j.state == QUEUED)
            if queued >= policy.tenant_max_queued:
                raise QuotaExceeded(f"tenant {tenant} has {queued} queued jobs")
            job = Job(uuid.uuid4().hex[:16], tenant, kind, dict(payload or {}), key, created=now)
            self._jobs[job.id] = job
            self._keys[(tenant, key)] = job.id
            return job, True

    def claim(self, worker, now, policy):
        with self._lock:
            running: dict[str, int] = {}
            for j in self._jobs.values():
                if j.state == RUNNING:
                    running[j.tenant] = running.get(j.tenant, 0) + 1
            ready = [
                j for j in self._jobs.values()
                if j.state == QUEUED and j.not_before <= now
                and running.get(j.tenant, 0) < policy.tenant_max_concurrent
            ]
            if not ready:
                return None
            # Fairness: tenant with fewest running jobs first, then oldest.
            ready.sort(key=lambda j: (running.get(j.tenant, 0), j.created))
            job = ready[0]
            job.state, job.worker, job.attempts = RUNNING, worker, job.attempts + 1
            job.lease_until = now + policy.lease_sec
            return job

    def heartbeat(self, job_id, worker, now, policy):
        with self._lock:
            j = self._jobs.get(job_id)
            if not j or j.state != RUNNING or j.worker != worker:
                return False
            j.lease_until = now + policy.lease_sec
            return True

    def complete(self, job_id, worker, result, now):
        with self._lock:
            j = self._jobs.get(job_id)
            # Stale worker (lease lost, job re-run elsewhere) must not overwrite state.
            if not j or j.state != RUNNING or j.worker != worker:
                return False
            j.state, j.result, j.finished, j.worker = SUCCEEDED, result, now, ""
            return True

    def _retry_or_dead(self, j: Job, error: str, retryable: bool, now: float, policy: Policy) -> str:
        j.history.append({"attempt": j.attempts, "error": error[:300], "at": now})
        j.error, j.worker = error[:300], ""
        if j.cancel_requested:
            j.state, j.finished = CANCELLED, now
        elif retryable and j.attempts < policy.max_attempts:
            j.state, j.not_before = QUEUED, now + policy.backoff(j.attempts)
        else:
            j.state, j.finished = DEAD, now
        return j.state

    def fail(self, job_id, worker, error, retryable, now, policy):
        with self._lock:
            j = self._jobs.get(job_id)
            if not j or j.state != RUNNING or j.worker != worker:
                return ""
            return self._retry_or_dead(j, error, retryable, now, policy)

    def cancel(self, job_id, tenant, now):
        with self._lock:
            j = self._jobs.get(job_id)
            if not j or j.tenant != tenant:
                return "not_found"
            if j.state == QUEUED:
                j.state, j.finished = CANCELLED, now
                return CANCELLED
            if j.state == RUNNING:
                j.cancel_requested = True  # cooperative: handler polls is_cancelled
                return "cancel_requested"
            return j.state  # already terminal

    def reap_expired(self, now, policy):
        n = 0
        with self._lock:
            for j in self._jobs.values():
                if j.state == RUNNING and j.lease_until <= now:
                    self._retry_or_dead(j, "worker lease expired", True, now, policy)
                    n += 1
        return n

    def get(self, job_id):
        with self._lock:
            return self._jobs.get(job_id)

    def list(self, tenant=None, state=None):
        with self._lock:
            return [j for j in self._jobs.values()
                    if (tenant is None or j.tenant == tenant) and (state is None or j.state == state)]

    def requeue_dead(self, job_id, now):
        with self._lock:
            j = self._jobs.get(job_id)
            if not j or j.state != DEAD:
                return False
            j.state, j.attempts, j.not_before, j.error, j.cancel_requested = QUEUED, 0, 0.0, "", False
            return True


class JobManager:
    """Facade used by API routes and workers."""

    def __init__(self, store: JobStore | None = None, policy: Policy | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.store = store or InMemoryJobStore()
        self.policy = policy or Policy.from_config()
        self.clock = clock

    def submit(self, tenant: str, kind: str, payload: dict[str, Any],
               idempotency_key_: str | None = None) -> dict[str, Any]:
        key = idempotency_key_ or idempotency_key(tenant, kind, payload)
        job, created = self.store.submit(tenant, kind, payload, key, self.clock(), self.policy)
        return {**job.public(), "created": created, "deduplicated": not created}

    def claim(self, worker: str) -> Job | None:
        return self.store.claim(worker, self.clock(), self.policy)

    def heartbeat(self, job: Job, worker: str) -> bool:
        return self.store.heartbeat(job.id, worker, self.clock(), self.policy)

    def is_cancelled(self, job_id: str) -> bool:
        j = self.store.get(job_id)
        return bool(j and (j.cancel_requested or j.state == CANCELLED))

    def cancel(self, tenant: str, job_id: str) -> str:
        return self.store.cancel(job_id, tenant, self.clock())

    def reap(self) -> int:
        return self.store.reap_expired(self.clock(), self.policy)

    def dead_letters(self, tenant: str | None = None) -> list[dict[str, Any]]:
        return [j.public() | {"history": j.history} for j in self.store.list(tenant, DEAD)]

    def requeue_dead(self, job_id: str) -> bool:
        return self.store.requeue_dead(job_id, self.clock())

    def run_one(self, worker: str, handlers: dict[str, Callable[[dict[str, Any], Callable[[], bool]], Any]]) -> str | None:
        """Claim and execute one job; returns resulting state (None if idle)."""
        job = self.claim(worker)
        if job is None:
            return None
        now = self.clock
        try:
            fn = handlers.get(job.kind)
            if fn is None:
                raise NonRetryable(f"unknown job kind: {job.kind}")
            result = fn(job.payload, lambda: self.is_cancelled(job.id))
        except NonRetryable as exc:
            return self.store.fail(job.id, worker, str(exc), False, now(), self.policy)
        except Exception as exc:  # noqa: BLE001
            return self.store.fail(job.id, worker, f"{type(exc).__name__}: {exc}", True, now(), self.policy)
        if self.is_cancelled(job.id):
            self.store.fail(job.id, worker, "cancelled", False, now(), self.policy)
            return CANCELLED
        return SUCCEEDED if self.store.complete(job.id, worker, result, now()) else "lost"
