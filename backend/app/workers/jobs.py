"""Database-backed job queue (spec section 10).

Workers claim jobs with ``FOR UPDATE SKIP LOCKED``, keep a heartbeat while they run, retry
retryable failures with exponential backoff up to ``max_attempts``, and honor cancellation at
stage boundaries. A job whose worker stops heart-beating is put back in the queue (or failed
once it has used all attempts). No request ever waits for a job to finish.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.models import PlanJob

log = logging.getLogger("app.jobs")

HEARTBEAT_S = 5.0
STALE_AFTER_S = 60.0
POLL_S = 0.5
BACKOFF_BASE_S = 2.0
BACKOFF_MAX_S = 300.0
TERMINAL = frozenset({"succeeded", "infeasible", "failed", "timed_out", "cancelled"})


class JobCancelledError(Exception):
    """Raised at a stage boundary when someone asked to cancel the job."""


class JobFailedError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class Outcome:
    status: str  # succeeded | infeasible | timed_out
    result: dict[str, Any] = field(default_factory=dict)


@dataclass
class JobContext:
    job_id: uuid.UUID
    worker_id: str
    payload: dict[str, Any]
    user_id: uuid.UUID | None

    def stage(self, name: str, progress: int) -> None:
        """Record progress in its own transaction; stop here if cancellation was requested."""
        with get_sessionmaker()() as db:
            job = db.get(PlanJob, self.job_id)
            if job is None:
                raise JobCancelledError()
            if job.cancel_requested:
                raise JobCancelledError()
            job.stage = name
            job.progress = max(0, min(100, progress))
            db.commit()


Handler = Callable[[Session, JobContext], Outcome]
FailureHook = Callable[[Session, PlanJob, str], None]

HANDLERS: dict[str, Handler] = {}
ON_FINAL_FAILURE: dict[str, FailureHook] = {}


def register(
    kind: str, *, on_final_failure: FailureHook | None = None
) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        if on_final_failure is not None:
            ON_FINAL_FAILURE[kind] = on_final_failure
        return fn

    return deco


def worker_name() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}"


def _now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------ enqueue / cancel


def enqueue(
    db: Session,
    *,
    kind: str,
    user_id: uuid.UUID | None,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    profile_version: int | None = None,
    max_attempts: int = 3,
) -> tuple[PlanJob, bool]:
    """Add a job in the caller's transaction. Returns (job, created).

    The same user and idempotency key return the existing job instead of a second one.
    """
    if idempotency_key is not None and user_id is not None:
        existing = db.scalar(
            select(PlanJob).where(
                PlanJob.user_id == user_id, PlanJob.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            return existing, False
    if kind not in HANDLERS:
        raise ValueError(f"unknown job kind {kind}")
    job = PlanJob(
        kind=kind,
        user_id=user_id,
        payload=payload,
        idempotency_key=idempotency_key,
        profile_version=profile_version,
        max_attempts=max_attempts,
        status="queued",
        run_after=_now(),
    )
    db.add(job)
    try:
        db.flush()
    except IntegrityError:  # a concurrent request with the same key won the race
        db.rollback()
        existing = db.scalar(
            select(PlanJob).where(
                PlanJob.user_id == user_id, PlanJob.idempotency_key == idempotency_key
            )
        )
        assert existing is not None
        return existing, False
    wake()
    return job, True


def request_cancel(db: Session, job: PlanJob) -> None:
    if job.status in TERMINAL:
        return
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = _now()
        job.stage = "Cancelled"
        hook = ON_FINAL_FAILURE.get(job.kind)
        if hook:
            hook(db, job, "cancelled")
    else:
        job.cancel_requested = True


# ------------------------------------------------------------------ claim and run

_CLAIM_SQL = text(
    """
    UPDATE plan_jobs SET
        status = 'running', locked_by = :worker, heartbeat_at = now(),
        started_at = COALESCE(started_at, now()), attempts = attempts + 1,
        stage = COALESCE(stage, 'Starting'), updated_at = now()
    WHERE id = (
        SELECT id FROM plan_jobs
        WHERE status = 'queued' AND run_after <= now()
        ORDER BY run_after, created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING id
    """
)


def claim(db: Session, worker_id: str) -> uuid.UUID | None:
    row = db.execute(_CLAIM_SQL, {"worker": worker_id}).first()
    db.commit()
    return None if row is None else row[0]


def reap_stale(db: Session, *, stale_after_s: float = STALE_AFTER_S) -> int:
    """Requeue (or fail) running jobs whose worker stopped heart-beating."""
    cutoff = _now() - timedelta(seconds=stale_after_s)
    stale = db.scalars(
        select(PlanJob)
        .where(PlanJob.status == "running", PlanJob.heartbeat_at < cutoff)
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        log.warning("job worker lost", extra={"job_id": str(job.id), "kind": job.kind})
        if job.cancel_requested:
            _finish(db, job, "cancelled", stage="Cancelled")
        elif job.attempts < job.max_attempts:
            job.status = "queued"
            job.locked_by = None
            job.run_after = _now() + timedelta(seconds=_backoff(job.attempts))
            job.stage = "Waiting to retry"
        else:
            _finish(
                db, job, "failed", code="worker_lost", message="The planner stopped unexpectedly."
            )
    db.commit()
    return len(stale)


def _backoff(attempts: int) -> float:
    return min(BACKOFF_MAX_S, BACKOFF_BASE_S ** max(1, attempts))


def _finish(
    db: Session,
    job: PlanJob,
    status: str,
    *,
    result: dict[str, Any] | None = None,
    code: str | None = None,
    message: str | None = None,
    stage: str | None = None,
) -> None:
    job.status = status
    job.finished_at = _now()
    job.locked_by = None
    job.progress = 100 if status == "succeeded" else job.progress
    job.stage = (
        stage
        or {
            "succeeded": "Done",
            "infeasible": "Done",
            "timed_out": "Timed out",
            "failed": "Failed",
            "cancelled": "Cancelled",
        }[status]
    )
    if result is not None:
        job.result = result
    job.error_code = code
    job.error_message = message
    if status in ("failed", "cancelled"):
        hook = ON_FINAL_FAILURE.get(job.kind)
        if hook:
            hook(db, job, status)


class _Heartbeat(threading.Thread):
    def __init__(self, job_id: uuid.UUID, worker_id: str) -> None:
        super().__init__(daemon=True, name=f"heartbeat-{job_id}")
        self.job_id = job_id
        self.worker_id = worker_id
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.wait(HEARTBEAT_S):
            try:
                with get_sessionmaker()() as db:
                    db.execute(
                        update(PlanJob)
                        .where(PlanJob.id == self.job_id, PlanJob.locked_by == self.worker_id)
                        .values(heartbeat_at=_now())
                    )
                    db.commit()
            except OperationalError:
                log.warning("heartbeat failed", extra={"job_id": str(self.job_id)})


def run_job(job_id: uuid.UUID, worker_id: str) -> str:
    """Run one claimed job to a final (or retry) state. Returns the job's new status."""
    sm = get_sessionmaker()
    with sm() as db:
        job = db.get(PlanJob, job_id)
        if job is None:
            return "missing"
        handler = HANDLERS.get(job.kind)
        ctx = JobContext(job.id, worker_id, dict(job.payload), job.user_id)
        if handler is None:
            _finish(db, job, "failed", code="unknown_kind", message="Unknown job type.")
            db.commit()
            return "failed"
    beat = _Heartbeat(job_id, worker_id)
    beat.start()
    started = time.monotonic()
    outcome: Outcome | None = None
    error: BaseException | None = None
    try:
        with sm() as work:
            outcome = handler(work, ctx)
            work.commit()
    except BaseException as exc:  # noqa: BLE001 - every failure must end in a recorded state
        error = exc
    finally:
        beat.stop_event.set()
    ms = int((time.monotonic() - started) * 1000)

    with sm() as db:
        job = db.get(PlanJob, job_id)
        assert job is not None
        if job.locked_by != worker_id:
            # Another worker reclaimed it after our heartbeat lapsed; its result wins.
            return job.status
        if outcome is not None:
            _finish(db, job, outcome.status, result=outcome.result)
        elif isinstance(error, JobCancelledError):
            _finish(db, job, "cancelled")
        elif isinstance(error, JobFailedError | OperationalError):
            retryable = isinstance(error, OperationalError) or (
                isinstance(error, JobFailedError) and error.retryable
            )
            code = error.code if isinstance(error, JobFailedError) else "database_unavailable"
            message = (
                error.message
                if isinstance(error, JobFailedError)
                else "The database was briefly unavailable."
            )
            if retryable and job.attempts < job.max_attempts:
                job.status = "queued"
                job.locked_by = None
                job.stage = "Waiting to retry"
                job.error_code = code
                job.run_after = _now() + timedelta(seconds=_backoff(job.attempts))
            else:
                _finish(db, job, "failed", code=code, message=message)
        else:
            log.error(
                "job crashed",
                exc_info=error,
                extra={"job_id": str(job_id), "kind": job.kind},
            )
            _finish(db, job, "failed", code="internal_error", message="Something went wrong.")
        db.commit()
        log.info(
            "job finished",
            extra={"job_id": str(job_id), "kind": job.kind, "status": job.status, "ms": ms},
        )
        if isinstance(error, KeyboardInterrupt | SystemExit):
            raise error
        return job.status


def run_once(worker_id: str | None = None) -> str | None:
    """Claim and run the next ready job. Returns its status, or None if the queue is empty."""
    wid = worker_id or worker_name()
    with get_sessionmaker()() as db:
        reap_stale(db)
        job_id = claim(db, wid)
    if job_id is None:
        return None
    return run_job(job_id, wid)


def drain(max_jobs: int = 100) -> int:
    """Run ready jobs until the queue is empty (tests and the CLI)."""
    n = 0
    while n < max_jobs and run_once() is not None:
        n += 1
    return n


# ------------------------------------------------------------------ worker loops

_wake = threading.Event()


def wake() -> None:
    """Nudge an in-process worker so a new job starts without waiting for the next poll."""
    _wake.set()


def run_forever(stop: threading.Event, *, poll_s: float = POLL_S) -> None:
    wid = worker_name()
    log.info("worker started", extra={"worker": wid})
    while not stop.is_set():
        try:
            status = run_once(wid)
        except OperationalError:
            log.warning("worker could not reach the database; retrying")
            status = None
            stop.wait(5)
        if status is None:
            _wake.wait(poll_s)
            _wake.clear()


_embedded: threading.Thread | None = None
_embedded_stop = threading.Event()


def start_embedded_worker() -> None:
    """Run a worker thread inside the API process (local development and demo only)."""
    global _embedded
    if _embedded is not None and _embedded.is_alive():
        return
    _embedded_stop.clear()
    _embedded = threading.Thread(
        target=run_forever, args=(_embedded_stop,), daemon=True, name="embedded-worker"
    )
    _embedded.start()


def stop_embedded_worker() -> None:
    _embedded_stop.set()
    wake()
