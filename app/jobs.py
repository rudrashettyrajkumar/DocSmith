"""In-memory job store + background execution.

Agent runs take 15-90s, so POST /agent returns a job id immediately and the
client polls GET /api/jobs/{id}. The job carries the live token stream
(`stream_text`) so the UI can show the document being written in real time,
and on failure an `error_type` plus — when anything was salvaged — a partial
result with a download URL. API keys are used to build the chat model and are
never stored on the job or written to logs.

Job ids and file ids are random and unguessable: knowing a job id is what
gives access to that job's text and document. Everything is deleted
JOB_TTL_SECONDS after the run ends.
"""

import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from app import config, docgen
from app.agent import AgentInterrupted, run_agent_job
from app.providers import build_chat_model, unavailable_model_message

logger = logging.getLogger("agent.jobs")

MAX_STREAM_CHARS = 200_000  # safety cap; a full document is ~10-30k chars
_JOB_FILE = re.compile(r"[0-9a-f]{32}\.docx")

_RATE_LIMIT_MARKERS = ("429", "rate limit", "rate_limit", "ratelimit", "tokens per minute", "quota")
_AUTH_MARKERS = ("401", "invalid api key", "invalid_api_key", "authentication", "unauthorized", "incorrect api key")
_MODEL_MARKERS = (
    "model_not_found", "model_decommissioned", "decommissioned", "no endpoints found",
    "not a valid model", "notfounderror", "model does not exist",
)


class ServerBusy(Exception):
    """No room for another run right now."""


def classify_error(exc: Exception) -> str:
    """Map provider exceptions to a coarse type the UI can act on."""
    text = f"{type(exc).__name__} {exc}".lower()
    if any(marker in text for marker in _MODEL_MARKERS):
        return "model_unavailable"
    if any(marker in text for marker in _RATE_LIMIT_MARKERS):
        return "rate_limit"
    if any(marker in text for marker in _AUTH_MARKERS):
        return "auth"
    return "unknown"


@dataclass
class Job:
    id: str
    request: str
    provider: str
    model: str
    client_ip: str
    file_id: str = field(default_factory=lambda: secrets.token_hex(16))
    status: str = "queued"  # queued | running | completed | failed
    todos: list = field(default_factory=list)
    events: list = field(default_factory=list)
    stream_text: str = ""
    result: dict | None = None
    error: str | None = None
    error_type: str | None = None  # rate_limit | auth | model_unavailable | unknown
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    @property
    def path(self) -> Path:
        return docgen.OUTPUT_DIR / f"{self.file_id}.docx"

    def to_dict(self) -> dict:
        elapsed = (self.finished_at or time.time()) - self.created_at
        return {
            "id": self.id, "request": self.request, "provider": self.provider,
            "model": self.model, "status": self.status, "todos": self.todos,
            "events": self.events, "stream_text": self.stream_text,
            "result": self.result, "error": self.error, "error_type": self.error_type,
            "elapsed_seconds": round(elapsed, 1),
        }


_jobs: dict[str, Job] = {}
_lock = threading.Lock()
_slots = threading.BoundedSemaphore(config.MAX_CONCURRENT_JOBS)


def _expired(job: Job) -> bool:
    return job.finished_at is not None and time.time() - job.finished_at >= config.JOB_TTL_SECONDS


def cleanup() -> None:
    """Delete expired jobs with their documents, and files orphaned by a restart."""
    with _lock:
        expired = [job for job in _jobs.values() if _expired(job)]
        for job in expired:
            del _jobs[job.id]
        kept = {job.path.name for job in _jobs.values()}
    for job in expired:
        job.path.unlink(missing_ok=True)
    if docgen.OUTPUT_DIR.is_dir():
        for path in docgen.OUTPUT_DIR.iterdir():
            if (
                _JOB_FILE.fullmatch(path.name)
                and path.name not in kept
                and time.time() - path.stat().st_mtime >= config.JOB_TTL_SECONDS
            ):
                path.unlink(missing_ok=True)


def get_job(job_id: str) -> Job | None:
    with _lock:
        job = _jobs.get(job_id)
    return None if job is None or _expired(job) else job


def _run(job: Job, api_key: str) -> None:
    def on_event(kind: str, payload) -> None:
        with _lock:
            if kind == "todos":
                job.todos = payload
            elif kind == "stream":
                if len(job.stream_text) < MAX_STREAM_CHARS:
                    job.stream_text += str(payload)
            else:
                job.events.append({"at": round(time.time() - job.created_at, 1), "text": str(payload)})

    def with_download(result: dict) -> dict:
        return {
            **result,
            "download_url": f"/api/jobs/{job.id}/files/{job.file_id}",
            "expires_in_minutes": config.JOB_TTL_SECONDS // 60,
        }

    def describe(exc: Exception) -> tuple[str, str]:
        """(error, error_type) for the UI; providers sometimes echo the key back."""
        error_type = classify_error(exc)
        if error_type == "model_unavailable":
            return unavailable_model_message(job.provider, job.model), error_type
        return f"{type(exc).__name__}: {exc}".replace(api_key, "[api key]"), error_type

    result, error, error_type = None, None, None
    with _slots:
        try:
            with _lock:
                job.status = "running"
            on_event("event", f"Agent started on {job.provider} / {job.model}")
            chat_model = build_chat_model(job.provider, job.model, api_key)
            result = with_download(run_agent_job(
                chat_model, job.request, on_event, job.path,
                deadline=time.monotonic() + config.MAX_JOB_SECONDS,
            ))
        except AgentInterrupted as exc:  # provider died mid-run; maybe with a salvaged draft
            error, error_type = describe(exc.original)
            if exc.partial:
                result = with_download(exc.partial)
        except Exception as exc:  # surface a clean message; never the API key
            error, error_type = describe(exc)
        if error:
            logger.warning("Job %s… failed (%s): %s", job.id[:6], error_type, error)
        with _lock:
            job.result, job.error, job.error_type = result, error, error_type
            job.finished_at = time.time()
            job.status = "failed" if error else "completed"


def start_job(request: str, provider: str, model: str, api_key: str, client_ip: str) -> Job:
    """Queue a run. Raises ServerBusy when the visitor or the server is at its limit."""
    job = Job(id=secrets.token_urlsafe(24), request=request, provider=provider, model=model, client_ip=client_ip)
    with _lock:
        active = [j for j in _jobs.values() if j.finished_at is None]
        if sum(j.client_ip == client_ip for j in active) >= config.MAX_ACTIVE_JOBS_PER_IP:
            raise ServerBusy("You already have the maximum number of runs in progress. Wait for one to finish.")
        if len(active) >= config.MAX_CONCURRENT_JOBS + config.MAX_QUEUED_JOBS:
            raise ServerBusy("The server is busy right now. Please try again in a minute.")
        _jobs[job.id] = job
    threading.Thread(target=_run, args=(job, api_key), daemon=True).start()
    return job
