"""Persistent background jobs with step tracking and an event log (the engine "replay" in the UI is built from it).

Handlers must be idempotent per step so a failed or interrupted job can simply be run again (resume).
ponytail: one in-process worker thread (one local GPU). Swap for a queue + workers when running several instances.
"""
import json
import logging
import queue
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from .db import connect

log = logging.getLogger("grids.jobs")


class JobFailed(Exception):
    """Raise from a handler to fail the job with a user-safe message."""


class JobContext:
    def __init__(self, runner: "JobRunner", job: dict):
        self.runner, self.job = runner, job
        self.id, self.tenant_id, self.document_id = job["id"], job["tenant_id"], job["document_id"]
        self.step_name: str | None = None

    def conn(self):
        return connect(self.runner.db_path)

    def emit(self, kind: str, data: dict | None = None, step: str | None = None) -> None:
        conn = self.conn()
        with conn:
            conn.execute(
                "INSERT INTO job_events (job_id, tenant_id, ts, step, kind, data) VALUES (?, ?, ?, ?, ?, ?)",
                (self.id, self.tenant_id, time.time(), step or self.step_name, kind, json.dumps(data or {}, ensure_ascii=False)),
            )
        conn.close()

    @contextmanager
    def step(self, name: str):
        self.step_name = name
        conn = self.conn()
        with conn:
            conn.execute("UPDATE jobs SET step = ? WHERE id = ?", (name, self.id))
        conn.close()
        started = time.time()
        self.emit("step_started")
        yield
        self.emit("step_finished", {"duration_ms": int((time.time() - started) * 1000)})


class JobRunner:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.handlers: dict[str, Callable[[JobContext], None]] = {}
        self._queue: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.listeners: list[Callable[[dict, str, str | None], object]] = []  # called when a job ends (webhooks)

    def register(self, kind: str, handler: Callable[[JobContext], None]) -> None:
        self.handlers[kind] = handler

    def start(self) -> None:
        if self._thread:
            return
        conn = connect(self.db_path)  # resume work interrupted by a restart
        pending = [r[0] for r in conn.execute("SELECT id FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_at")]
        conn.close()
        for job_id in pending:
            self._queue.put(job_id)
        self._thread = threading.Thread(target=self._loop, name="grids-jobs", daemon=True)
        self._thread.start()

    def create(self, conn, tenant_id: str, kind: str, document_id: str | None = None) -> str:
        job_id = str(uuid.uuid4())
        with conn:
            conn.execute("INSERT INTO jobs (id, tenant_id, document_id, kind, created_at) VALUES (?, ?, ?, ?, ?)", (job_id, tenant_id, document_id, kind, time.time()))
        return job_id

    def submit(self, job_id: str) -> None:
        self._queue.put(job_id)

    def retry(self, conn, job_id: str) -> None:
        with conn:
            conn.execute("UPDATE jobs SET status = 'queued', error = NULL, finished_at = NULL WHERE id = ?", (job_id,))
        self.submit(job_id)

    def drain(self, timeout: float = 30) -> None:
        """Block until every submitted job has finished (tests and scripts)."""
        deadline = time.time() + timeout
        while self._queue.unfinished_tasks and time.time() < deadline:
            time.sleep(0.02)
        if self._queue.unfinished_tasks:
            raise TimeoutError("jobs still running")

    def _loop(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self.run(job_id)
            except Exception:  # the loop must survive anything a handler does
                log.exception("job loop error for %s", job_id)
            finally:
                self._queue.task_done()

    def run(self, job_id: str) -> None:
        conn = connect(self.db_path)
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["status"] in ("succeeded",):
            conn.close()
            return
        job = dict(row)
        with conn:
            conn.execute("UPDATE jobs SET status = 'running', started_at = COALESCE(started_at, ?), attempts = attempts + 1 WHERE id = ?", (time.time(), job_id))
        conn.close()
        ctx = JobContext(self, job)
        ctx.emit("job_started", {"attempt": job["attempts"] + 1}, step=None)
        status, error = "succeeded", None
        try:
            self.handlers[job["kind"]](ctx)
        except JobFailed as e:
            status, error = "failed", str(e)
        except Exception as e:
            status, error = "failed", f"Internal error ({type(e).__name__})"
            log.error("job %s failed: %s", job_id, traceback.format_exc())
        ctx.emit("job_finished" if status == "succeeded" else "job_failed", {"error": error} if error else {}, step=ctx.step_name)
        conn = connect(self.db_path)
        with conn:
            conn.execute("UPDATE jobs SET status = ?, error = ?, finished_at = ? WHERE id = ?", (status, error, time.time(), job_id))
        conn.close()
        for listener in self.listeners:
            try:
                listener(job, status, error)
            except Exception:  # a notification problem never changes the job's outcome
                log.exception("job listener failed for %s", job_id)


def job_view(conn, job_id: str, tenant_id: str, steps: list[str]) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ? AND tenant_id = ?", (job_id, tenant_id)).fetchone()
    if row is None:
        return None
    done = {r[0]: json.loads(r[1]).get("duration_ms") for r in conn.execute("SELECT step, data FROM job_events WHERE job_id = ? AND kind = 'step_finished'", (job_id,))}
    def state(s: str) -> str:
        if s in done:
            return "done"
        if row["step"] == s:
            return "running" if row["status"] == "running" else "failed" if row["status"] == "failed" else "pending"
        return "pending"
    end = row["finished_at"] or (time.time() if row["status"] == "running" else None)
    return {
        "id": row["id"], "kind": row["kind"], "document_id": row["document_id"], "status": row["status"], "step": row["step"],
        "error": row["error"], "attempts": row["attempts"],
        "steps": [{"key": s, "status": state(s), "duration_ms": done.get(s)} for s in steps],
        "duration_ms": int((end - row["started_at"]) * 1000) if end and row["started_at"] else None,
    }
