"""FastAPI entry point — Autonomous Document Agent (Deep Agents edition).

POST /agent                               {"request", "provider", "model", "api_key"} -> {job_id}
GET  /api/jobs/{job_id}                   poll live todos/events/result
GET  /api/jobs/{job_id}/files/{file_id}   the job's generated .docx
GET  /api/models                          provider -> model catalog (OpenRouter fetched live)
GET  /health                              liveness check
GET  /                                    the web UI (built React app)
"""

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app import config, jobs
from app.limits import BodySizeLimitMiddleware, RateLimiter, client_ip
from app.providers import get_catalog, retired_model_message

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logger = logging.getLogger("agent.main")

CLEANUP_INTERVAL = 60  # seconds
run_limiter = RateLimiter(config.RATE_LIMIT_RUNS, config.RATE_LIMIT_WINDOW_SECONDS)


async def _cleanup_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(jobs.cleanup)
            run_limiter.prune()
        except Exception:  # a locked file must not stop later cleanups
            logger.exception("Cleanup failed")
        await asyncio.sleep(CLEANUP_INTERVAL)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_cleanup_loop())
    yield
    task.cancel()


app = FastAPI(
    title="Autonomous Document Agent",
    description="LangChain Deep Agent that plans, executes, and delivers Word documents. Bring your own LLM key.",
    version="2.1.0",
    lifespan=lifespan,
)

app.add_middleware(BodySizeLimitMiddleware, max_bytes=config.MAX_BODY_BYTES)
app.add_middleware(  # added last so it is outermost: error responses need CORS headers too
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
    expose_headers=["Retry-After"],
)


class AgentRequest(BaseModel):
    request: str = Field(..., min_length=10, max_length=4000)
    provider: Literal["openai", "anthropic", "groq", "openrouter"]
    model: str = Field(..., min_length=2, max_length=120)
    api_key: str = Field(..., min_length=8, max_length=300, description="Used for this run only, never stored")

    @field_validator("request", "model", "api_key", mode="before")
    @classmethod
    def strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """Readable message; FastAPI's default echoes the input, which can hold the API key."""
    problems = [f"{error['loc'][-1]}: {error['msg']}" for error in exc.errors()]
    return JSONResponse({"detail": "; ".join(problems)}, status_code=422)


@app.post("/agent")
def create_agent_job(body: AgentRequest, request: Request) -> dict:
    if message := retired_model_message(body.provider, body.model):
        raise HTTPException(status_code=400, detail=message)
    ip = client_ip(request)
    if wait := run_limiter.retry_after(ip):
        raise HTTPException(
            status_code=429,
            detail=f"Too many runs from your network. Try again in {-(-wait // 60)} min.",
            headers={"Retry-After": str(wait)},
        )
    try:
        job = jobs.start_job(body.request, body.provider, body.model, body.api_key, ip)
    except jobs.ServerBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "60"}) from exc
    return {"job_id": job.id, "status": job.status, "poll_url": f"/api/jobs/{job.id}"}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> JSONResponse:
    job = jobs.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or expired")
    return JSONResponse(job.to_dict(), headers={"Cache-Control": "no-store"})


@app.get("/api/jobs/{job_id}/files/{file_id}")
def download(job_id: str, file_id: str) -> FileResponse:
    job = jobs.get_job(job_id)
    if (
        job is None
        or job.result is None
        or not secrets.compare_digest(file_id.encode(), job.file_id.encode())
        or not job.path.is_file()
    ):
        raise HTTPException(status_code=404, detail="Document not found or expired")
    return FileResponse(
        job.path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=job.result["filename"],
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/models")
def list_models(free_only: bool = False) -> dict:
    return {"providers": get_catalog(free_only_openrouter=free_only)}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


# Serve the built frontend (frontend/dist) at / — API routes above take priority.
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="ui")
