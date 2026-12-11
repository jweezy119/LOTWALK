# LOTWALK design notes

This document explains the decisions behind the tool, how it was verified, and
where it would go next. The README covers setup and usage.

## Problem and constraints

Given only a dealership homepage URL, the tool must reach a new-vehicle
details page, submit a test inquiry, and report whether the site confirmed it.
Constraints that shaped the design:

- No hard-coded dealership, inventory or vehicle URLs.
- No manual steps after entering the homepage.
- The tool must not be an AI agent; zero LLM calls is preferred.
- Dealership sites vary wildly (different platforms, JS frameworks, iframes,
  modal forms, consent banners, bot protection), so partial failure is normal.

## Product framing

LOTWALK is a lead-capture smoke test for dealership websites. A BDC depends on
inquiry forms delivering leads; a broken form is invisible until a customer is
lost. LOTWALK walks the path a customer would, submits a clearly marked test
lead, and reports whether the store confirmed it. The CLI is the primary
interface; the local web UI exists so the result can be shown to non-technical
teammates, with a one-click demo that uses built-in mock dealerships.

## Pipeline

```
homepage
  -> discover new-inventory link      (scored anchors, generic fallback)
  -> discover vehicle details link    (scored anchors, JSON-LD, model-listing descent)
  -> discover and open inquiry form   (inline form, CTA, multi-step, iframe)
  -> fill test lead data
  -> submit
  -> observe confirmation             (text, URL, or POST + form gone)
```

Every stage returns `(page, ok, detail)`. A failure stops that URL only; the
batch continues and the result records which stage failed and why.

### Reliability mechanics

- Ad/tracker hosts and media requests are aborted: pages load faster and
  third-party scripts interfere less.
- A URL that fails before any inquiry attempt is retried once. Failures after
  a submit are never retried, to avoid duplicate leads.
- Scanned elements get temporary markers so clicks and fills survive DOM
  re-renders.
- Bot interstitials are waited out for up to 20 seconds (with one reload), then reported.
- Inventory cards that render late are waited for, and visible links are
  preferred over hidden footer/cross-sell links.
