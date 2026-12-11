"""Locate, fill and submit the vehicle inquiry form."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date

from playwright.sync_api import Frame, Page

from .browser import (
    dismiss_overlays,
    frame_texts,
    settle,
)
from .config import Config
from .heuristics import (
    classify_field,
    find_confirmation,
    find_error,
    looks_like_captcha,
    looks_like_thank_you_url,
    norm,
    score_submit_button,
)
from .models import CAPTCHA, DRY_RUN, NO_FORM, SUBMIT_FAILED, SUCCESS

log = logging.getLogger("lotwalk")

_FIELD_SELECTOR = "input, textarea, select"
_BUTTON_SELECTOR = (
    "button, input[type=submit], input[type=button], [role=button], a[href='#'], a:not([href])"
)


def _field_locator(frame: Frame, index: int):
    """Locate a scanned field by its stable marker, not its DOM position."""
    return frame.locator(f'[data-di-field="{index}"]')


def _button_locator(frame: Frame, index: int):
    return frame.locator(f'[data-di-btn="{index}"]')

_FIELD_JS = """
() => {
  const roots = [];
  const walk = (root) => {
    roots.push(root);
    root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) walk(el.shadowRoot); });
  };
  walk(document);
  roots.forEach((root) =>
    root.querySelectorAll('[data-di-field]').forEach((el) => el.removeAttribute('data-di-field'))
  );
  const elements = [];
  const forms = [];
  roots.forEach((root) => {
    root.querySelectorAll('input, textarea, select').forEach((el) => elements.push(el));
    root.querySelectorAll('form').forEach((form) => forms.push(form));
  });
  return elements.map((el, i) => {
  const root = el.getRootNode();
  const labelEl = el.closest('label') ||
    (el.id && root.querySelector ? root.querySelector(`label[for="${CSS.escape(el.id)}"]`) : null);
  const rect = el.getBoundingClientRect();
  const style = window.getComputedStyle(el);
  const form = el.form;
  el.setAttribute('data-di-field', String(i));
  return {
    index: i,
    tag: el.tagName.toLowerCase(),
    type: (el.getAttribute('type') || '').toLowerCase(),
    name: el.getAttribute('name') || '',
    id: el.id || '',
    placeholder: el.getAttribute('placeholder') || '',
    aria: el.getAttribute('aria-label') || '',
    label: (labelEl ? (labelEl.innerText || '') : '').replace(/\\s+/g, ' ').trim().slice(0, 160),
    required: !!el.required || el.getAttribute('aria-required') === 'true',
    disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
    visible: !!(rect.width && rect.height) && style.visibility !== 'hidden' && style.display !== 'none',
    value: el.value || '',
    formIndex: form ? forms.indexOf(form) : -1,
    options: el.tagName === 'SELECT'
      ? Array.from(el.options).map(o => ({value: o.value, text: (o.text || '').trim()}))
      : []
  };
});
}
"""

_BUTTON_JS = """
() => {
  const roots = [];
  const walk = (root) => {
    roots.push(root);
    root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) walk(el.shadowRoot); });
  };
  walk(document);
  roots.forEach((root) =>
    root.querySelectorAll('[data-di-btn]').forEach((el) => el.removeAttribute('data-di-btn'))
  );
  const elements = [];
  const forms = [];
  roots.forEach((root) => {
    root.querySelectorAll("button, input[type=submit], input[type=button], [role=button], a[href='#'], a:not([href])")
      .forEach((el) => elements.push(el));
    root.querySelectorAll('form').forEach((form) => forms.push(form));
  });
  return elements.map((el, i) => {
  const rect = el.getBoundingClientRect();
  const style = window.getComputedStyle(el);
  const form = el.form || el.closest('form');
  el.setAttribute('data-di-btn', String(i));
  return {
    index: i,
    text: (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 120),
    value: el.getAttribute('value') || '',
    aria: (el.getAttribute('aria-label') || '').trim().slice(0, 120),
    type: (el.getAttribute('type') || '').toLowerCase(),
    disabled: !!el.disabled,
    visible: !!(rect.width && rect.height) && style.visibility !== 'hidden' && style.display !== 'none',
    formIndex: form ? forms.indexOf(form) : -1
  };
});
}
"""

_TRIGGER_PATTERNS = [
    r"get\s+e-?price",
    r"(?:check|confirm)\s+availability",
    r"i'?m\s+interested",
    r"\binterested\b",
    r"request\s+(?:info|information|a\s+quote|more)",
    r"get\s+(?:info|information|today'?s\s+price|more\s+info)",
    r"ask\s+(?:a\s+question|about)",
    r"start\s+(?:your\s+)?purchase",
    r"contact\s+us",
    r"(?:schedule\s+(?:a\s+)?)?test\s+drive",
    r"send\s+(?:us\s+)?(?:a\s+)?message",
]

_ANALYTICS_HOSTS = (
    "google-analytics",
    "googletagmanager",
    "doubleclick",
    "facebook",
    "hotjar",
    "segment",
    "mixpanel",
    "clarity.ms",
    "bing.com",
    "tiktok",
    "cloudflareinsights",
)


@dataclass
class Field:
    frame: Frame
    index: int
    tag: str
    type: str
    name: str
    id: str
    placeholder: str
    aria: str
    label: str
    required: bool
    disabled: bool
    visible: bool
    value: str
    form_index: int
    options: list[dict] = field(default_factory=list)
    kind: str | None = None


@dataclass
class Button:
    frame: Frame
    index: int
    text: str
    value: str
    aria: str
    type: str
    disabled: bool
    visible: bool
    form_index: int


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def discover_fields(page: Page) -> list[Field]:
    result: list[Field] = []
    for frame in page.frames:
        try:
            rows = frame.evaluate(_FIELD_JS)
        except Exception:
            continue
        for row in rows:
            kind = classify_field(
                row["tag"],
                row["type"],
                row["name"],
                row["id"],
                row["placeholder"],
                row["aria"],
                row["label"],
            )
            if kind is None and row["type"] in {"checkbox", "radio"}:
                hay = norm(f"{row['name']} {row['id']} {row['label']} {row['aria']}")
                if row["required"] or re.search(r"consent|agree|contact|privacy|terms|sms|opt", hay):
                    kind = "consent"
            result.append(
                Field(
                    frame=frame,
                    index=row["index"],
                    tag=row["tag"],
                    type=row["type"],
                    name=row["name"],
                    id=row["id"],
                    placeholder=row["placeholder"],
                    aria=row["aria"],
                    label=row["label"],
                    required=row["required"],
                    disabled=row["disabled"],
                    visible=row["visible"],
                    value=row["value"],
                    form_index=row["formIndex"],
                    options=row.get("options") or [],
                    kind=kind,
                )
            )
    return result


def _choose_form(fields: list[Field]) -> list[Field]:
    """Pick the field group that most looks like a lead form."""
    groups: dict[tuple[int, int], list[Field]] = {}
    for item in fields:
        if not item.visible or item.disabled:
            continue
        key = (id(item.frame), item.form_index)
        groups.setdefault(key, []).append(item)

    best: list[Field] | None = None
    best_score = -1
    for group in groups.values():
        kinds = {item.kind for item in group}
        score = 0
        if "email" in kinds:
            score += 8
        if "phone" in kinds:
            score += 2
        if kinds & {"first_name", "last_name", "full_name"}:
            score += 2
        if "message" in kinds:
            score += 1
        if any(item.required for item in group):
            score += 1
        if score > best_score:
            best_score = score
            best = group
    return best or []


def _has_email(fields: list[Field]) -> bool:
    return any(item.visible and item.kind == "email" for item in fields)


def _wait_for_email_fields(page: Page, timeout_s: float = 8.0) -> list[Field]:
    """Poll briefly: lead modals often animate in or load asynchronously."""
    deadline = time.time() + timeout_s
    fields = discover_fields(page)
    while not _has_email(fields) and time.time() < deadline:
        page.wait_for_timeout(500)
        fields = discover_fields(page)
    return fields


# ---------------------------------------------------------------------------
# Triggers
# ---------------------------------------------------------------------------

def _buttons(page: Page) -> list[Button]:
    result: list[Button] = []
    for frame in page.frames:
        try:
            rows = frame.evaluate(_BUTTON_JS)
        except Exception:
            continue
        for row in rows:
            result.append(
                Button(
                    frame=frame,
                    index=row["index"],
                    text=row["text"],
                    value=row["value"],
                    aria=row["aria"],
                    type=row["type"],
                    disabled=row["disabled"],
                    visible=row["visible"],
                    form_index=row["formIndex"],
                )
            )
    return result


def _find_trigger(page: Page) -> Button | None:
    best: tuple[int, Button] | None = None
    for button in _buttons(page):
        if not button.visible or button.disabled:
            continue
        hay = norm(f"{button.text} {button.value} {button.aria}")
        if re.search(r"cancel|close|search|menu|login|sign in", hay):
            continue
        if re.search(r"\d{3}[-.\s]\d{3}[-.\s]\d{4}|\bcall\b", hay):
            continue
        for rank, pattern in enumerate(_TRIGGER_PATTERNS):
            if re.search(pattern, hay):
                score = 20 - rank
                if best is None or score > best[0]:
                    best = (score, button)
                break
    return best[1] if best else None


def _click_button(button: Button, page: Page) -> None:
    locator = _button_locator(button.frame, button.index)
    try:
        locator.scroll_into_view_if_needed(timeout=3000)
        locator.click(timeout=5000)
    except Exception as exc:  # noqa: BLE001
        log.debug("button click failed (%s); dispatching event", exc)
        try:
            locator.dispatch_event("click")
        except Exception:
            pass


def _click_descendant(button: Button, page: Page) -> bool:
    """Retry a click on the innermost text element.

    Some dealer sites attach their handler to a <span> inside a large <a>
    rather than to the anchor itself, so a centre-of-anchor click does nothing.
    """
    locator = _button_locator(button.frame, button.index)
    for selector in ("span", "strong", "b", "p", "div"):
        try:
            child = locator.locator(selector).last
            if child.count():
                child.click(timeout=4000)
                return True
        except Exception:
            continue
    return False


def _advance_step(page: Page, cfg: Config) -> bool:
    """Click through an intermediate CTA step (e.g. choose option -> Continue)."""
    buttons = [
        button
        for button in _buttons(page)
        if button.visible
        and not button.disabled
        and re.search(r"continue|next|proceed|get started|start", norm(f"{button.text} {button.value} {button.aria}"))
    ]
    if not buttons:
        return False

    # The step may require some fields before Continue becomes usable.
    step_fields = _choose_form(discover_fields(page))

    # Multi-step lead flows often ask a radio question first.
    radios = [item for item in step_fields if item.type == "radio" and item.visible]
    if radios:
        chosen = None
        for item in radios:
            try:
                locator = _field_locator(item.frame, item.index)
                nearby = locator.evaluate(
                    "el => ((el.closest('label') || el.parentElement || {}).innerText || '').trim()"
                )
            except Exception:
                nearby = ""
            score = 3 if re.search(r"availability|contact|price|information|interested", nearby, re.I) else 0
            if chosen is None or score > chosen[0]:
                chosen = (score, item)
        if chosen:
            try:
                locator = _field_locator(chosen[1].frame, chosen[1].index)
                if not locator.is_checked():
                    locator.check(timeout=3000)
            except Exception:
                pass

    fill_required_leftovers(step_fields, cfg)

    log.info("advancing intermediate step via %r", (buttons[0].text or buttons[0].aria)[:60])
    _click_button(buttons[0], page)
    page.wait_for_timeout(1200)
    settle(page)
    dismiss_overlays(page, escape=False)
    return True


# ---------------------------------------------------------------------------
# Filling
# ---------------------------------------------------------------------------

def _fill_text(frame: Frame, index: int, value: str) -> bool:
    try:
        locator = _field_locator(frame, index)
        locator.scroll_into_view_if_needed(timeout=2000)
        locator.fill(value, timeout=3000)
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("fill failed at index %s: %s", index, exc)
        return False


def _select_option(item: Field, cfg: Config) -> bool:
    try:
        locator = _field_locator(item.frame, item.index)
        options = [(o.get("value", ""), o.get("text", "")) for o in item.options]
        choice = None
        if item.kind == "state":
            for value, text in options:
                if re.search(r"illinois|\bIL\b", f"{value} {text}", re.I):
                    choice = value
                    break
        if choice is None:
            for value, text in options:
                if value and not re.search(r"select|choose|please", text, re.I):
                    choice = value
                    break
        if choice is None:
            return False
        locator.select_option(choice, timeout=3000)
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("select failed: %s", exc)
        return False


def _value_for(kind: str, cfg: Config) -> str:
    return {
        "email": cfg.email,
        "phone": cfg.phone,
        "first_name": cfg.first_name,
        "last_name": cfg.last_name,
        "full_name": cfg.full_name,
        "zip": cfg.zip_code,
        "address": cfg.address,
        "city": cfg.city,
        "message": cfg.message,
    }.get(kind, "")


def fill_inquiry_fields(fields: list[Field], cfg: Config) -> list[str]:
    filled: list[str] = []
    used: set[str] = set()
    for item in fields:
        if item.kind in {"email", "phone", "first_name", "last_name", "full_name", "zip", "address", "city", "message", "state"}:
            if item.kind in used and item.kind != "message":
                continue
            if item.tag == "select":
                if _select_option(item, cfg):
                    filled.append(item.kind)
                    used.add(item.kind)
                continue
            value = _value_for(item.kind, cfg)
            if value and _fill_text(item.frame, item.index, value):
                filled.append(item.kind)
                used.add(item.kind)
    # Consent checkboxes (required or explicitly consent-related).
    for item in fields:
        if item.kind != "consent" or not item.visible or item.disabled:
            continue
        try:
            locator = _field_locator(item.frame, item.index)
            if not locator.is_checked():
                locator.check(timeout=3000)
                filled.append("consent")
        except Exception:
            continue
    return filled


def fill_required_leftovers(fields: list[Field], cfg: Config) -> None:
    """Second pass: satisfy required controls we did not classify."""
    for item in fields:
        if not item.visible or item.disabled or not item.required:
            continue
        try:
            locator = _field_locator(item.frame, item.index)
            if item.tag == "select":
                if not item.value:
                    _select_option(item, cfg)
            elif item.type in {"checkbox", "radio"}:
                if not locator.is_checked():
                    locator.check(timeout=2000)
            elif item.type == "number":
                if not item.value:
                    _fill_text(item.frame, item.index, "1")
            elif item.type == "date":
                if not item.value:
                    _fill_text(item.frame, item.index, date.today().isoformat())
            elif item.type == "time":
                if not item.value:
                    _fill_text(item.frame, item.index, "10:00")
            elif item.type not in {"hidden", "submit", "button", "file"} and not item.value:
                _fill_text(item.frame, item.index, "Test")
        except Exception:
            continue


# ---------------------------------------------------------------------------
# Submit + confirmation
# ---------------------------------------------------------------------------

def _find_submit(page: Page, preferred_frame: Frame, preferred_form: int) -> Button | None:
    best: tuple[int, Button] | None = None
    for button in _buttons(page):
        if not button.visible or button.disabled:
            continue
        in_form = button.form_index == preferred_form and button.form_index >= 0
        score = score_submit_button(
            button.text, button.value, button.aria, button.type, in_form
        )
        if button.frame is preferred_frame:
            score += 3
        if score >= 5 and (best is None or score > best[0]):
            best = (score, button)
    return best[1] if best else None


def _new_match(current: dict[str, str], baseline: dict[str, str], matcher) -> str | None:
    for key, text in current.items():
        found = matcher(text)
        if not found:
            continue
        base = baseline.get(key, "")
        if found not in base:
            return found
    return None


def _wait_for_outcome(
    page: Page,
    baseline: dict[str, str],
    posts: list[tuple[str, int]],
    captcha_before: bool,
    timeout_s: int = 20,
) -> tuple[str, str, str]:
    start_url = page.url
    deadline = time.time() + timeout_s
    last_error = ""
    error_seen_at = 0.0
    while time.time() < deadline:
        try:
            page.wait_for_timeout(500)
        except Exception:
            break

        try:
            if page.url != start_url and looks_like_thank_you_url(page.url):
                return SUCCESS, f"thank-you URL: {page.url}", ""
        except Exception:
            pass

        current = frame_texts(page)
        confirmation = _new_match(current, baseline, find_confirmation)
        if confirmation:
            return SUCCESS, f"confirmation text: {confirmation!r}", ""

        error = _new_match(current, baseline, find_error)
        if error:
            last_error = error
            if re.search(r"captcha|not a robot|verify you are human", error, re.I):
                return CAPTCHA, "", f"captcha error: {error}"
            if not error_seen_at:
                error_seen_at = time.time()

        try:
            frame_urls = [frame.url for frame in page.frames]
        except Exception:
            frame_urls = []
        if not captcha_before and looks_like_captcha(" ".join(current.values()), frame_urls):
            return CAPTCHA, "", "captcha challenge appeared after submit"

        if error:
            # Give the page a moment in case the error is transient, but keep
            # polling for a confirmation that replaces it.
            if error_seen_at and time.time() - error_seen_at > 4:
                break
            continue

    good_posts = [(url, status) for url, status in posts if status < 400]
    if last_error:
        if re.search(r"captcha|not a robot|verify you are human", last_error, re.I):
            return CAPTCHA, "", f"captcha error: {last_error}"
        return SUBMIT_FAILED, "", f"form error: {last_error}"
    if good_posts:
        remaining = _choose_form(discover_fields(page))
        if not _has_email(remaining):
            return SUCCESS, f"HTTP POST succeeded ({good_posts[0][1]}) and form is gone", ""
    return SUBMIT_FAILED, "", "no confirmation detected after submit"


def submit_inquiry(
    page: Page, cfg: Config, prepare_only: bool = False
) -> tuple[Page, str, str, str]:
    """Returns (page, status, evidence, error)."""
    dismiss_overlays(page)
    fields = discover_fields(page)

    steps = 0
    seen_triggers: set[tuple[str, int, str]] = set()
    while not _has_email(fields) and steps < 6:
        trigger = _find_trigger(page)
        if trigger:
            signature = (trigger.text, trigger.index, trigger.aria)
            if signature in seen_triggers:
                trigger = None
            else:
                seen_triggers.add(signature)
                log.info("opening inquiry form via %r", trigger.text[:60])
                before_pages = len(page.context.pages)
                _click_button(trigger, page)
                page.wait_for_timeout(600)
                # Some CTAs open the form in a new tab/window.
                if len(page.context.pages) > before_pages:
                    page = page.context.pages[-1]
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=cfg.nav_timeout_ms)
                    except Exception:
                        pass
                    settle(page)
                    dismiss_overlays(page, escape=False)
                fields = _wait_for_email_fields(page, 5)
                if not _has_email(fields):
                    log.debug("retrying trigger click on inner text element")
                    if _click_descendant(trigger, page):
                        fields = _wait_for_email_fields(page, 5)
                if not _has_email(fields):
                    dismiss_overlays(page, escape=False)
                steps += 1
                continue
        if not _advance_step(page, cfg):
            break
        fields = _wait_for_email_fields(page)
        steps += 1

    form_fields = _choose_form(fields)
    if not _has_email(form_fields):
        return page, NO_FORM, "", "no inquiry form with an email field found"

    filled = fill_inquiry_fields(form_fields, cfg)
    log.info("filled fields: %s", ", ".join(filled) or "none")
    if "email" not in filled:
        return page, NO_FORM, "", "email field could not be filled"

    # Satisfy required controls we did not classify (fresh scan, so already
    # filled values are not overwritten with generic ones).
    fill_required_leftovers(_choose_form(discover_fields(page)), cfg)

    if prepare_only:
        return page, DRY_RUN, f"form ready, filled: {', '.join(filled)}", ""

    preferred_frame = form_fields[0].frame
    preferred_form = form_fields[0].form_index
    submit = _find_submit(page, preferred_frame, preferred_form)
    if not submit:
        return page, NO_FORM, "", "no submit button found"

    posts: list[tuple[str, int]] = []

    def on_response(response):
        try:
            if response.request.method.upper() not in {"POST", "PUT", "PATCH"}:
                return
            if any(host in response.url for host in _ANALYTICS_HOSTS):
                return
            posts.append((response.url, response.status))
        except Exception:
            pass

    page.on("response", on_response)
    baseline = frame_texts(page)
    captcha_before = looks_like_captcha(
        " ".join(baseline.values()), [frame.url for frame in page.frames]
    )
    log.info("submitting via %r", (submit.text or submit.value or submit.aria)[:60])
    _click_button(submit, page)

    # A submit may open a thank-you page in a new tab.
    try:
        page.wait_for_timeout(800)
        pages = page.context.pages
        if len(pages) > 1 and pages[-1] is not page:
            page = pages[-1]
            try:
                page.wait_for_load_state("domcontentloaded", timeout=cfg.nav_timeout_ms)
            except Exception:
                pass
    except Exception:
        pass

    status, evidence, error = _wait_for_outcome(page, baseline, posts, captcha_before)

    # One retry when the site complained about missing/invalid inputs.
    if status == SUBMIT_FAILED and re.search(
        r"required|please (?:complete|fill|enter)|invalid", error, re.I
    ):
        log.info("retrying after validation error: %s", error)
        dismiss_overlays(page, escape=False)
        retry_fields = _choose_form(discover_fields(page))
        fill_inquiry_fields(retry_fields, cfg)
        fill_required_leftovers(retry_fields, cfg)
        if "email" in filled and cfg.email:
            # Some sites validate the email domain; try a plain variant.
            for item in retry_fields:
                if item.kind == "email" and item.value != cfg.email:
                    _fill_text(item.frame, item.index, cfg.email)
        retry_submit = _find_submit(page, preferred_frame, preferred_form)
        if retry_submit:
            baseline = frame_texts(page)
            posts.clear()
            _click_button(retry_submit, page)
            status, evidence, error = _wait_for_outcome(
                page,
                baseline,
                posts,
                looks_like_captcha(" ".join(baseline.values()), [frame.url for frame in page.frames]),
            )

    try:
        page.remove_listener("response", on_response)
    except Exception:
        pass
    return page, status, evidence, error
