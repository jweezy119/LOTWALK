"""Find the new-vehicle inventory page and a vehicle details page."""

from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import urljoin

from playwright.sync_api import Page

from .browser import (
    Anchor,
    activate_anchor,
    collect_anchors,
    dismiss_overlays,
    is_parked,
    is_probably_404,
    safe_goto,
    visible_text,
)
from .config import Config
from .heuristics import (
    contains_vin,
    same_site,
    score_inventory_anchor,
    score_vehicle_anchor,
)

log = logging.getLogger("lotwalk")

# Pattern library used only as a fallback when the site's own navigation has no
# usable link.  These are generic paths, not dealership-specific URLs.
_FALLBACK_INVENTORY_PATHS = [
    "/new-inventory",
    "/new-vehicles",
    "/inventory/new",
    "/new",
    "/searchnew.aspx",
]


# ---------------------------------------------------------------------------
# New inventory
# ---------------------------------------------------------------------------

def open_new_inventory(page: Page, cfg: Config) -> tuple[Page, bool, str]:
    dismiss_overlays(page)
    if is_parked(page):
        return page, False, "homepage is a parked domain"
    home_url = page.url
    anchors = collect_anchors(page)

    scored: list[tuple[int, Anchor]] = []
    for anchor in anchors:
        score = score_inventory_anchor(
            anchor.text, anchor.href, anchor.aria, anchor.in_nav, anchor.visible
        )
        if score >= 4:
            scored.append((score, anchor))
    scored.sort(key=lambda item: (-item[0], not item[1].visible))

    tried: set[str] = set()
    attempts = 0
    for score, anchor in scored:
        key = anchor.href or anchor.raw_href or anchor.text
        if not key or key in tried:
            continue
        tried.add(key)
        if attempts >= cfg.max_attempts:
            break
        attempts += 1
        if page.url != home_url:
            safe_goto(page, home_url, cfg)
        log.info("inventory candidate %r href=%s score=%d", anchor.text[:60], anchor.href[:100], score)
        page = activate_anchor(page, anchor, cfg)
        if looks_like_inventory(page):
            if not _clearly_new(page):
                page = maybe_select_new_tab(page, cfg)
            return page, True, f"followed inventory link {anchor.text[:60]!r}"

    # A generic "Inventory" link may lead to a page with a "New" filter/tab.
    generic = [
        (score_inventory_anchor(a.text, a.href, a.aria, a.in_nav, a.visible), a)
        for a in anchors
        if (a.href or a.raw_href) not in tried
        and re.search(r"inventory|vehicles|cars|shop", f"{a.text} {a.href}", re.I)
    ]
    generic.sort(key=lambda item: -item[0])
    for score, anchor in generic[:2]:
        if score < 1:
            continue
        if page.url != home_url:
            safe_goto(page, home_url, cfg)
        log.info("trying generic inventory link %r", anchor.text[:60])
        page = activate_anchor(page, anchor, cfg)
        if looks_like_inventory(page):
            page = maybe_select_new_tab(page, cfg)
            return page, True, f"followed generic inventory link {anchor.text[:60]!r}"

    # Last resort: generic URL patterns.
    for path in _FALLBACK_INVENTORY_PATHS:
        if page.url != home_url:
            safe_goto(page, home_url, cfg)
        candidate = urljoin(home_url, path)
        log.info("trying fallback inventory path %s", candidate)
        if safe_goto(page, candidate, cfg) and not is_probably_404(page) and looks_like_inventory(page):
            return page, True, f"fallback path {path}"

    return page, False, "no usable new-inventory link"


def _clearly_new(page: Page) -> bool:
    """True when the current page is already specifically the new inventory."""
    if re.search(
        r"new[-_]?inventory|new[-_]?vehicles|inventory[/_-]?new|searchnew|condition=new|type=new",
        page.url.lower(),
    ):
        return True
    text = visible_text(page, 4000).lower()
    return bool(re.search(r"new\s+(?:vehicle|car)?s?\s*inventory|showing \d+ new", text))


