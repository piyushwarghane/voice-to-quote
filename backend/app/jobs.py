"""Durable job queue on the main database (Postgres in prod, SQLite in dev/tests).

Why not BackgroundTasks: those live in the web process's memory, so a deploy or crash mid-job loses
the contractor's voice note silently. Why not Redis/Celery: one more service to run, and Phase 4 needs
*scheduled* jobs (day-2 / day-5 nudges) anyway; `run_at` gives us that for free.

Semantics:
- At-least-once. A worker that dies mid-job leaves it `running`; after `lease` it's re-queued, so a
  handler may run twice. Handlers must tolerate that (WhatsApp de-dupes nothing for us; worst case
  the contractor sees a repeated "⏳" message).
- Jobs with the same `key` never run concurrently, and are claimed in id order, so one sender's
  messages are processed in the order they arrived.
- A failing job is retried with exponential backoff, then marked `dead` (logged at ERROR, so
  Sentry picks it up).
"""

import asyncio
import logging
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from sqlalchemy import and_, delete, exists, select, text, update
from sqlalchemy.orm import Session, aliased

from app.db import SessionLocal
from app.models import Job

log = logging.getLogger(__name__)

Handler = Callable[[dict], Awaitable[None]]

# Job kinds (handlers live in app.worker)
WA_INBOUND = "wa_inbound"
WA_STATUS = "wa_status"
QUOTE_NUDGE = "quote_nudge"  # payload {quote_id, n}: n-th reminder about an unanswered quote
PAYMENT_REMINDER = "payment_reminder"  # payload {quote_id, n}: n-th reminder about an unpaid invoice
QUOTE_EXPIRE = "quote_expire"  # payload {quote_id}: an unanswered quote reaches its expiry (re-checks expires_at)
RATE_ALIASES = "rate_aliases"  # payload {contractor_id}: LLM aliases for rate-card rows that have none (app/aliases.py)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def enqueue(db: Session, kind: str, payload: dict, *, key: str | None = None, run_at: datetime | None = None,
            max_attempts: int = 5) -> Job:
    """Add a job in the caller's transaction (commit is the caller's job, so it's atomic with their writes)."""
    job = Job(kind=kind, payload=payload, key=key, run_at=run_at or _now(), max_attempts=max_attempts)
    db.add(job)
    return job


def backoff(attempts: int) -> timedelta:
    """5 s, 10 s, 20 s, 40 s ... capped at 10 min."""
    return timedelta(seconds=min(5 * 2 ** max(attempts - 1, 0), 600))


class Worker:
    def __init__(self, handlers: dict[str, Handler], *, session_factory=SessionLocal, concurrency: int = 4,
                 lease: timedelta = timedelta(minutes=10), poll_seconds: float = 1.0) -> None:
        self.handlers = handlers
        self.session_factory = session_factory
        self.concurrency = concurrency
        self.lease = lease
        self.poll_seconds = poll_seconds
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{id(self):x}"[:64]
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()

    def wake(self) -> None:
        """Called by the webhook after enqueueing, so an idle in-process worker doesn't wait a poll."""
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    # ---------- claiming ----------
    def claim(self) -> Job | None:
        with self.session_factory() as db:
            if db.bind.dialect.name == "postgresql":
                # Serialise claims across processes so the "no running job with this key" check is
                # race-free. Claims are a few ms; the handlers themselves run in parallel.
                db.execute(text("SELECT pg_advisory_xact_lock(814201)"))
            now = _now()
            running = aliased(Job)
            key_busy = exists().where(running.key == Job.key, running.status == "running")
            candidates = db.scalars(
                select(Job.id)
                .where(Job.status == "queued", Job.run_at <= now, ~and_(Job.key.is_not(None), key_busy))
                .order_by(Job.id)
                .limit(20)
            ).all()
            for job_id in candidates:
                busy = aliased(Job)
                claimed = db.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.status == "queued",
                           ~exists().where(busy.key == Job.key, busy.status == "running", busy.id != job_id))
                    .values(status="running", locked_by=self.worker_id, locked_at=now, attempts=Job.attempts + 1)
                    .execution_options(synchronize_session=False)
                ).rowcount
                if claimed:
                    db.commit()
                    return db.get(Job, job_id)
            db.commit()
            return None

    def requeue_stale(self) -> int:
        """Jobs stuck in `running` longer than the lease belonged to a worker that died."""
        with self.session_factory() as db:
            n = db.execute(
                update(Job)
                .where(Job.status == "running", Job.locked_at < _now() - self.lease)
                .values(status="queued", locked_by=None, locked_at=None, last_error="lease expired (worker died?)")
            ).rowcount
            db.commit()
        if n:
            log.warning("re-queued %d stale job(s)", n)
        return n

    def purge_done(self, older_than: timedelta = timedelta(days=14)) -> None:
        with self.session_factory() as db:
            db.execute(delete(Job).where(Job.status == "done", Job.updated_at < _now() - older_than))
            db.commit()

    # ---------- running ----------
    async def run_job(self, job: Job) -> None:
        handler = self.handlers.get(job.kind)
        error: str | None = None
        try:
            if handler is None:
                raise LookupError(f"no handler for job kind {job.kind!r}")
            await handler(job.payload)
        except Exception as e:  # noqa: BLE001  (every failure is recorded on the job)
            error = f"{type(e).__name__}: {e}"[:2000]
            dead = job.attempts >= job.max_attempts or handler is None
            if dead:
                log.error("job %s (%s) dead after %d attempt(s): %s", job.id, job.kind, job.attempts, error,
                          exc_info=True)
            else:
                log.warning("job %s (%s) attempt %d failed, retrying: %s", job.id, job.kind, job.attempts, error)
        with self.session_factory() as db:
            values: dict = {"locked_by": None, "locked_at": None}
            if error is None:
                values |= {"status": "done", "last_error": None}
            elif job.attempts >= job.max_attempts or handler is None:
                values |= {"status": "dead", "last_error": error}
            else:
                values |= {"status": "queued", "last_error": error, "run_at": _now() + backoff(job.attempts)}
            db.execute(update(Job).where(Job.id == job.id, Job.locked_by == self.worker_id).values(**values))
            db.commit()

    async def run_once(self) -> bool:
        job = await asyncio.to_thread(self.claim)
        if job is None:
            return False
        await self.run_job(job)
        return True

    async def drain(self) -> int:
        """Run until nothing is due (tests, scripts). Returns jobs run."""
        n = 0
        while await self.run_once():
            n += 1
        return n

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if await self.run_once():
                    continue
            except Exception:
                log.exception("worker loop error")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                pass

    async def _housekeeping(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self.requeue_stale)
                await asyncio.to_thread(self.purge_done)
            except Exception:
                log.exception("job housekeeping failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass

    async def run_forever(self) -> None:
        log.info("job worker %s started (concurrency %d)", self.worker_id, self.concurrency)
        await asyncio.gather(self._housekeeping(), *(self._loop() for _ in range(self.concurrency)))
