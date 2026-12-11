"""Check the local web UI end to end: start the mock dealer + uvicorn, run a job."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Keep test runs out of the repository's lotwalk.db.
os.environ.setdefault("LOTWALK_DB", str(Path(tempfile.mkdtemp()) / "lotwalk-test.db"))

import uvicorn  # noqa: E402

from lotwalk.demo_site import start  # noqa: E402
from lotwalk.web import app  # noqa: E402


def main() -> int:
    mock_server, mock_base = start()
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"

    def request(path: str, payload: dict | None = None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            base + path, data=data, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            body = response.read()
            return response.status, body

    def wait_job(job_id: str, timeout: int = 180) -> dict:
        deadline = time.time() + timeout
        state: dict = {}
        while time.time() < deadline:
            _, body = request(f"/api/jobs/{job_id}")
            state = json.loads(body)
            if state["status"] in {"done", "error"}:
                break
            time.sleep(1)
        return state

    try:
        status, body = request("/")
        assert status == 200 and b"LOTWALK" in body, "index page did not render"

        _, body = request("/api/jobs", {"urls": [mock_base + "/v1/"], "timeout": 30})
        job_id = json.loads(body)["id"]
        state = wait_job(job_id)
        assert state.get("status") == "done", f"job ended as {state.get('status')}: {state.get('error')}"
        assert state["results"], "job returned no results"
        result = state["results"][0]
        assert result["status"] == "SUCCESS", f"result was {result['status']}: {result['error']}"

        status, body = request(f"/api/jobs/{job_id}/report")
        assert status == 200 and b"LOTWALK" in body, "HTML report endpoint failed"

        # The demo endpoint starts the built-in mock dealerships and runs three.
        _, body = request("/api/demo", {})
        demo_id = json.loads(body)["id"]
        demo_state = wait_job(demo_id)
        assert demo_state.get("status") == "done", f"demo ended as {demo_state.get('status')}: {demo_state.get('error')}"
        assert len(demo_state["results"]) == 3, "demo did not run three sites"
        demo_statuses = [item["status"] for item in demo_state["results"]]
        assert all(status == "SUCCESS" for status in demo_statuses), f"demo results: {demo_statuses}"

        status, body = request("/admin")
        assert status == 200 and b"Metrics dashboard" in body, "admin page failed"
        _, body = request("/api/metrics")
        metrics = json.loads(body)
        assert metrics["totals"]["runs"] >= 4, f"unexpected metrics: {metrics['totals']}"
        assert metrics["funnel"][0]["count"] >= 4, "homepage funnel is wrong"
        assert metrics["sites"], "metrics has no per-site history"

        _, body = request("/api/history")
        history = json.loads(body)["jobs"]
        assert any(job["id"] == job_id for job in history), "job missing from history"
        _, body = request("/api/stats")
        stats = json.loads(body)
        assert stats["confirmed"] >= 4, f"unexpected stats: {stats}"

        print(
            f"web check passed: {result['status']} - {result['confirmation']} "
            f"| demo {demo_statuses} | history={len(history)} confirmed={stats['confirmed']}"
        )
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        mock_server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
