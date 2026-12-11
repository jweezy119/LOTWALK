"""Self-contained HTML report for a LOTWALK run."""

from __future__ import annotations

import base64
import html
import time
from pathlib import Path

from .models import DRY_RUN, SUCCESS, InquiryResult

_STATUS = {
    "SUCCESS": ("Confirmed", "ok", "The dealership site confirmed the test inquiry."),
    "DRY_RUN": ("Form ready", "info", "The inquiry form was found and filled, but not submitted (dry run)."),
    "NO_INVENTORY_LINK": ("No inventory link", "fail", "The homepage had no usable link to the new-vehicle inventory."),
    "NO_VEHICLE": ("No vehicle found", "fail", "The inventory page had no vehicle we could open."),
    "NO_INQUIRY_FORM": ("No inquiry form", "fail", "The vehicle page had no inquiry form we could fill."),
    "SUBMIT_FAILED": ("Submit failed", "fail", "The form was submitted, but the site did not confirm it."),
    "CAPTCHA_BLOCKED": ("Blocked by CAPTCHA", "warn", "The site's bot protection or CAPTCHA stopped the run."),
    "NAVIGATION_ERROR": ("Could not load", "fail", "The page failed to load or an unexpected error occurred."),
}

_STAGE_LABELS = {
    "homepage": "Homepage",
    "inventory": "New-vehicle inventory",
    "vehicle": "Vehicle details",
    "inquiry": "Inquiry form",
    "exception": "Unexpected error",
}


def _as_dict(result) -> dict:
    if isinstance(result, InquiryResult):
        return result.to_dict()
    return dict(result)


def _status(status: str) -> tuple[str, str, str]:
    return _STATUS.get(status, (status or "Unknown", "fail", ""))


