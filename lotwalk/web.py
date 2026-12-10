"""Optional local web UI for LOTWALK.

The browser automation has to run server-side, so this is a small FastAPI app
that executes jobs in a background thread and lets the page poll for progress.
It is intended to run on localhost; GitHub Pages cannot host it.
"""

from __future__ import annotations

import argparse
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Config
from .runner import run_batch
from .store import Store

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML = BASE_DIR / "web" / "index.html"
RUNS_DIR = Path.cwd() / "runs"

app = FastAPI(title="LOTWALK", version="1.0.0")
STORE = Store()


# ---------------------------------------------------------------------------
# Job store
# ---------------------------------------------------------------------------

@dataclass
class Job:
    id: str
    urls: list[str]
    dry_run: bool
    timeout: int
    webhook: str = ""
    status: str = "queued"  # queued | running | done | error
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    results: list[dict] = field(default_factory=list)
    error: str = ""
    log: list[str] = field(default_factory=list)


JOBS: dict[str, Job] = {}
LOCK = threading.Lock()
EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lotwalk-job")


class _JobLogHandler(logging.Handler):
    """Copy LOTWALK log lines into the running job so the UI can show them."""

    def __init__(self, job: Job) -> None:
        super().__init__(level=logging.INFO)
        self.job = job
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
        except Exception:
            return
        with LOCK:
            self.job.log.append(message)
            if len(self.job.log) > 600:
                del self.job.log[:100]


def _serialize(job: Job) -> dict:
    return {
        "id": job.id,
        "urls": job.urls,
        "dry_run": job.dry_run,
        "timeout": job.timeout,
        "webhook": job.webhook,
        "status": job.status,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "results": job.results,
        "error": job.error,
        "log": list(job.log),
    }


def _persist(job: Job) -> None:
    with LOCK:
        snapshot = _serialize(job)
    STORE.upsert_job(snapshot)


def _run_job(job_id: str) -> None:
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        job.status = "running"
        job.started_at = time.time()
    _persist(job)

    handler = _JobLogHandler(job)
    logger = logging.getLogger("lotwalk")
    logger.addHandler(handler)
    try:
        cfg = Config(
            headless=True,
            timeout_ms=job.timeout * 1000,
            nav_timeout_ms=min(job.timeout * 1000, 45_000),
            dry_run=job.dry_run,
            screenshot_dir=RUNS_DIR,
            webhook_url=job.webhook,
        )
        results = run_batch(job.urls, cfg)
        payloads = [result.to_dict() for result in results]
        with LOCK:
            job.results = payloads
            job.status = "done"
        STORE.add_results(job.id, payloads)
    except Exception as exc:  # noqa: BLE001 - surface any failure to the UI
        with LOCK:
            job.status = "error"
            job.error = f"{type(exc).__name__}: {exc}"
    finally:
        logger.removeHandler(handler)
        with LOCK:
            job.finished_at = time.time()
        _persist(job)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

class JobRequest(BaseModel):
    urls: list[str]
    dry_run: bool = False
    timeout: int = 45
    webhook: str = ""


def _normalize_urls(urls: list[str]) -> list[str]:
    cleaned: list[str] = []
    for url in urls:
        url = (url or "").strip()
        if not url:
            continue
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        cleaned.append(url)
    return cleaned


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.post("/api/jobs")
def create_job(request: JobRequest) -> dict:
    urls = _normalize_urls(request.urls)
    if not urls:
        raise HTTPException(status_code=400, detail="No valid URLs given")
    if len(urls) > 10:
        raise HTTPException(status_code=400, detail="At most 10 URLs per run")
    job = Job(
        id=uuid.uuid4().hex[:12],
        urls=urls,
        dry_run=request.dry_run,
        timeout=max(10, min(request.timeout, 120)),
        webhook=(request.webhook or "").strip(),
    )
    with LOCK:
        JOBS[job.id] = job
    _persist(job)
    EXECUTOR.submit(_run_job, job.id)
    return {"id": job.id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with LOCK:
        job = JOBS.get(job_id)
        if job:
            return _serialize(job)
    stored = STORE.get_job(job_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Job not found")
    return stored


@app.get("/api/history")
def history(limit: int = 20) -> dict:
    return {"jobs": STORE.list_jobs(limit=max(1, min(limit, 100)))}


@app.get("/api/stats")
def stats() -> dict:
    return STORE.stats()


RUNS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/runs", StaticFiles(directory=RUNS_DIR), name="runs")


def main() -> None:
    parser = argparse.ArgumentParser(prog="lotwalk-web", description="Run the LOTWALK web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
