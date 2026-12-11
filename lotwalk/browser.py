"""Thin, defensive helpers around Playwright."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import (
    BrowserContext,
    Page,
)
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .config import Config
from .heuristics import same_site

log = logging.getLogger("lotwalk")

# ---------------------------------------------------------------------------
# Anchor collection
# ---------------------------------------------------------------------------

_ANCHOR_JS = """
() => {
  const roots = [];
  const walk = (root) => {
    roots.push(root);
    root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) walk(el.shadowRoot); });
  };
  walk(document);
  const anchors = [];
  roots.forEach((root) => root.querySelectorAll('a[href]').forEach((a) => anchors.push(a)));
  return anchors.map((a, i) => {
    const rect = a.getBoundingClientRect();
    const style = window.getComputedStyle(a);
    const img = a.querySelector('img');
    return {
      index: i,
      href: a.href || '',
      raw: a.getAttribute('href') || '',
      text: (a.innerText || a.textContent || (img ? img.alt : '') || '')
        .replace(/\\s+/g, ' ').trim().slice(0, 200),
      aria: (a.getAttribute('aria-label') || a.getAttribute('title') || '').trim().slice(0, 200),
      inNav: !!a.closest('nav, header, [role=navigation], [role=banner], [class*=menu], [class*=nav]'),
      inCard: !!a.closest('[class*=vehicle], [class*=card], [class*=listing], article, [class*=result]'),
      visible: !!(rect.width && rect.height) && style.visibility !== 'hidden' && style.display !== 'none'
    };
  });
}
"""


@dataclass
class Anchor:
    index: int
    href: str
    raw_href: str
    text: str
    aria: str
    in_nav: bool
    in_card: bool
    visible: bool


def collect_anchors(page: Page) -> list[Anchor]:
    try:
        rows = page.evaluate(_ANCHOR_JS)
    except Exception:  # page navigating / detached
        return []
    anchors = []
    for row in rows:
        anchors.append(
            Anchor(
                index=row["index"],
                href=row.get("href") or "",
                raw_href=row.get("raw") or "",
                text=row.get("text") or "",
                aria=row.get("aria") or "",
                in_nav=bool(row.get("inNav")),
                in_card=bool(row.get("inCard")),
                visible=bool(row.get("visible")),
            )
        )
    return anchors


def anchor_locator(page: Page, anchor: Anchor):
    return page.locator("a[href]").nth(anchor.index)


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

def safe_goto(page: Page, url: str, cfg: Config, wait: str = "domcontentloaded") -> bool:
    """Navigate and swallow timeouts (some dealer sites never go idle)."""
    try:
        page.goto(url, wait_until=wait, timeout=cfg.nav_timeout_ms)
        settle(page)
        wait_for_challenge(page, cfg.challenge_wait_ms)
        return True
    except PlaywrightTimeout:
        log.debug("goto timeout: %s", url)
        return bool(page.url and page.url != "about:blank")
    except Exception as exc:  # noqa: BLE001 - navigation errors are expected
        log.debug("goto failed %s: %s", url, exc)
        return False


def wait_for_challenge(page: Page, timeout_ms: int = 20_000) -> bool:
    """If a bot interstitial is showing, give the browser time to clear it.

    This does not try to defeat the challenge; it waits for the normal browser
    flow, reloads once, and reports whether the page became usable.
    """
    if not is_bot_challenge(page):
        return True
    log.info("bot challenge detected; waiting up to %ds", timeout_ms // 1000)
    started = time.monotonic()
    deadline = started + timeout_ms / 1000
    reloaded = False
    while time.monotonic() < deadline:
        try:
            page.wait_for_timeout(1000)
            if not is_bot_challenge(page):
                settle(page)
                log.info("bot challenge cleared")
                return True
            if not reloaded and time.monotonic() - started >= timeout_ms / 2000:
                reloaded = True
                log.info("reloading challenge page once")
                try:
                    page.reload(
                        wait_until="domcontentloaded",
                        timeout=min(20_000, timeout_ms),
                    )
                except Exception:
                    pass
        except Exception:
            return False
    return False


def settle(page: Page, timeout_ms: int = 6000) -> None:
    """Best-effort wait for network quiet, then a short JS grace period."""
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except PlaywrightTimeout:
        pass
    except Exception:
        return
    try:
        page.wait_for_timeout(400)
    except Exception:
        pass


def activate_anchor(page: Page, anchor: Anchor, cfg: Config) -> Page:
    """Follow an anchor, handling real hrefs, JS links and new tabs."""
    raw = (anchor.raw_href or "").strip()
    real_href = raw and not raw.lower().startswith(("javascript:", "#", "mailto:", "tel:"))
    if real_href and anchor.href:
        target = anchor.href
        if not target.startswith(("http://", "https://")):
            target = urljoin(page.url, target)
        if same_site(page.url, target) or target.startswith(("http://", "https://")):
            if safe_goto(page, target, cfg):
                return page

    # JS-driven link: click it and adopt a popup if one opens.
    before = len(page.context.pages)
    try:
        locator = anchor_locator(page, anchor)
        locator.scroll_into_view_if_needed(timeout=3000)
        locator.click(timeout=5000)
    except Exception as exc:  # noqa: BLE001
        log.debug("anchor click failed (%s), retrying with dispatch", exc)
        try:
            anchor_locator(page, anchor).dispatch_event("click")
        except Exception:
            return page

    page.wait_for_timeout(800)
    pages = page.context.pages
    if len(pages) > before:
        new_page = pages[-1]
        try:
            new_page.wait_for_load_state("domcontentloaded", timeout=cfg.nav_timeout_ms)
            settle(new_page)
            wait_for_challenge(new_page, cfg.challenge_wait_ms)
        except Exception:
            pass
        log.debug("anchor opened new tab: %s", new_page.url)
        return new_page
    settle(page)
    wait_for_challenge(page, cfg.challenge_wait_ms)
    return page


# ---------------------------------------------------------------------------
# Overlays / consent banners
# ---------------------------------------------------------------------------

_CONSENT_SELECTORS = [
    "#onetrust-accept-btn-handler",
    "button#onetrust-accept-btn-handler",
    "#truste-consent-button",
    "button[aria-label*='Accept']",
    "button[aria-label*='accept']",
    "button:has-text('Accept All')",
    "button:has-text('Accept all')",
    "button:has-text('I Agree')",
    "button:has-text('Got it')",
    "button:has-text('Allow All')",
]

_CONSENT_JS = """
() => {
  const scope = 'button, [role=button], a';
  const re = /^(accept( all)?( cookies)?|i agree|agree( &| and)? continue|got it|allow all|ok(ay)?|close|dismiss|continue|no thanks)$/i;
  const containers = document.querySelectorAll(
    '[class*=cookie], [id*=cookie], [class*=consent], [id*=consent], ' +
    '[class*=privacy], [id*=privacy], [class*=gdpr], [id*=gdpr]'
  );
  for (const container of containers) {
    for (const el of container.querySelectorAll(scope)) {
      const text = (el.innerText || '').trim();
      const rect = el.getBoundingClientRect();
      if (re.test(text) && rect.width && rect.height) {
        el.click();
        return text;
      }
    }
  }
  return null;
}
"""


def dismiss_overlays(page: Page, escape: bool = True) -> None:
    """Close cookie banners and modals that would intercept clicks."""
    for selector in _CONSENT_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.count() and locator.is_visible(timeout=500):
                locator.click(timeout=2000)
                page.wait_for_timeout(300)
        except Exception:
            continue
    try:
        clicked = page.evaluate(_CONSENT_JS)
        if clicked:
            log.debug("dismissed overlay via %r", clicked)
            page.wait_for_timeout(300)
    except Exception:
        pass
    try:
        if escape:
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Page inspection
# ---------------------------------------------------------------------------

def visible_text(page: Page, limit: int = 20_000) -> str:
    try:
        return (page.inner_text("body", timeout=3000) or "")[:limit]
    except Exception:
        return ""


_DEEP_TEXT_JS = """
() => {
  if (!document.body) return '';
  const parts = [];
  const visit = (root) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      const el = node.parentElement;
      if (!el) continue;
      const style = getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      const text = (node.textContent || '').trim();
      if (text) parts.push(text);
    }
    root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) visit(el.shadowRoot); });
  };
  visit(document.body);
  return parts.join(' ');
}
"""


def frame_texts(page: Page) -> dict[str, str]:
    texts: dict[str, str] = {}
    for frame in page.frames:
        try:
            texts[frame.url or frame.name or "main"] = (
                frame.evaluate(_DEEP_TEXT_JS) or ""
            )[:20_000]
        except Exception:
            continue
    return texts


def page_title(page: Page) -> str:
    try:
        return page.title() or ""
    except Exception:
        return ""


def is_probably_404(page: Page) -> bool:
    title = page_title(page).lower()
    text = visible_text(page, 3000).lower()
    return bool(
        re.search(r"\b404\b|not found|page (?:cannot|can't) be found", title)
        or re.search(r"page not found|404 not found|we couldn't find that page", text)
    )


_PARKED_PATTERNS = [
    r"domain (?:may be|is) for sale",
    r"buy this domain",
    r"this domain (?:has expired|is parked)",
    r"is parked(?: free)?",
    r"courtesy of godaddy",
    r"get this domain",
    r"related search topics",
    r"domain parking",
    r"inquire about this domain",
    r"hugedomains|afternic|sedo\.com|above\.com/marketplace|forsale\.godaddy\.com",
]


def is_parked(page: Page) -> bool:
    """Detect parked / for-sale domains that answer 200 with no real content."""
    hay = f"{page_title(page)} {visible_text(page, 3000)} {page.url}".lower()
    return any(re.search(pattern, hay) for pattern in _PARKED_PATTERNS)


_CHALLENGE_PATTERNS = [
    r"just a moment",
    r"checking your browser",
    r"checking if the site connection is secure",
    r"verify you are human",
    r"enable javascript and cookies to continue",
    r"attention required",
    r"cf[-_]chl",
    r"cf-browser-verification",
    r"press (?:and|&) hold",
    r"ddos protection by",
    r"px-captcha",
    r"datadome",
    r"access to this page has been denied",
]


def is_bot_challenge(page: Page) -> bool:
    """Detect an interstitial bot check (Cloudflare, Akamai, ...)."""
    hay = f"{page_title(page)} {visible_text(page, 2500)} {page.url}".lower()
    return any(re.search(pattern, hay) for pattern in _CHALLENGE_PATTERNS)


def take_screenshot(page: Page, path: Path) -> str:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), full_page=False, timeout=5000)
        return str(path)
    except Exception:
        return ""


def save_html(page: Page, path: Path) -> str:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(page.content(), encoding="utf-8", errors="ignore")
        return str(path)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Browser lifecycle
# ---------------------------------------------------------------------------

def launch(playwright, cfg: Config):
    browser = playwright.chromium.launch(
        headless=cfg.headless,
        slow_mo=cfg.slow_mo_ms or 0,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ],
    )
    return browser


_BLOCKED_URL_PARTS = (
    "doubleclick.net",
    "googlesyndication.com",
    "google-analytics.com",
    "googletagmanager.com",
    "facebook.net",
    "connect.facebook.net",
    "hotjar.com",
    "segment.io",
    "mixpanel.com",
    "criteo",
    "adnxs.com",
    "rubiconproject.com",
    "pubmatic.com",
    "casalemedia.com",
    "taboola.com",
    "outbrain.com",
    "tiktok.com",
    "snapchat.com",
    "bat.bing.com",
    "clarity.ms",
    "cloudflareinsights.com",
    "newrelic.com",
    "nr-data.net",
)


def _route_request(route) -> None:
    """Abort ads/trackers and media; everything else loads normally."""
    try:
        url = route.request.url.lower()
        if route.request.resource_type == "media" or any(part in url for part in _BLOCKED_URL_PARTS):
            route.abort()
        else:
            route.continue_()
    except Exception:
        try:
            route.continue_()
        except Exception:
            pass


def new_context(browser, cfg: Config) -> BrowserContext:
    context = browser.new_context(
        user_agent=cfg.user_agent,
        viewport=cfg.viewport,
        locale="en-US",
        timezone_id="America/Chicago",
        ignore_https_errors=True,
        java_script_enabled=True,
    )
    if cfg.block_ads:
        context.route("**/*", _route_request)
    context.add_init_script(
        """
        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
        window.chrome = window.chrome || {runtime: {}};
        """
    )
    context.set_default_timeout(cfg.timeout_ms)
    context.set_default_navigation_timeout(cfg.nav_timeout_ms)
    return context


def timestamp_slug(url: str) -> str:
    host = urlparse(url).hostname or "site"
    return re.sub(r"[^a-zA-Z0-9.-]+", "-", host)


class Timer:
    def __init__(self) -> None:
        self.start = time.monotonic()

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.start