def _embed_screenshot(path: str) -> str:
    if not path:
        return ""
    file = Path(path)
    try:
        if not file.exists() or file.stat().st_size > 8_000_000:
            return ""
        data = base64.b64encode(file.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{data}"
    except Exception:
        return ""


def _short(value: str, limit: int = 180) -> str:
    value = (value or "").strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _duration(value) -> str:
    try:
        return f"{float(value):.1f}s"
    except (TypeError, ValueError):
        return ""


def build_report(
    results: list,
    title: str = "LOTWALK report",
    dry_run: bool = False,
) -> str:
    items = [_as_dict(result) for result in results]
    total = len(items)
    confirmed = sum(1 for item in items if item.get("status") == SUCCESS)
    ready = sum(1 for item in items if item.get("status") == DRY_RUN)
    failed = total - confirmed - ready
    generated = time.strftime("%Y-%m-%d %H:%M:%S")

    rows = []
    cards = []
    for number, item in enumerate(items, 1):
        label, tone, help_text = _status(item.get("status", ""))
        homepage = html.escape(item.get("homepage") or "")
        duration = _duration(item.get("duration_s"))
        detail = _short(item.get("confirmation") or item.get("error") or "")
        rows.append(
            f"<tr><td>{number}</td><td class='url'>{homepage}</td>"
            f"<td><span class='pill {tone}'>{html.escape(label)}</span></td>"
            f"<td>{html.escape(duration)}</td><td>{html.escape(detail)}</td></tr>"
        )

        stages = item.get("stages") or []
        stage_rows = "".join(
            f"<li class='{'ok' if stage.get('ok') else 'bad'}'>"
            f"<b>{html.escape(_STAGE_LABELS.get(stage.get('name', ''), stage.get('name', '')))}</b> "
            f"{html.escape(_short(stage.get('detail') or stage.get('url') or '', 240))}</li>"
            for stage in stages
        )
        artifacts = []
        for key, label_text in (
            ("trace", "Playwright trace"),
            ("html_dump", "Saved HTML"),
            ("events_log", "Console log"),
            ("screenshot", "Screenshot"),
        ):
            if item.get(key):
                artifacts.append(
                    f"<li><b>{label_text}</b>: <code>{html.escape(str(item[key]))}</code></li>"
                )

        image_src = _embed_screenshot(item.get("screenshot") or "")
        image = (
            f"<img class='shot' alt='failure screenshot' src='{image_src}'>"
            if image_src
            else ""
        )

        cards.append(
            f"<article class='card {tone}'>"
            f"<div class='card-head'><span class='pill {tone}'>{html.escape(label)}</span>"
            f"<span class='site'>{homepage}</span>"
            f"<span class='dur'>{html.escape(duration)}</span></div>"
            f"<p class='help'>{html.escape(help_text)}</p>"
            + (
                f"<p class='evidence'>{html.escape(_short(item.get('confirmation') or '', 300))}</p>"
                if item.get("confirmation")
                else ""
            )
            + (
                f"<p class='error'>{html.escape(_short(item.get('error') or '', 300))}</p>"
                if item.get("error")
                else ""
            )
            + (f"<ul class='stages'>{stage_rows}</ul>" if stage_rows else "")
            + (
                f"<p class='final'>Final URL: {html.escape(item.get('final_url') or '')}</p>"
                if item.get("final_url")
                else ""
            )
            + (f"<ul class='artifacts'>{''.join(artifacts)}</ul>" if artifacts else "")
            + image
            + "</article>"
        )

    mode = "Dry run (nothing submitted)" if dry_run else "Live submission"
    summary = (
        f"<span class='chip'>{total} site{'s' if total != 1 else ''}</span>"
        f"<span class='chip ok'>{confirmed} confirmed</span>"
        + (f"<span class='chip info'>{ready} form-ready</span>" if ready else "")
        + (f"<span class='chip fail'>{failed} failed</span>" if failed else "")
        + f"<span class='chip'>{html.escape(mode)}</span>"
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ --ink:#15202b; --muted:#5f6f7e; --line:#dce3ea; --bg:#f2f5f8;
           --green:#0a7a2f; --green-bg:#e7f6ec; --red:#b3261e; --red-bg:#fdecea;
           --amber:#8a5a00; --amber-bg:#fff4d6; --blue:#0f62fe; --blue-bg:#e8f0ff; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink);
         font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif; }}
  header {{ background:#101820; color:#fff; padding:22px 28px; }}
  header h1 {{ margin:0; letter-spacing:3px; font-size:22px; }}
  header p {{ margin:4px 0 0; color:#9fb0c0; font-size:13px; }}
  main {{ max-width:1100px; margin:24px auto; padding:0 20px 50px; }}
  .summary {{ display:flex; gap:8px; flex-wrap:wrap; margin-bottom:18px; }}
  .chip {{ background:#fff; border:1px solid var(--line); border-radius:999px;
           padding:4px 12px; font-size:12.5px; font-weight:650; }}
  .chip.ok {{ background:var(--green-bg); color:var(--green); border-color:transparent; }}
  .chip.fail {{ background:var(--red-bg); color:var(--red); border-color:transparent; }}
  .chip.info {{ background:var(--blue-bg); color:var(--blue); border-color:transparent; }}
  table {{ width:100%; border-collapse:collapse; background:#fff; border-radius:10px;
           overflow:hidden; font-size:13px; margin-bottom:24px; }}
  th,td {{ text-align:left; padding:9px 12px; border-bottom:1px solid var(--line); vertical-align:top; }}
  th {{ background:#f7f9fb; color:var(--muted); font-size:11.5px; text-transform:uppercase; letter-spacing:.6px; }}
  td.url {{ font-family:ui-monospace,Menlo,Consolas,monospace; font-size:12px; word-break:break-all; }}
  .card {{ background:#fff; border:1px solid var(--line); border-left:5px solid var(--muted);
           border-radius:10px; padding:16px 18px; margin-bottom:14px; }}
  .card.ok {{ border-left-color:var(--green); }}
  .card.info {{ border-left-color:var(--blue); }}
  .card.warn {{ border-left-color:#c98a00; }}
  .card.fail {{ border-left-color:var(--red); }}
  .card-head {{ display:flex; gap:10px; align-items:center; flex-wrap:wrap; }}
  .site {{ font-weight:700; }}
  .dur {{ margin-left:auto; color:var(--muted); font:12px ui-monospace,Menlo,monospace; }}
  .pill {{ font-size:10.5px; font-weight:800; letter-spacing:.5px; padding:3px 8px;
           border-radius:5px; background:#eef2f6; text-transform:uppercase; }}
  .pill.ok {{ background:var(--green-bg); color:var(--green); }}
  .pill.info {{ background:var(--blue-bg); color:var(--blue); }}
  .pill.warn {{ background:var(--amber-bg); color:var(--amber); }}
  .pill.fail {{ background:var(--red-bg); color:var(--red); }}
  .help {{ color:var(--muted); font-size:13px; margin:8px 0 0; }}
  .evidence {{ color:var(--green); font-size:13px; margin:6px 0 0; }}
  .error {{ color:var(--red); font-size:13px; margin:6px 0 0; }}
  .final {{ color:var(--muted); font:11.5px ui-monospace,Menlo,monospace; word-break:break-all; }}
  .stages {{ margin:10px 0 0; padding-left:18px; font-size:12.5px; color:var(--muted); }}
  .stages li {{ margin:3px 0; }}
  .stages li.ok b {{ color:var(--green); }}
  .stages li.bad b {{ color:var(--red); }}
  .artifacts {{ margin:8px 0 0; padding-left:18px; font-size:11.5px; color:var(--muted); }}
  code {{ font-family:ui-monospace,Menlo,Consolas,monospace; font-size:11px; }}
  .shot {{ margin-top:12px; max-width:100%; border:1px solid var(--line); border-radius:6px; }}
  footer {{ color:var(--muted); font-size:12px; text-align:center; margin-top:26px; }}
  @media print {{ body {{ background:#fff; }} .card {{ break-inside:avoid; }} }}
</style></head>
<body>
<header><h1>LOTWALK</h1><p>Dealership lead-capture smoke test report</p></header>
<main>
  <div class="summary">{summary}</div>
  <table>
    <thead><tr><th>#</th><th>Homepage</th><th>Status</th><th>Time</th><th>Evidence / error</th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table>
  {''.join(cards)}
  <footer>Generated {html.escape(generated)} · LOTWALK 1.0 · deterministic, zero LLM calls</footer>
</main></body></html>"""
