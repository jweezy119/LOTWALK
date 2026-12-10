# LOTWALK

[![CI](https://github.com/jweezy119/LOTWALK/actions/workflows/ci.yml/badge.svg)](https://github.com/jweezy119/LOTWALK/actions/workflows/ci.yml)

Given a dealership homepage URL, this command-line tool:

1. finds and opens the **new vehicle inventory** page,
2. picks a vehicle and opens its **details page**,
3. fills the **inquiry form** with test contact information (customer name
   `Test Lead`),
4. submits it and reports whether the site **confirmed** the submission.

It is a deterministic Playwright script. **It makes zero LLM calls** and does not
contain any dealership-specific URLs or selectors.

For a BDC team, a broken inquiry form is a silent lost lead. LOTWALK works as a
lead-capture smoke test: point it at a store's homepage, submit a clearly
marked test lead, and get a pass/fail with evidence - inventory reached, form
found, submission confirmed.

## Requirements

- Python 3.10+
- [Playwright](https://playwright.dev/python/) with Chromium

## Setup

```bash
git clone <repo-url>
cd LOTWALK
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium          # add --with-deps on a bare Linux box
```

## Run

```bash
# One or more homepages
lotwalk https://www.example-dealer.com

# A file with one URL per line
lotwalk --file urls.txt

# Machine-readable results + screenshots of failures
lotwalk --file urls.txt --json results.json

# Open the browser, and only find/fill the form (do not submit)
lotwalk --headed --dry-run https://www.example-dealer.com
```

`--dry-run` stops before the submit click and reports whether a fillable
inquiry form was found. It is the safe way to try the tool on real sites.

## Web UI (optional)

```bash
pip install -e ".[ui]"
lotwalk-web                 # http://127.0.0.1:8000
```

Paste one or more dealership URLs, optionally tick **Dry run**, and watch the
job's log and per-URL result cards update live. Jobs run one at a time in the
background; the page polls for progress. Use `--host`/`--port` to change where
it listens.

**Try demo** starts three built-in mock dealerships (including a shadow-DOM
site) and runs them end to end, so the product can be shown without network
access or real dealerships. The UI also has lead-detail fields, live per-URL
progress, a JSON download for each run, and an optional **CRM webhook** field.

Runs are stored in SQLite (`lotwalk.db` by default, override with
`LOTWALK_DB`). The sidebar shows recent runs and lifetime confirmation stats;
click a past run to reload its results. An optional **CRM webhook** field sends
confirmed leads to a URL when the run finishes.

The UI is a small local FastAPI app (`lotwalk/web.py` plus
`lotwalk/web/index.html`). It cannot be hosted on GitHub Pages: the automation
needs Python and a headless browser on the server, and Pages only serves static
files. The UI is meant to run on localhost (or any machine that can run the
CLI).

## CRM webhook

`--webhook URL` (or the UI field) POSTs each **confirmed** lead as JSON to a CRM
or BDC intake endpoint. Unconfirmed runs are not sent. The payload contains the
customer, dealership, vehicle URL, status, confirmation evidence and duration;
set `LOTWALK_WEBHOOK_TOKEN` to add a bearer token. See
[docs/DESIGN.md](docs/DESIGN.md) for the payload and SQLite schema.

## Docker

```bash
docker build -t lotwalk .
docker run --rm -p 8000:8000 -v lotwalk-data:/data lotwalk
# http://127.0.0.1:8000
```

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--file` | – | text file of URLs, one per line (`#` comments allowed) |
| `--json PATH` | – | write full per-URL results as JSON |
| `--headed` | headless | show the browser window |
| `--dry-run` | off | locate and fill the form, but do not submit |
| `--timeout SECONDS` | 45 | per-action timeout |
| `--retries N` | 1 | retry a URL if it fails before the inquiry stage |
| `--no-block-ads` | off | load ads/trackers instead of blocking them |
| `--screenshot-dir DIR` | `runs` | failure screenshots / optional HTML |
| `--keep-html` | off | save the page HTML when a URL fails |
| `--email`, `--phone`, `--name` | test values | override the test lead data |
| `--webhook URL` | – | POST confirmed leads as JSON to a CRM webhook |
| `--quiet` | off | suppress progress logging |

Test lead defaults: `Test Lead`, `testlead@example.com`, `3125550100`,
ZIP `60601`, state `IL`.

### Exit codes and statuses

`0` when every URL succeeded (or every URL was form-ready in `--dry-run`),
`1` otherwise, `2` for bad usage.

Final statuses: `SUCCESS`, `DRY_RUN`, `NO_INVENTORY_LINK`, `NO_VEHICLE`,
`NO_INQUIRY_FORM`, `SUBMIT_FAILED`, `CAPTCHA_BLOCKED`, `NAVIGATION_ERROR`.

## How it works

No site-specific configuration. Each stage is a scored, multi-signal search:

1. **Homepage → inventory.** All anchors are scored on link text, ARIA label,
   href patterns (`new-inventory`, `new-vehicles`, `condition=new`, …), whether
   they sit in navigation, and negative words (`used`, `pre-owned`, `service`,
   `finance`, …). The best candidate is followed; the tool verifies it really is
   an inventory page before accepting it. A generic "Inventory" link is followed
   and its "New" tab selected if necessary. Only if nothing works does it try
   generic path patterns (`/new-inventory`, `/new-vehicles`, …).
2. **Inventory → vehicle.** Vehicle links are scored on href patterns
   (`/vehicle/`, `/vdp`, `vin=`, `stock=`, a VIN in the URL), text
   (`View Details`, `Check Availability`, …) and card context. JSON-LD vehicle
   URLs are used as a fallback. If a candidate turns out to be a model listing,
   the tool descends one level into it.
3. **Vehicle → form.** The tool first looks for an inline form with an email
   field, then clicks the most relevant CTA (`Get E-Price`,
   `Check Availability`, `I'm Interested`, `Contact Us`, …), including
   multi-step flows ("choose an option → Continue"). It searches every frame,
   so third-party iframe lead forms are supported. Fields are classified by
   type, name, id, placeholder, ARIA label and `<label>` text.
4. **Submit → confirmation.** A success is reported only when the tool observes
   a confirmation: new confirmation text ("thank you", "we received your
   request", …), a thank-you URL, or an HTTP POST 2xx after which the form is
   gone. A CAPTCHA challenge or validation error is reported as a failure, not
   as success.

Intermediate pages and modals are handled with cookie-banner dismissal,
new-tab adoption, retries, and stable element markers (scanned elements are
tagged with temporary attributes so clicks/fills don't race DOM mutations).

## Verification

### Unit tests (25)

```bash
python -m unittest discover -s tests -p "test_*.py"
```

Cover link scoring, field classification, confirmation/error/CAPTCHA
detection, same-site checks, submit-button scoring, and SQLite job/result
storage with aggregate stats.

### End-to-end against a local multi-variant dealership

```bash
python tests/mock_check.py
```

`lotwalk/demo_site.py` serves eight deliberately different fake dealerships:
server-rendered form → thank-you page; JS navigation + modal + toast; form in
an iframe; cookie banner + new-tab nav + generic inventory + New tab +
first/last name + state select + required consent; a CAPTCHA site; a site with
no inventory link; a hover-hidden inventory link; and a shadow-DOM inventory
card + inquiry form.

Result: **7/7 submissions confirmed** on the variants that are meant to work;
the CAPTCHA variant is correctly reported as `CAPTCHA_BLOCKED` (expected). The
same run posts confirmed leads to the mock CRM endpoint and asserts that the
webhook received exactly the confirmed submissions.

The web UI has its own end-to-end check (starts the mock dealer and uvicorn,
creates a job, runs the three-site demo, polls both to completion, then checks
history and stats):

```bash
python tests/web_check.py
```

The full suite also runs in GitHub Actions on every push
(`.github/workflows/ci.yml`).

### Real dealership homepages (dry run)

On 2026-12-10, the tool was run with `--dry-run` against live dealership sites
(no inquiries were sent). It reached a vehicle details page **and located a
fillable inquiry form** on 7 of 8 real dealership homepages:

| Homepage | Platform style encountered |
| --- | --- |
| `https://www.koons.com` | multi-step CTA flow (`I'm Interested` → option → Continue) |
| `https://www.kunescountry.com` | redirect to `shopkunes.com`, VIN URLs |
| `https://www.gurleyleep.com` | model listing → vehicle, modal form |
| `https://www.bommarito.com` | Dealer.com-style VDP, Bootstrap modal |
| `https://www.morries.com` | JSON-LD vehicle URL, no-href CTA anchor |
| `https://www.lafontaine.com` | redirect to `familydeal.com`, Dealer.com-style flow |
| `https://www.friendlyford.com` | Dealer.com-style VDP, test-drive lead form |
| `https://www.hawkauto.com` | Cloudflare bot challenge - correctly reported as `CAPTCHA_BLOCKED` |

Five other domains reached during the sweep were not real dealerships:
`serramonte.com`, `napletonford.com`, `shermanauto.com` and `ryanauto.com`
are parked/for-sale domains (correctly rejected), and `continentalautos.com`
redirected to an unrelated retail site (the run times out and reports
`NO_INVENTORY_LINK`).

Real sites were intentionally not submitted to: sending live leads to real
dealerships is a side effect we avoided. Full submit-and-confirm behaviour is
covered by the local mock variants (including a real HTTP POST and redirect).

## Known limitations

- **CAPTCHA / bot protection.** Visible reCAPTCHA/hCaptcha/Turnstile challenges
  are detected and reported, not solved. Some sites also return 403 to
  automated browsers; no attempt is made to bypass that.
- **Headless detection.** A realistic user agent and `navigator.webdriver`
  masking are used, but sophisticated anti-bot systems can still block.
- **Deep multi-step flows.** Up to four intermediate CTA steps are followed;
  longer wizards, login-required flows or credit-application steps are not.
- **Shadow DOM.** Open shadow roots are traversed; closed shadow roots are not.
- **Email validation.** Some dealers reject `example.com` or disposable
  domains. `--email` lets you supply a different test address.
- **Required custom fields.** Unknown required selects/inputs are filled with
  generic values on a retry; a site may still reject them.
- **Consent/marketing checkboxes.** Consent checkboxes are checked; marketing
  opt-ins are not deliberately selected.
- **Site changes.** Heuristics are resilient but not omniscient; dynamic pages
  can time out. Failures are reported with a screenshot for diagnosis.
- **Use responsibly.** Submitted inquiries are real messages to real
  dealerships. Use clearly-marked test data and only on sites where you are
  allowed to do so.

## Repository layout

```
lotwalk/
  cli.py          command-line interface and summary output
  runner.py       per-URL pipeline, error isolation, screenshots
  discovery.py    homepage -> new inventory -> vehicle details
  inquiry.py      form discovery, field filling, submit, confirmation
  heuristics.py   pure scoring/classification functions
  browser.py      Playwright helpers (navigation, overlays, anchors)
  webhook.py      optional CRM lead delivery
  store.py        SQLite run history and aggregate stats
  demo_site.py    eight-variant local dealership website + mock CRM endpoint
  web.py          optional FastAPI backend for the local web UI
  web/index.html  single-page frontend (no build step, no external deps)
  config.py       runtime configuration and test lead data
  models.py       result/status types
tests/
  mock_check.py   end-to-end verification against the mock site
  web_check.py    end-to-end verification of the web UI, history and stats
  test_heuristics.py
  test_store.py
docs/
  DESIGN.md       architecture, tradeoffs, verification and demo script
.github/workflows/
  ci.yml          unit + mock + web checks on every push
Dockerfile        optional container image for the UI
```
