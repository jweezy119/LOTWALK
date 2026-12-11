"""Pure text/URL heuristics.

Everything in this module is deterministic and side-effect free so it can be
unit tested without a browser.  The browser layer feeds it anchor text, hrefs
and form-field descriptors.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Inventory link scoring
# ---------------------------------------------------------------------------

_INV_TEXT_STRONG = [
    r"new\s+(?:vehicle|car)?\s*inventory",
    r"new\s+vehicles?",
    r"new\s+cars?",
    r"shop\s+new",
    r"browse\s+new",
    r"view\s+new",
    r"see\s+new",
    r"explore\s+new",
    r"new\s+arrivals",
]

_INV_HREF_STRONG = [
    r"new[-_]?inventory",
    r"new[-_]?vehicles?",
    r"new[-_]?cars?",
    r"searchnew",
    r"newcar",
    r"inventory[/_-]?new",
    r"new[/_-]?inventory",
    r"[?&](?:type|condition|neworused)=new",
    r"/new(?:[/?._-]|$)",
]

_INV_GENERIC = [r"\binventory\b", r"\bvehicles\b", r"\bcars\b", r"\bshop\b", r"\bsearch\b"]

_INV_NEGATIVE = [
    r"\bused\b",
    r"pre[- ]?owned",
    r"\bcpo\b",
    r"certified",
    r"\bservice\b",
    r"\bparts\b",
    r"repair",
    r"finance",
    r"trade",
    r"\bsell\b",
    r"compare",
    r"specials?",
    r"coupons?",
    r"accessor",
    r"recall",
]


def norm(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip().lower()


VIN_RE = re.compile(r"\b(?=[A-HJ-NPR-Z0-9]*\d)[A-HJ-NPR-Z0-9]{17}\b")


def contains_vin(value: str | None) -> bool:
    """True when the text contains something shaped like a VIN (with a digit)."""
    return bool(VIN_RE.search((value or "").upper()))


def score_inventory_anchor(
    text: str, href: str, aria: str = "", in_nav: bool = False, visible: bool = True
) -> int:
    """Confidence that this anchor leads to the *new* vehicle inventory."""
    hay = norm(f"{text} {aria}")
    path = norm(href)
    score = 0

    if any(re.search(p, hay) for p in _INV_TEXT_STRONG):
        score += 6
    elif any(re.search(p, hay) for p in _INV_GENERIC):
        score += 2

    if any(re.search(p, path) for p in _INV_HREF_STRONG):
        score += 5
    elif any(re.search(p, path) for p in _INV_GENERIC):
        score += 1

    if any(re.search(p, hay) or re.search(p, path) for p in _INV_NEGATIVE):
        score -= 8

    if in_nav:
        score += 2
    if visible:
        score += 1
    return score


# ---------------------------------------------------------------------------
# Vehicle detail link scoring
# ---------------------------------------------------------------------------

_VEH_HREF_STRONG = [
    r"[?&]vin=",
    r"/vdp",
    r"/vehicle",
    r"vehicle[-_]?details?",
    r"/detail",
    r"\bstock(?:number|no)?=",
    r"inventory/[^/?#]+/[^/?#]+",
]

_VEH_HREF_WEAK = [r"\b20\d{2}\b", r"/new[-_/]", r"/inventory/", r"/cars?/"]

_VEH_TEXT = [
    r"view\s+details?",
    r"see\s+details?",
    r"\bdetails?\b",
    r"shop\s+this",
    r"get\s+e-?price",
    r"(?:check|confirm)\s+availability",
    r"more\s+info",
    r"view\s+vehicle",
]

_VEH_NEGATIVE = [
    r"compare",
    r"finance",
    r"trade",
    r"\bsell\b",
    r"service",
    r"parts",
    r"directions",
    r"hours",
    r"contact",
    r"privacy",
    r"special",
    r"warranty",
    r"recall",
    r"\bsort\b",
    r"\bfilter",
    r"lowest|highest",
]


def score_vehicle_anchor(
    text: str, href: str, aria: str = "", in_card: bool = False, visible: bool = True
) -> int:
    """Confidence that this anchor opens a specific vehicle's details page."""
    hay = norm(f"{text} {aria}")
    path = norm(href)
    score = 0

    if any(re.search(p, path) for p in _VEH_HREF_STRONG):
        score += 6
    elif any(re.search(p, path) for p in _VEH_HREF_WEAK):
        score += 2

    if contains_vin(href):
        score += 5
    if re.search(r"inventory/[^/?#]*-\d{4}-", path):
        score += 6

    if any(re.search(p, hay) for p in _VEH_TEXT):
        score += 3

    if any(re.search(p, hay) or re.search(p, path) for p in _VEH_NEGATIVE):
        score -= 7

    if in_card:
        score += 2
    if visible:
        score += 1
    return score


# ---------------------------------------------------------------------------
# Form field classification
# ---------------------------------------------------------------------------

