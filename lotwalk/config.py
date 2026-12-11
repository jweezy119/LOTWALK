"""Runtime configuration for one batch run."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Config:
    # Browser / network
    headless: bool = True
    timeout_ms: int = 45_000
    nav_timeout_ms: int = 30_000
    challenge_wait_ms: int = 20_000
    slow_mo_ms: int = 0
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    # Behaviour
    dry_run: bool = False
    max_attempts: int = 3
    retries: int = 1
    block_ads: bool = True
    screenshot_dir: Path = Path("runs")
    keep_html: bool = True
    trace: bool = True
    webhook_url: str = ""

    # Test lead data (all fictitious / reserved for testing)
    full_name: str = "Test Lead"
    first_name: str = "Test"
    last_name: str = "Lead"
    email: str = "testlead@example.com"
    phone: str = "3125550100"
    zip_code: str = "60601"
    state: str = "IL"
    city: str = "Chicago"
    address: str = "123 Test Street"
    message: str = (
        "This is a test inquiry submitted by an automated evaluation tool. "
        "Please disregard this message."
    )

    # Internal
    viewport: dict = field(default_factory=lambda: {"width": 1366, "height": 900})
