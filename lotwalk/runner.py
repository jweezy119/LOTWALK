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
from .heuristics import same_site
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
    events: list[str] = []

    def record(line: str) -> None:
        if len(events) < 500:
            events.append(line)

    def on_console(message) -> None:
        try:
            record(f"[console:{message.type}] {message.text}")
        except Exception:
            pass

    def on_pageerror(error) -> None:
        record(f"[pageerror] {error}")

    def on_requestfailed(request) -> None:
        try:
            if same_site(homepage, request.url):
                record(f"[requestfailed] {request.url} {request.failure}")
        except Exception:
            pass

    try:
        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("requestfailed", on_requestfailed)
    except Exception:
        pass

    if cfg.trace:
        try:
            context.tracing.start(screenshots=True, snapshots=True, sources=True)
        except Exception:
            log.debug("could not start tracing", exc_info=True)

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
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        failed = result.status not in {SUCCESS, DRY_RUN}
        if failed:
            result.screenshot = take_screenshot(page, run_dir / "failure.png")
            if cfg.keep_html:
                result.html_dump = save_html(page, run_dir / "failure.html")
            if events:
                log_path = run_dir / "failure.log"
                try:
                    log_path.write_text("\n".join(events), encoding="utf-8", errors="ignore")
                    result.events_log = str(log_path)
                except Exception:
                    pass
        if cfg.trace:
            try:
                if failed:
                    trace_path = run_dir / "trace.zip"
                    context.tracing.stop(path=str(trace_path))
                    result.trace = str(trace_path)
                else:
                    context.tracing.stop()
            except Exception:
                log.debug("could not stop tracing", exc_info=True)
        try:
            context.close()
        except Exception:
            pass