def classify_field(
    tag: str,
    input_type: str,
    name: str,
    element_id: str,
    placeholder: str,
    aria: str,
    label: str,
) -> str | None:
    """Map a form control to a logical field kind, or None if irrelevant."""
    tag = tag.lower()
    input_type = (input_type or "").lower()
    descriptor = norm(
        " ".join([name, element_id, placeholder, aria, label])
    ).replace("_", " ").replace("-", " ")
    label_hay = norm(label)

    if input_type in {"hidden", "submit", "button", "reset", "file", "image", "search"}:
        return None
    if input_type == "checkbox":
        return "consent" if _is_consent(descriptor, label_hay, required=False) else None
    if input_type == "radio":
        return None
    if tag == "select":
        if "state" in descriptor or "state" in label_hay:
            return "state"
        return None

    if input_type == "email" or re.search(r"e ?mail", descriptor):
        return "email"
    if input_type == "tel" or re.search(r"phone|mobile|telephone|\bcell\b", descriptor):
        return "phone"
    if "zip" in descriptor or "postal" in descriptor:
        return "zip"
    if "address" in descriptor or "street" in descriptor:
        return "address"
    if re.search(r"\bcity\b|\btown\b", descriptor):
        return "city"
    if "first" in descriptor and "name" in descriptor:
        return "first_name"
    if re.search(r"\b(last|sur|family)\b", descriptor) and "name" in descriptor:
        return "last_name"
    if tag == "textarea" or re.search(r"\b(message|comment|question|inquiry|notes?|interest)\b", descriptor):
        return "message"
    if "name" in descriptor and not re.search(r"dealer|user|company|model|make", descriptor):
        return "full_name"
    return None


def _is_consent(descriptor: str, label: str, required: bool) -> bool:
    hay = f"{descriptor} {label}"
    if re.search(r"consent|agree|privacy|terms|contact me|text me|sms|opt[- ]?in", hay):
        return True
    return required


# ---------------------------------------------------------------------------
# Submit button
# ---------------------------------------------------------------------------

_SUBMIT_POSITIVE = [
    r"\bsubmit\b",
    r"\bsend\b",
    r"contact\s+me",
    r"get\s+e-?price",
    r"check\s+availability",
    r"request\s+(?:info|information|a\s+quote|price)",
    r"get\s+(?:info|information|today)",
    r"send\s+message",
    r"ask\s+a\s+question",
]

_SUBMIT_NEGATIVE = [r"cancel", r"close", r"search", r"back", r"reset", r"clear"]


def score_submit_button(text: str, value: str, aria: str, button_type: str, in_form: bool) -> int:
    hay = norm(f"{text} {value} {aria}")
    score = 0
    if (button_type or "").lower() == "submit":
        score += 5
    if any(re.search(p, hay) for p in _SUBMIT_POSITIVE):
        score += 5
    if any(re.search(p, hay) for p in _SUBMIT_NEGATIVE):
        score -= 6
    if in_form:
        score += 2
    return score


# ---------------------------------------------------------------------------
# Confirmation / error / captcha detection
# ---------------------------------------------------------------------------

CONFIRMATION_PATTERNS = [
    r"thank you",
    r"thanks for",
    r"we(?:'ve| have)? received",
    r"received your (?:request|inquiry|message|submission|information)",
    r"your (?:request|inquiry|message|submission) (?:has been|was) (?:sent|received|submitted)",
    r"we(?:'ll| will) (?:be in touch|contact you|reach out)",
    r"someone will (?:contact|reach out|be in touch)",
    r"successfully (?:sent|submitted)",
    r"request (?:was )?(?:sent|submitted)",
    r"submission (?:was )?received",
    r"we got (?:it|your)",
    r"message (?:has been |was )?sent",
]

_ERROR_PATTERNS = [
    r"please (?:enter|provide|select|choose) a valid",
    r"is required",
    r"required field",
    r"invalid (?:email|phone|number)",
    r"something went wrong",
    r"there was an error",
    r"could not (?:send|submit)",
    r"unable to (?:send|submit)",
    r"please complete",
    r"please fill",
]

_CAPTCHA_PATTERNS = [
    r"verify you are (?:a )?human",
    r"i'?m not a robot",
    r"captcha",
    r"complete the (?:security )?check",
]


def find_confirmation(text: str) -> str | None:
    for pattern in CONFIRMATION_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            start = max(0, match.start() - 60)
            return norm(text[start : match.end() + 100])[:220]
    return None


def find_error(text: str) -> str | None:
    for pattern in _ERROR_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            start = max(0, match.start() - 40)
            return norm(text[start : match.end() + 100])[:220]
    return None


def looks_like_captcha(text: str, frame_urls: list[str] | None = None) -> bool:
    hay = norm(text)
    if any(re.search(p, hay) for p in _CAPTCHA_PATTERNS):
        return True
    for url in frame_urls or []:
        if re.search(r"recaptcha|hcaptcha|turnstile|captcha", url.lower()):
            return True
    return False


def looks_like_thank_you_url(url: str) -> bool:
    path = urlparse(url).path.lower() + "?" + urlparse(url).query.lower()
    return bool(re.search(r"thank|confirm|success|received|submitted|inquiry-sent", path))


def same_site(a: str, b: str) -> bool:
    """Rough same-site check (handles the common multi-part suffixes)."""
    host_a = (urlparse(a).hostname or "").lower().removeprefix("www.")
    host_b = (urlparse(b).hostname or "").lower().removeprefix("www.")
    if not host_a or not host_b:
        return False
    if host_a == host_b:
        return True
    return base_domain(host_a) == base_domain(host_b)


def base_domain(host: str) -> str:
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if parts[-2] in {"co", "com", "net", "org", "gov", "edu", "ac"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])
