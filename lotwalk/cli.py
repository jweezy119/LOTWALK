"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import Config
from .models import DRY_RUN, SUCCESS
from .report import build_report
from .runner import run_batch


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lotwalk",
        description=(
            "Given dealership homepage URLs, find new inventory, open a vehicle, "
            "submit a test inquiry and report whether the site confirmed it."
        ),
    )
    parser.add_argument("urls", nargs="*", help="Dealership homepage URLs")
    parser.add_argument("--file", help="Text file with one URL per line")
    parser.add_argument("--json", dest="json_path", help="Write machine-readable results here")
    parser.add_argument("--report", dest="report_path", help="Write a self-contained HTML report here")
    parser.add_argument("--headed", action="store_true", help="Show the browser window")
    parser.add_argument("--dry-run", action="store_true", help="Stop before submitting the form")
    parser.add_argument("--timeout", type=int, default=45, help="Per-action timeout in seconds")
    parser.add_argument(
        "--challenge-wait",
        type=int,
        default=20,
        help="Seconds to wait for a bot challenge to clear (default 20)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=1,
        help="Retry a URL if it fails before the inquiry stage (default 1)",
    )
    parser.add_argument(
        "--no-block-ads",
        action="store_true",
        help="Load ads/trackers instead of blocking them (debugging)",
    )
    parser.add_argument(
        "--no-trace",
        action="store_true",
        help="Do not record a Playwright trace on failure",
    )
    parser.add_argument(
        "--no-html",
        action="store_true",
        help="Do not save the page HTML on failure",
    )
    parser.add_argument("--screenshot-dir", default="runs", help="Where failure screenshots go")
    parser.add_argument("--keep-html", action="store_true", help="Save page HTML on failure")
    parser.add_argument("--email", default="testlead@example.com", help="Test lead email")
    parser.add_argument("--phone", default="3125550100", help="Test lead phone")
    parser.add_argument("--name", default="Test Lead", help="Test lead full name")
    parser.add_argument(
        "--webhook",
        default="",
        help="POST confirmed leads as JSON to this CRM webhook URL",
    )
    parser.add_argument("--quiet", action="store_true", help="Only print the final summary")
    return parser


def _collect_urls(args) -> list[str]:
    urls = list(args.urls)
    if args.file:
        for line in Path(args.file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    # Normalise bare domains.
    cleaned = []
    for url in urls:
        url = url.strip()
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        if url:
            cleaned.append(url)
    return cleaned


def _print_result(result) -> None:
    mark = "OK " if result.status in {SUCCESS, DRY_RUN} else "FAIL"
    print(f"[{mark}] {result.homepage}")
    print(f"       status: {result.status}  ({result.duration_s:.1f}s)")
    if result.final_url:
        print(f"       final:  {result.final_url}")
    if result.confirmation:
        print(f"       confirmed: {result.confirmation}")
    if result.error:
        print(f"       error: {result.error}")
    if result.webhook_status:
        detail = f" ({result.webhook_error})" if result.webhook_error else ""
        print(f"       webhook: {result.webhook_status}{detail}")
    for stage in result.stages:
        flag = "ok" if stage.ok else "!!"
        print(f"       {flag} {stage.name}: {stage.detail or stage.url}")
    if result.screenshot:
        print(f"       screenshot: {result.screenshot}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    urls = _collect_urls(args)
    if not urls:
        print("error: no URLs given", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )

    full_name = args.name.strip()
    parts = full_name.split()
    cfg = Config(
        headless=not args.headed,
        timeout_ms=args.timeout * 1000,
        nav_timeout_ms=min(args.timeout * 1000, 45_000),
        challenge_wait_ms=max(0, args.challenge_wait) * 1000,
        dry_run=args.dry_run,
        retries=max(0, args.retries),
        block_ads=not args.no_block_ads,
        screenshot_dir=Path(args.screenshot_dir),
        keep_html=not args.no_html,
        trace=not args.no_trace,
        webhook_url=args.webhook,
        email=args.email,
        phone=args.phone,
        full_name=full_name,
        first_name=parts[0] if parts else "Test",
        last_name=" ".join(parts[1:]) if len(parts) > 1 else "Lead",
    )

    results = run_batch(urls, cfg)

    print()
    for result in results:
        _print_result(result)
        print()
    successes = sum(1 for r in results if r.status == SUCCESS)
    dry = sum(1 for r in results if r.status == DRY_RUN)
    if args.dry_run:
        print(f"Summary: {dry}/{len(results)} located an inquiry form (dry run, nothing submitted)")
    else:
        print(f"Summary: {successes}/{len(results)} confirmed submissions")

    if args.json_path:
        Path(args.json_path).write_text(
            json.dumps([r.to_dict() for r in results], indent=2), encoding="utf-8"
        )
        print(f"JSON written to {args.json_path}")

    if args.report_path:
        Path(args.report_path).write_text(
            build_report(results, dry_run=cfg.dry_run), encoding="utf-8"
        )
        print(f"HTML report written to {args.report_path}")

    if args.dry_run:
        return 0 if dry == len(results) else 1
    return 0 if successes == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