- Every failed URL keeps a screenshot, the page HTML, a Playwright trace and a
  console/network log, so a dealer-site failure can be diagnosed after the
  fact. `--report` (and the UI's report download) renders a self-contained
  HTML report with embedded screenshots.

### Link scoring

`lotwalk/heuristics.py` is pure, unit-testable code. An anchor's score is the
sum of independent signals:

- strong text (`new inventory`, `shop new`, `view details`, ...)
- strong href patterns (`/new-inventory`, `condition=new`, `/vdp`, `vin=`, ...)
- context (inside `nav` / a vehicle card)
- visibility
- penalties for `used`, `pre-owned`, `service`, `finance`, `trade`, `sort`, ...

The highest-scoring candidate is followed, then the destination is *verified*
before it is accepted (`looks_like_inventory`, `looks_like_vehicle`). A wrong
guess is discarded and the next candidate is tried. Generic URL patterns are
only a last resort when the site's own navigation offers nothing.

Vehicle URLs with a VIN are treated as strong evidence. If a candidate turns
out to be a model listing, the tool descends one level and looks for a specific
vehicle there.

### Forms

The form engine searches every frame, so third-party iframe lead forms work.
Fields are classified by type, name, id, placeholder, ARIA label and `<label>`
text. If no form is visible, the tool clicks the most relevant CTA
(`Get E-Price`, `Check Availability`, `I'm Interested`, `Contact Us`, ...),
including multi-step flows such as "choose an option -> Continue".

Scanned elements are tagged with temporary `data-di-*` attributes. Clicks and
fills target those markers instead of DOM positions, which avoids races on
pages that re-render continuously.

### Confirmation

A submission is only reported as successful when there is positive evidence:

1. new confirmation text (`thank you`, `we received your request`, ...), or
2. a thank-you / confirmation URL, or
3. an HTTP POST 2xx after which the inquiry form is gone.

Validation errors, CAPTCHA challenges and "no confirmation" are failures, not
successes. This matters: a form that silently rejects a lead must not count.

## Why not an LLM agent

- Lead capture needs repeatability and an audit trail; heuristic decisions can
  be explained and tested.
- An agent that hallucinates a click or a "success" is worse than a clear
  failure.
- Zero runtime LLM calls means no API cost, no latency, no data leaving the
  machine.
- AI was used to *build* the tool; the tool itself is deterministic.

## Web UI and persistence

`lotwalk/web.py` is an optional FastAPI app. Jobs run in a single background
worker (Playwright is heavy; serial execution keeps runs isolated), and the page
polls `/api/jobs/{id}` for progress. The UI supports lead-detail overrides,
live per-URL progress, a JSON download, run history and a one-click demo backed
by `lotwalk/demo_site.py`.

SQLite (`lotwalk/store.py`) keeps run history so the UI survives restarts:

```
jobs(id, status, dry_run, timeout, webhook, urls, log, error,
     created_at, started_at, finished_at)

results(id, job_id -> jobs.id, homepage, status, payload, created_at)
```

`/api/history` returns recent runs with success counts; `/api/stats` aggregates
results by status. Opening a historical run loads its stored results.

The metrics dashboard (`/admin`, `/api/metrics`) aggregates stored results:
outcome counts, stage funnel, per-site history, failure classes, a daily trend
and p50/p90 durations. It also emits deterministic insights (bot challenges,
the vehicle-stage bottleneck, sites that never confirm). This is the substrate
for adaptive hints: successful inventory URLs, vehicle URL patterns and form
triggers can be recorded per host and re-used as small scoring boosts on later
runs.

## CRM webhook

`--webhook URL` (or the UI field) POSTs confirmed leads as JSON:

```json
{
  "source": "LOTWALK",
  "event": "dealer_inquiry",
  "customer": {"name": "Test Lead", "email": "...", "phone": "...", "zip": "..."},
  "dealership": {"homepage": "...", "final_url": "..."},
  "vehicle": {"detail_url": "...", "detail": "..."},
  "status": "SUCCESS",
  "confirmed": true,
  "confirmation": "confirmation text: 'thank you...'",
  "duration_s": 12.3
}
```

Only confirmed submissions are sent; unconfirmed runs are marked `skipped` in
the result. `LOTWALK_WEBHOOK_TOKEN` adds a bearer token if the endpoint needs
one. The mock dealership exposes `/crm/leads` so the delivery path is tested
end to end.

## Verification

1. **Unit tests** (`tests/test_heuristics.py`, `tests/test_store.py`,
   `tests/test_report.py`): scoring, field classification,
   confirmation/error/CAPTCHA detection, SQLite CRUD and dashboard metrics,
   HTML report generation.
2. **Mock dealership** (`lotwalk/demo_site.py`): nine deliberately different
   sites - plain POST form, JS modal + toast, iframe form, cookie banner +
   generic inventory + New tab + consent, CAPTCHA, no inventory link, hover-only
   inventory link, shadow-DOM card + form, and a bot-challenge page that clears
after a redirect. `tests/mock_check.py` asserts
   the right outcome for each and that the CRM webhook receives exactly the
   confirmed leads.
3. **Web UI** (`tests/web_check.py`): starts the mock dealer and uvicorn,
   creates a job over HTTP, polls it to completion, and checks history/stats.
4. **Real dealerships** (dry run): 8 of 11 live dealership homepages reached a
   vehicle and a fillable form on 2026-12-10; one was a Cloudflare bot
   challenge (`CAPTCHA_BLOCKED`) and two exposed no fillable form. No real
   inquiries were submitted. Per-site details are in `docs/SITE_MATRIX.md`.

## Known limitations and next steps

- Visible CAPTCHA / bot challenges are detected, not solved.
- Closed shadow roots are not traversed (open shadow DOM is supported).
- Flows longer than four intermediate steps are not followed.
- Some sites reject `example.com` addresses; `--email` overrides.
- Anti-bot systems may still block headless Chromium.

Next steps: a pluggable CAPTCHA provider, an optional
LLM fallback for truly novel forms (with the deterministic path first), CRM
adapters for specific vendors, and a hosted deployment with authentication.

## Five-minute interview demo

1. Show `README.md` and the repo layout (30s).
2. Run `lotwalk --dry-run https://www.koons.com` and narrate the stages (90s).
3. Run `python tests/mock_check.py` to show a real submit/confirmation and the
   CRM webhook (60s).
4. Open the web UI, run the local mock, show history and stats (60s).
5. Explain the scoring heuristics, confirmation rules, and known failures (60s).
