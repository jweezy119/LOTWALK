"""Orchestrate a batch of dealership homepages."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable

from playwright.sync_api import sync_playwright

from .browser import (
    Timer,
    is_bot_challenge,
    launch,
    new_context,
    safe_goto,
    save_html,
    take_screenshot,
    timestamp_slug,
)
from .config import Config
from .discovery import open_new_inventory, open_vehicle
from .inquiry import submit_inquiry
from .models import (
    CAPTCHA,
    DRY_RUN,
    NAV_ERROR,
    NO_FORM,
    NO_INVENTORY,
    NO_VEHICLE,
    SUCCESS,
    InquiryResult,
    Stage,
)
from .webhook import deliver

log = logging.getLogger("lotwalk")


_RETRYABLE = {NO_INVENTORY, NO_VEHICLE, NO_FORM, NAV_ERROR}


def run_batch(
    urls: list[str],
    cfg: Config,
    on_result: Callable[[InquiryResult, int, int], None] | None = None,
) -> list[InquiryResult]:
    results: list[InquiryResult] = []
    with sync_playwright() as playwright:
        browser = launch(playwright, cfg)
        try:
            for index, url in enumerate(urls):
                result = run_one(browser, url, cfg)
                # Retry only failures that happened before any inquiry was
                # attempted: retrying after a submit could duplicate a lead.
                attempts = 0
                while (
                    attempts < cfg.retries
                    and result.status in _RETRYABLE
                    and result.stage("inquiry") is None
                ):
                    attempts += 1
                    log.info("retrying %s after %s", url, result.status)
                    result = run_one(browser, url, cfg)
                deliver(result, cfg)
                if result.webhook_status:
                    log.info(
                        "webhook %s %s",
                        result.webhook_status,
                        result.webhook_error,
                    )
                results.append(result)
                if on_result:
                    try:
                        on_result(result, index, len(urls))
                    except Exception:  # noqa: BLE001 - progress is best effort
                        log.debug("progress callback failed", exc_info=True)
        finally:
            browser.close()
    return results


def run_one(browser, homepage: str, cfg: Config) -> InquiryResult:
    timer = Timer()
    result = InquiryResult(homepage=homepage)
    context = new_context(browser, cfg)
    page = context.new_page()
    run_dir = cfg.screenshot_dir / time.strftime("%Y%m%d-%H%M%S") / timestamp_slug(homepage)

    log.info("---- %s ----", homepage)
    try:
        if not safe_goto(page, homepage, cfg):
            result.status = NAV_ERROR
            result.error = "homepage did not load"
            result.stages.append(Stage("homepage", False, result.error, page.url))
            return result
        result.stages.append(Stage("homepage", True, "loaded", page.url))
        log.info("homepage loaded: %s", page.url)

        page, ok, detail = open_new_inventory(page, cfg)
        result.stages.append(Stage("inventory", ok, detail, page.url))
        if not ok:
            if is_bot_challenge(page):
                result.status = CAPTCHA
                result.error = "bot challenge blocked the inventory page"
            else:
                result.status = NO_INVENTORY
                result.error = detail
            return result
        log.info("inventory: %s", page.url)

        page, ok, detail = open_vehicle(page, cfg)
        result.stages.append(Stage("vehicle", ok, detail, page.url))
        if not ok:
            if is_bot_challenge(page):
                result.status = CAPTCHA
                result.error = "bot challenge blocked the vehicle page"
            else:
                result.status = NO_VEHICLE
                result.error = detail
            return result
        log.info("vehicle: %s", page.url)

        page, status, evidence, error = submit_inquiry(page, cfg, prepare_only=cfg.dry_run)
        result.status = status
        result.confirmation = evidence
        result.error = error
        result.stages.append(Stage("inquiry", status in {SUCCESS, DRY_RUN}, evidence or error, page.url))
        log.info("inquiry: %s %s", status, evidence or error)
        return result
    except Exception as exc:  # noqa: BLE001 - one bad site must not kill the batch
        result.status = NAV_ERROR
        result.error = f"{type(exc).__name__}: {exc}"
        result.stages.append(Stage("exception", False, result.error, page.url))
        log.exception("unexpected failure for %s", homepage)
        return result
    finally:
        result.final_url = page.url
        result.duration_s = timer.elapsed
        if result.status not in {SUCCESS, DRY_RUN}:
            shot = take_screenshot(page, run_dir / "failure.png")
            result.screenshot = shot
            if cfg.keep_html:
                save_html(page, run_dir / "failure.html")
        try:
            context.close()
        except Exception:
            pass
