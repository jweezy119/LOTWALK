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
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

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

    # -- analytics -------------------------------------------------------
    def metrics(self, limit: int = 1000) -> dict:
        """Aggregate stored results for the admin dashboard."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT payload, created_at FROM results ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()

        results: list[dict] = []
        for row in rows:
            try:
                payload = json.loads(row["payload"])
            except (TypeError, json.JSONDecodeError):
                continue
            payload["_created_at"] = row["created_at"]
            results.append(payload)

        total = len(results)
        statuses = Counter(str(item.get("status") or "UNKNOWN") for item in results)
        confirmed = statuses.get("SUCCESS", 0)
        durations = sorted(
            float(item.get("duration_s") or 0)
            for item in results
            if item.get("duration_s")
        )

        def rate(part: int, whole: int) -> float:
            return round(part / whole * 100, 1) if whole else 0.0

        def percentile(values: list[float], fraction: float) -> float:
            if not values:
                return 0.0
            index = min(len(values) - 1, max(0, round((len(values) - 1) * fraction)))
            return round(values[index], 1)

        # Stage funnel: how many runs got through each stage.
        funnel = []
        for stage in ("homepage", "inventory", "vehicle", "inquiry"):
            passed = sum(
                1
                for item in results
                if any(
                    s.get("name") == stage and s.get("ok")
                    for s in item.get("stages") or []
                )
            )
            funnel.append({"stage": stage, "count": passed, "rate": rate(passed, total)})

        # Per-site history (rows are newest first).
        sites: dict[str, dict] = {}
        for item in results:
            host = urlparse(item.get("homepage") or "").hostname or "unknown"
            host = host.removeprefix("www.")
            site = sites.setdefault(
                host,
                {
                    "host": host,
                    "runs": 0,
                    "confirmed": 0,
                    "durations": [],
                    "statuses": Counter(),
                    "last_status": "",
                    "last_seen": 0.0,
                },
            )
            site["runs"] += 1
            status = str(item.get("status") or "UNKNOWN")
            site["statuses"][status] += 1
            if status == "SUCCESS":
                site["confirmed"] += 1
            if item.get("duration_s"):
                site["durations"].append(float(item["duration_s"]))
            if not site["last_status"]:
                site["last_status"] = status
                site["last_seen"] = item["_created_at"]

        site_list = []
        for site in sites.values():
            site_list.append(
                {
                    "host": site["host"],
                    "runs": site["runs"],
                    "confirmed": site["confirmed"],
                    "rate": rate(site["confirmed"], site["runs"]),
                    "last_status": site["last_status"],
                    "last_seen": site["last_seen"],
                    "avg_duration": round(
                        sum(site["durations"]) / len(site["durations"]), 1
                    )
                    if site["durations"]
                    else 0.0,
                    "statuses": dict(site["statuses"]),
                }
            )
        site_list.sort(key=lambda item: (-item["runs"], item["host"]))

        failures = [
            {
                "status": status,
                "count": count,
                "share": rate(count, total),
            }
            for status, count in statuses.most_common()
            if status not in {"SUCCESS", "DRY_RUN"}
        ]

        # Daily trend for the last 14 days that have data.
        trend: dict[str, dict] = {}
        for item in results:
            day = datetime.fromtimestamp(
                item["_created_at"], tz=timezone.utc
            ).strftime("%Y-%m-%d")
            bucket = trend.setdefault(day, {"date": day, "runs": 0, "confirmed": 0})
            bucket["runs"] += 1
            if item.get("status") == "SUCCESS":
                bucket["confirmed"] += 1
        trend_list = sorted(trend.values(), key=lambda item: item["date"])[-14:]

        # Deterministic, explainable recommendations.
        insights: list[dict] = []
        if not total:
            insights.append(
                {
                    "tone": "info",
                    "text": "No runs stored yet. Run the demo or a batch, then reload this page.",
                }
            )
        else:
            captcha = statuses.get("CAPTCHA_BLOCKED", 0)
            if captcha and rate(captcha, total) >= 15:
                insights.append(
                    {
                        "tone": "warn",
                        "text": f"{captcha} of {total} runs ({rate(captcha, total)}%) were blocked by bot protection. "
                        "Prefer headed runs, a warmed browser profile, or dealer-authorized testing.",
                    }
                )
            if failures:
                top = failures[0]
                if top["share"] >= 25:
                    insights.append(
                        {
                            "tone": "warn",
                            "text": f"Largest failure class: {top['status']} ({top['count']} runs, {top['share']}%). "
                            "Check its stored traces and HTML before tuning heuristics.",
                        }
                    )
            inventory, vehicle = funnel[1], funnel[2]
            if inventory["count"] and vehicle["rate"] < inventory["rate"] * 0.8:
                insights.append(
                    {
                        "tone": "warn",
                        "text": f"Vehicle discovery is the bottleneck: {inventory['rate']}% reach inventory "
                        f"but only {vehicle['rate']}% reach a vehicle. Inventory-card parsing is the next lever.",
                    }
                )
            stuck = [site for site in site_list if site["runs"] >= 2 and site["confirmed"] == 0]
            if stuck:
                hosts = ", ".join(site["host"] for site in stuck[:4])
                insights.append(
                    {
                        "tone": "warn",
                        "text": f"{len(stuck)} site(s) have never confirmed after multiple runs ({hosts}). "
                        "Their last artifacts are the best starting point.",
                    }
                )
            if confirmed == total:
                insights.append(
                    {
                        "tone": "good",
                        "text": "Every stored run was confirmed. The current heuristics are matching this workload.",
                    }
                )
            elif rate(confirmed, total) >= 70:
                insights.append(
                    {
                        "tone": "good",
                        "text": f"{rate(confirmed, total)}% of stored runs were confirmed - above the 70% evaluation bar.",
                    }
                )
            if durations:
                insights.append(
                    {
                        "tone": "info",
                        "text": f"Run duration: median {percentile(durations, 0.5)}s, p90 {percentile(durations, 0.9)}s. "
                        "Long tails usually mean JS-heavy inventory pages or bot interstitials.",
                    }
                )

        return {
            "generated_at": time.time(),
            "totals": {
                "runs": total,
                "confirmed": confirmed,
                "confirmed_rate": rate(confirmed, total),
                "form_ready": statuses.get("DRY_RUN", 0),
                "failed": total - confirmed - statuses.get("DRY_RUN", 0),
                "sites": len(site_list),
                "avg_duration": round(sum(durations) / len(durations), 1) if durations else 0.0,
                "median_duration": percentile(durations, 0.5),
                "p90_duration": percentile(durations, 0.9),
            },
            "by_status": [
                {"status": status, "count": count, "share": rate(count, total)}
                for status, count in statuses.most_common()
            ],
            "funnel": funnel,
            "sites": site_list,
            "failures": failures,
            "trend": trend_list,
            "insights": insights,
        }
