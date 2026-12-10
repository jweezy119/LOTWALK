"""Data types shared across the tool."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# Terminal status for one homepage URL.
SUCCESS = "SUCCESS"
DRY_RUN = "DRY_RUN"
NO_INVENTORY = "NO_INVENTORY_LINK"
NO_VEHICLE = "NO_VEHICLE"
NO_FORM = "NO_INQUIRY_FORM"
SUBMIT_FAILED = "SUBMIT_FAILED"
CAPTCHA = "CAPTCHA_BLOCKED"
NAV_ERROR = "NAVIGATION_ERROR"


@dataclass
class Stage:
    """One step of the pipeline (homepage, inventory, vehicle, inquiry)."""

    name: str
    ok: bool
    detail: str = ""
    url: str = ""


@dataclass
class InquiryResult:
    """Outcome for a single dealership homepage."""

    homepage: str
    status: str = NAV_ERROR
    final_url: str = ""
    confirmation: str = ""
    error: str = ""
    duration_s: float = 0.0
    stages: list[Stage] = field(default_factory=list)
    screenshot: str = ""
    trace: str = ""
    html_dump: str = ""
    events_log: str = ""
    webhook_status: str = ""
    webhook_error: str = ""

    def stage(self, name: str) -> Stage | None:
        for item in self.stages:
            if item.name == name:
                return item
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "homepage": self.homepage,
            "status": self.status,
            "final_url": self.final_url,
            "confirmation": self.confirmation,
            "error": self.error,
            "duration_s": round(self.duration_s, 2),
            "stages": [
                {"name": s.name, "ok": s.ok, "detail": s.detail, "url": s.url}
                for s in self.stages
            ],
            "screenshot": self.screenshot,
            "trace": self.trace,
            "html_dump": self.html_dump,
            "events_log": self.events_log,
            "webhook_status": self.webhook_status,
            "webhook_error": self.webhook_error,
        }
