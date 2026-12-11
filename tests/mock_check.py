"""End-to-end check against the local multi-variant mock dealership site."""

from __future__ import annotations

import logging
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lotwalk.config import Config  # noqa: E402
from lotwalk.demo_site import LEADS, start  # noqa: E402
from lotwalk.models import CAPTCHA, SUBMIT_FAILED, SUCCESS  # noqa: E402
from lotwalk.runner import run_batch  # noqa: E402

logging.basicConfig(level=logging.WARNING)

EXPECTED = [
    ("v1", {SUCCESS}),
    ("v2", {SUCCESS}),
    ("v3", {SUCCESS}),
    ("v4", {SUCCESS}),
    ("v5", {CAPTCHA, SUBMIT_FAILED}),
    ("v6", {SUCCESS}),
    ("v7", {SUCCESS}),
    ("v8", {SUCCESS}),
    ("v9", {SUCCESS}),
]

# Guard against a variant "passing" through the wrong route.
EXPECTED_VEHICLE_PATH = {
    "v1": "/v1/vehicle/101",
    "v2": "/v2/vdp/201",
    "v3": "/v3/vehicle/301",
    "v4": "/v4/vehicle/401",
    "v6": "/v6/vehicle/601",
    "v7": "/v7/vehicle/701",
    "v8": "/v8/vehicle/801",
    "v9": "/v9/vehicle/901",
}
EXPECTED_INVENTORY_DETAIL = {
    "v2": "followed inventory link",
    "v4": "followed inventory link",
    "v6": "fallback path",
    "v7": "followed inventory link",
}


def main() -> int:
    server, base = start()
    try:
        urls = [f"{base}/{variant}/" for variant, _ in EXPECTED]
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                headless=True,
                timeout_ms=30_000,
                nav_timeout_ms=20_000,
                screenshot_dir=Path(tmp),
                webhook_url=f"{base}/crm/leads",
            )
            results = run_batch(urls, cfg)

        failures = 0
        for (variant, expected), result in zip(EXPECTED, results, strict=True):
            ok = result.status in expected
            vehicle = result.stage("vehicle")
            expected_path = EXPECTED_VEHICLE_PATH.get(variant)
            if ok and expected_path and vehicle and expected_path not in vehicle.url:
                ok = False
                result.error = f"reached {vehicle.url}, expected {expected_path}"
            inventory = result.stage("inventory")
            expected_detail = EXPECTED_INVENTORY_DETAIL.get(variant)
            if ok and expected_detail and inventory and expected_detail not in inventory.detail:
                ok = False
                result.error = f"inventory route {inventory.detail!r}, expected {expected_detail!r}"
            failures += 0 if ok else 1
            print(
                f"{'PASS' if ok else 'FAIL'}  {variant}: {result.status} "
                f"({result.duration_s:.1f}s) "
                f"{result.confirmation or result.error}"
            )
        successes = sum(1 for r in results if r.status == SUCCESS)
        confirmed_leads = [lead for lead in LEADS if lead.get("confirmed")]
        print(f"\n{successes}/{len(results)} confirmed submissions")
        print(f"webhook: {len(LEADS)} leads delivered ({len(confirmed_leads)} confirmed)")
        if len(confirmed_leads) != successes:
            print("FAIL webhook lead count does not match confirmed submissions")
            failures += 1
        return 0 if failures == 0 else 1
    finally:
        server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
