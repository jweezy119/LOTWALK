"""SQLite persistence for LOTWALK runs.

The CLI does not need a database, but the web UI does: it keeps run history and
exposes simple aggregate stats.  Each operation opens a short-lived connection
so the store is safe to use from uvicorn's request threads and the worker.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

DEFAULT_DB = Path(os.environ.get("LOTWALK_DB", Path.cwd() / "lotwalk.db"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    status      TEXT NOT NULL,
    dry_run     INTEGER NOT NULL DEFAULT 0,
    timeout     INTEGER NOT NULL DEFAULT 45,
    webhook     TEXT NOT NULL DEFAULT '',
    urls        TEXT NOT NULL,
    log         TEXT NOT NULL DEFAULT '[]',
    error       TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    started_at  REAL,
    finished_at REAL
);

CREATE TABLE IF NOT EXISTS results (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    homepage   TEXT NOT NULL,
    status     TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_results_job ON results(job_id);
CREATE INDEX IF NOT EXISTS idx_results_status ON results(status);
"""


class Store:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    # -- plumbing --------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    # -- jobs ------------------------------------------------------------
    def upsert_job(self, job: dict) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO jobs
                    (id, status, dry_run, timeout, webhook, urls, log, error,
                     created_at, started_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status,
                    log=excluded.log,
                    error=excluded.error,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at
                """,
                (
                    job["id"],
                    job.get("status", "queued"),
                    int(bool(job.get("dry_run"))),
                    int(job.get("timeout", 45)),
                    job.get("webhook", ""),
                    json.dumps(job.get("urls", [])),
                    json.dumps(job.get("log", [])),
                    job.get("error", ""),
                    job.get("created_at", time.time()),
                    job.get("started_at"),
                    job.get("finished_at"),
                ),
            )

    def add_results(self, job_id: str, results: list[dict]) -> None:
        if not results:
            return
        now = time.time()
        with closing(self._connect()) as conn, conn:
            conn.executemany(
                "INSERT INTO results (job_id, homepage, status, payload, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        job_id,
                        result.get("homepage", ""),
                        result.get("status", ""),
                        json.dumps(result),
                        now,
                    )
                    for result in results
                ],
            )

    def get_job(self, job_id: str) -> dict | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return None
            results = [
                json.loads(item["payload"])
                for item in conn.execute(
                    "SELECT payload FROM results WHERE job_id = ? ORDER BY id", (job_id,)
                )
            ]
        return {
            "id": row["id"],
            "status": row["status"],
            "dry_run": bool(row["dry_run"]),
            "timeout": row["timeout"],
            "webhook": row["webhook"],
            "urls": json.loads(row["urls"]),
            "log": json.loads(row["log"]),
            "error": row["error"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "results": results,
        }

    def list_jobs(self, limit: int = 20) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT j.id, j.status, j.dry_run, j.urls, j.created_at, j.finished_at,
                       (SELECT COUNT(*) FROM results r WHERE r.job_id = j.id) AS result_count,
                       (SELECT COUNT(*) FROM results r WHERE r.job_id = j.id
                          AND r.status = 'SUCCESS') AS success_count
                FROM jobs j
                ORDER BY j.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "status": row["status"],
                "dry_run": bool(row["dry_run"]),
                "urls": json.loads(row["urls"]),
                "created_at": row["created_at"],
                "finished_at": row["finished_at"],
                "result_count": row["result_count"],
                "success_count": row["success_count"],
            }
            for row in rows
        ]

    def stats(self) -> dict:
        with closing(self._connect()) as conn:
            total_jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            total_results = conn.execute("SELECT COUNT(*) FROM results").fetchone()[0]
            by_status = {
                row["status"]: row["count"]
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS count FROM results GROUP BY status"
                )
            }
        confirmed = by_status.get("SUCCESS", 0)
        return {
            "jobs": total_jobs,
            "results": total_results,
            "by_status": by_status,
            "confirmed": confirmed,
            "confirmed_rate": round(confirmed / total_results, 3) if total_results else 0.0,
        }
