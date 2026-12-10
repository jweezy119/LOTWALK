"""Optional CRM webhook delivery.

When a run is confirmed, LOTWALK can POST a CRM-shaped lead payload to a URL
(for example a VinSolutions/BDC intake endpoint).  Disabled by default; enable
with ``--webhook`` on the CLI or the webhook field in the UI.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .config import Config
from .models import SUCCESS, InquiryResult


def lead_payload(result: InquiryResult, cfg: Config) -> dict:
    vehicle = result.stage("vehicle")
    return {
        "source": "LOTWALK",
        "event": "dealer_inquiry",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "customer": {
            "name": cfg.full_name,
            "first_name": cfg.first_name,
            "last_name": cfg.last_name,
            "email": cfg.email,
            "phone": cfg.phone,
            "zip": cfg.zip_code,
            "state": cfg.state,
        },
        "dealership": {
            "homepage": result.homepage,
            "final_url": result.final_url,
        },
        "vehicle": {
            "detail_url": vehicle.url if vehicle else "",
            "detail": vehicle.detail if vehicle else "",
        },
        "status": result.status,
        "confirmed": result.status == SUCCESS,
        "confirmation": result.confirmation,
        "error": result.error,
        "duration_s": round(result.duration_s, 2),
    }


def send_webhook(url: str, payload: dict, timeout: int = 10) -> tuple[bool, str]:
    """POST JSON to the webhook. Returns (ok, detail)."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "LOTWALK/1.0",
        },
    )
    token = os.environ.get("LOTWALK_WEBHOOK_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return True, f"HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - network failures must not kill a run
        return False, f"{type(exc).__name__}: {exc}"


def deliver(result: InquiryResult, cfg: Config) -> None:
    """Attach webhook delivery status to a result. Only confirmed leads are sent."""
    if not cfg.webhook_url:
        return
    if result.status != SUCCESS:
        result.webhook_status = "skipped"
        result.webhook_error = f"not confirmed ({result.status})"
        return
    ok, detail = send_webhook(cfg.webhook_url, lead_payload(result, cfg))
    result.webhook_status = "sent" if ok else "failed"
    result.webhook_error = "" if ok else detail