def maybe_select_new_tab(page: Page, cfg: Config) -> Page:
    """If we landed on a combined inventory page, click its 'New' filter."""
    anchors = collect_anchors(page)
    best: tuple[int, Anchor] | None = None
    for anchor in anchors:
        hay = f"{anchor.text} {anchor.aria}".lower()
        href = anchor.href.lower()
        if anchor.in_card:
            continue
        if re.search(r"/vdp|/vehicle/|/cta(?:[/?]|$)|[?&]vin=", href) or contains_vin(href):
            continue
        if score_vehicle_anchor(anchor.text, anchor.href, anchor.aria, False, anchor.visible) >= 5:
            continue
        if len(anchor.text) > 60 and not re.search(r"condition=new|type=new", href):
            continue
        score = 0
        if re.search(r"\bnew\b", hay) and not re.search(r"used|pre-?owned|cpo", hay):
            score += 5
        if re.search(r"condition=new|type=new|new=1|newinventory", href):
            score += 4
        if anchor.in_nav:
            score -= 2
        if score and (best is None or score > best[0]):
            best = (score, anchor)
    if best and best[0] >= 4:
        log.info("selecting New tab %r", best[1].text[:60])
        page = activate_anchor(page, best[1], cfg)
    return page


def looks_like_inventory(page: Page) -> bool:
    if is_probably_404(page) or is_parked(page):
        return False
    url = page.url.lower()
    # A vehicle details page (or its CTA) is not an inventory listing.
    if re.search(r"/vdp|/vehicle/|/cta(?:[/?]|$)|[?&]vin=", url) or contains_vin(url):
        return False
    if re.search(r"new[-_]?inventory|new[-_]?vehicles|inventory[/_-]?new|searchnew|condition=new|type=new", url):
        return True

    text = visible_text(page, 8000).lower()
    if re.search(r"new\s+(?:vehicle|car)?s?\s*inventory|showing \d+.*(?:new )?(?:vehicle|result)|new vehicles for sale", text):
        return True

    anchors = collect_anchors(page)
    vehicleish = 0
    for anchor in anchors:
        if score_vehicle_anchor(anchor.text, anchor.href, anchor.aria, anchor.in_card, anchor.visible) >= 7:
            vehicleish += 1
    if vehicleish >= 4:
        return True
    # Generic inventory landing page (used/new combined) is still usable if it
    # exposes many vehicle-ish links.
    return bool(re.search(r"/inventory|/vehicles|/cars|/search", url)) and vehicleish >= 2


# ---------------------------------------------------------------------------
# Vehicle details
# ---------------------------------------------------------------------------

def _vehicle_candidates(page: Page, inventory_url: str) -> list[tuple[int, Anchor]]:
    scored: list[tuple[int, Anchor]] = []
    for anchor in collect_anchors(page):
        if not anchor.href or anchor.href.endswith("#"):
            # JS-driven cards: keep them only when the text says it is a vehicle.
            if not re.search(
                r"view details|details|shop this|get e-?price|check availability|interested|vehicle",
                anchor.text,
                re.I,
            ):
                continue
        else:
            if anchor.href.rstrip("/") == inventory_url.rstrip("/"):
                continue
            if not same_site(inventory_url, anchor.href):
                continue
        if re.search(r"skip to|back to top", anchor.text, re.I):
            continue
        score = score_vehicle_anchor(
            anchor.text, anchor.href, anchor.aria, anchor.in_card, anchor.visible
        )
        if score >= 5:
            scored.append((score, anchor))
    scored.sort(key=lambda item: (-item[0], not item[1].visible))
    return scored


def open_vehicle(page: Page, cfg: Config, depth: int = 0) -> tuple[Page, bool, str]:
    inventory_url = page.url
    dismiss_overlays(page)
    scored = _vehicle_candidates(page, inventory_url)

    # Many inventory pages render their cards a few seconds after load, and
    # hidden links (footer/cross-sell) can score well before the real cards
    # exist. Prefer visible candidates and wait for them if necessary.
    if not any(anchor.visible for _, anchor in scored):
        deadline = time.time() + 8
        while time.time() < deadline:
            page.wait_for_timeout(1000)
            scored = _vehicle_candidates(page, inventory_url)
            if any(anchor.visible for _, anchor in scored):
                log.info("vehicle links appeared after waiting")
                break
    visible = [(score, anchor) for score, anchor in scored if anchor.visible]
    if visible:
        scored = visible

    tried: set[str] = set()
    attempts = 0
    for score, anchor in scored:
        key = anchor.href or anchor.raw_href or anchor.text
        if key in tried:
            continue
        tried.add(key)
        if attempts >= cfg.max_attempts + 2:
            break
        attempts += 1
        if page.url != inventory_url:
            safe_goto(page, inventory_url, cfg)
        log.info("vehicle candidate %r href=%s score=%d", anchor.text[:60], anchor.href[:100], score)
        page = activate_anchor(page, anchor, cfg)
        if not looks_like_vehicle(page):
            continue
        if depth < 1 and _is_model_listing(page):
            log.info("candidate is a model listing; descending into it")
            page, ok, detail = open_vehicle(page, cfg, depth + 1)
            if ok:
                return page, True, f"{detail} (via model listing)"
            safe_goto(page, inventory_url, cfg)
            continue
        return page, True, f"opened vehicle {anchor.text[:60]!r}"

    # JSON-LD often exposes clean vehicle URLs even when the DOM is JS-heavy.
    for url in _jsonld_vehicle_urls(page):
        if page.url != inventory_url:
            safe_goto(page, inventory_url, cfg)
        log.info("trying JSON-LD vehicle url %s", url)
        if safe_goto(page, url, cfg) and looks_like_vehicle(page):
            return page, True, "opened vehicle from JSON-LD"

    # Click the first card-like element as a final DOM fallback.
    for selector in (
        "[class*=vehicle] a",
        "[class*=card] a",
        "[class*=listing] a",
        "article a",
    ):
        try:
            if page.url != inventory_url:
                safe_goto(page, inventory_url, cfg)
            locator = page.locator(selector).first
            if not locator.count() or not locator.is_visible(timeout=500):
                continue
            locator.scroll_into_view_if_needed(timeout=2000)
            locator.click(timeout=4000)
            page.wait_for_timeout(800)
            if looks_like_vehicle(page):
                return page, True, f"clicked vehicle card ({selector})"
        except Exception:
            continue

    return page, False, "no usable vehicle link"


