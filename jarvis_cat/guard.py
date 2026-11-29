"""Keep invented links off the screen.

A language model will happily hand you https://example.com/tonystark.jpg. scrub() finds every
URL in a reply and keeps only the ones that answer:

  * placeholder hosts (example.com, yourdomain.com, placeholder.com, ...) are dropped without a request
  * everything else gets a short HEAD (then GET) check; DNS failures, 404 and 410 are dropped
  * a link that ends in an image extension must really come back as an image
  * 401, 403 and 429 mean the site exists but won't talk to a script, so those stay

Runs on a worker thread, never the UI thread. Offline, nothing can be verified, so the links stay.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional
from urllib.parse import urlparse

import requests

URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+", re.I)
IMAGE_EXT = re.compile(r"\.(?:jpe?g|png|gif|webp|bmp|svg|avif)(?:\?.*)?$", re.I)
PLACEHOLDER_HOST = re.compile(
    r"(?:^|\.)(?:example\.(?:com|org|net|edu)|example|test\.com|domain\.com|yourdomain\.[a-z]+|yoursite\.[a-z]+|"
    r"your-?site\.[a-z]+|site\.com|website\.com|placeholder\.[a-z]+|placehold\.[a-z]+|placekitten\.com|"
    r"lorempixel\.com|dummyimage\.com|fakeimg\.pl|foo\.com|bar\.com|mysite\.[a-z]+|img\.com)$", re.I)
REMOVED = "(link removed, I couldn't verify it)"
KEEP_STATUS = {401, 403, 407, 429, 999}


def _trim(url: str) -> str:
    return url.rstrip(".,;:!?")


def is_placeholder(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return bool(host) and bool(PLACEHOLDER_HOST.search(host))


def check_url(url: str, timeout: float = 4.0, session: Optional[requests.Session] = None) -> bool:
    """True if the link looks real. Unverifiable (offline, timeout) counts as real."""
    if is_placeholder(url):
        return False
    http = session or requests
    headers = {"User-Agent": "Mozilla/5.0 (jarvis-cat link check)"}
    want_image = bool(IMAGE_EXT.search(urlparse(url).path + ("?" + urlparse(url).query if urlparse(url).query else "")))
    try:
        r = http.head(url, headers=headers, timeout=timeout, allow_redirects=True)
        if r.status_code in (405, 501) or (r.status_code >= 400 and r.status_code not in KEEP_STATUS):
            r = http.get(url, headers=headers, timeout=timeout, allow_redirects=True, stream=True)
            r.close()
    except requests.exceptions.ConnectionError as exc:
        text = str(exc).lower()
        # a name that does not resolve is a made up host; no network at all proves nothing
        return not any(s in text for s in ("name or service not known", "nodename nor servname",
                                           "getaddrinfo failed", "failed to resolve", "no address associated"))\
            or not _internet_up(http)
    except requests.RequestException:
        return True
    if r.status_code in KEEP_STATUS:
        return True
    if r.status_code >= 400:
        return False
    if want_image:
        kind = (r.headers.get("Content-Type") or "").lower()
        return kind.startswith("image/") or "octet-stream" in kind
    return True


def _internet_up(http, probe: str = "https://www.google.com/generate_204") -> bool:
    try:
        http.head(probe, timeout=3)
        return True
    except requests.RequestException:
        return False


def scrub(text: str, check: Callable[[str], bool] = check_url) -> tuple[str, list]:
    """Return (text with dead links removed, list of the links that were removed)."""
    urls = []
    for m in URL_RE.finditer(text or ""):
        u = _trim(m.group(0))
        if u not in urls:
            urls.append(u)
    if not urls:
        return text, []
    with ThreadPoolExecutor(max_workers=min(6, len(urls))) as pool:
        verdicts = list(pool.map(lambda u: bool(check(u)), urls[:12]))
    ok = dict(zip(urls[:12], verdicts))
    bad = [u for u in urls[:12] if not ok[u]]
    if not bad:
        return text, []
    out = text
    for u in sorted(bad, key=len, reverse=True):
        out = re.sub(r"!?\[([^\]]*)\]\(\s*" + re.escape(u) + r"\s*\)", r"\1 " + REMOVED, out)   # [label](url)
        out = out.replace(u, REMOVED)
    out = re.sub(r"(?:\s*" + re.escape(REMOVED) + r"){2,}", " " + REMOVED, out)
    return out, bad


NO_INVENTED_LINKS = ("[Rule: never invent or guess URLs, image links or file links. Only give a link you are sure "
                     "exists. If you do not have a verified one, say so and offer to search instead; "
                     "the cat can open searches and sites itself.]")
