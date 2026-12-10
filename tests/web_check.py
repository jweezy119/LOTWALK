"""Check the local web UI end to end: start the mock dealer + uvicorn, run a job."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Keep test runs out of the repository's lotwalk.db.
os.environ.setdefault("LOTWALK_DB", str(Path(tempfile.mkdtemp()) / "lotwalk-test.db"))

import uvicorn  # noqa: E402

from lotwalk.web import app  # noqa: E402
from tests.mock_site import start  # noqa: E402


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

    try:
        status, body = request("/")
        assert status == 200 and b"LOTWALK" in body, "index page did not render"

        _, body = request("/api/jobs", {"urls": [mock_base + "/v1/"], "timeout": 30})
        job_id = json.loads(body)["id"]

        deadline = time.time() + 120
        state = {}
        while time.time() < deadline:
            _, body = request(f"/api/jobs/{job_id}")
            state = json.loads(body)
            if state["status"] in {"done", "error"}:
                break
            time.sleep(1)

        assert state.get("status") == "done", f"job ended as {state.get('status')}: {state.get('error')}"
        assert state["results"], "job returned no results"
        result = state["results"][0]
        assert result["status"] == "SUCCESS", f"result was {result['status']}: {result['error']}"

        _, body = request("/api/history")
        history = json.loads(body)["jobs"]
        assert history and history[0]["id"] == job_id, "job missing from history"
        _, body = request("/api/stats")
        stats = json.loads(body)
        assert stats["confirmed"] >= 1, f"unexpected stats: {stats}"

        print(
            f"web check passed: {result['status']} - {result['confirmation']} "
            f"(history={len(history)}, confirmed={stats['confirmed']})"
        )
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        mock_server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