def looks_like_vehicle(page: Page) -> bool:
    if is_probably_404(page) or is_parked(page):
        return False
    url = page.url.lower()
    url_match = bool(
        re.search(r"/vehicle|/vdp|/detail|[?&]vin=|\bstock(?:number|no)?=", url)
        or contains_vin(url)
    )

    text = visible_text(page, 10_000).lower()
    has_vin = contains_vin(text)
    has_price = "$" in text or "msrp" in text or "price" in text
    has_cta = bool(
        re.search(
            r"get e-?price|(?:check|confirm) availability|contact us|request (?:info|a quote|more)|"
            r"vehicle details|schedule (?:a )?test drive|start (?:your )?purchase",
            text,
        )
    )
    has_email_field = bool(
        re.search(r"type=[\"']email[\"']|name=[\"'][^\"']*email", page.content()[:200_000], re.I)
    )
    if url_match:
        return True
    specific_count = len(_specific_vehicle_links(page))
    if has_email_field and (has_cta or has_vin or has_price):
        if specific_count < 5:
            return True
    if has_vin and has_cta:
        # A listing page shows many specific vehicle links; a details page
        # normally has zero or a small "similar vehicles" carousel.
        if specific_count >= 5:
            return False
        # A listing page can show a VIN and CTAs in every card; reject it when
        # it clearly presents a result set.
        anchors = collect_anchors(page)
        vehicle_links = sum(
            1
            for anchor in anchors
            if score_vehicle_anchor(anchor.text, anchor.href, anchor.aria, anchor.in_card, anchor.visible) >= 5
        )
        if vehicle_links >= 5 and re.search(r"showing \d+|results? for|sort by", text):
            return False
        return True
    return False


def _specific_vehicle_links(page: Page) -> list[Anchor]:
    anchors = collect_anchors(page)
    return [
        anchor
        for anchor in anchors
        if re.search(r"/vdp|/vehicle/|[?&]vin=|\bstock(?:number|no)?=", anchor.href.lower())
        or contains_vin(anchor.href)
    ]


def _is_model_listing(page: Page) -> bool:
    """A page that looks like a vehicle but actually lists several vehicles."""
    if contains_vin(page.url):
        return False
    return len(_specific_vehicle_links(page)) >= 3


def _jsonld_vehicle_urls(page: Page) -> list[str]:
    urls: list[str] = []
    try:
        scripts = page.query_selector_all('script[type="application/ld+json"]')
    except Exception:
        return urls
    for script in scripts:
        try:
            data = json.loads(script.text_content() or "")
        except Exception:
            continue
        _walk_jsonld(data, urls)
    # De-duplicate, keep order, resolve relatives.
    seen: set[str] = set()
    result = []
    for url in urls:
        absolute = urljoin(page.url, url)
        if absolute not in seen:
            seen.add(absolute)
            result.append(absolute)
    return result[:6]


def _walk_jsonld(node, urls: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, urls)
        return
    if not isinstance(node, dict):
        return
    node_type = node.get("@type")
    types = node_type if isinstance(node_type, list) else [node_type]
    is_vehicle = any(str(t).lower() in {"vehicle", "car", "product"} for t in types)
    if is_vehicle and isinstance(node.get("url"), str):
        urls.append(node["url"])
    for value in node.values():
        if isinstance(value, (dict, list)):
            _walk_jsonld(value, urls)
