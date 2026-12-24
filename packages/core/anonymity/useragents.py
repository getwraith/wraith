"""Realistic, randomised browser headers.

A fixed User-Agent is one of the easiest cross-request fingerprints.  Every
request gets a random desktop UA from a small, current pool plus matching
navigation headers.  Callers can still pin a UA via config for sites that
require it.
"""

import random
from typing import Dict, List, Optional

USER_AGENTS: List[str] = [
    # Chrome / Chromium (macOS, Windows, Linux)
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    # Firefox
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0",
    # Safari
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15",
    # Edge
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
]

DEFAULT_ACCEPT_LANGUAGES = [
    "nl-NL,nl;q=0.9,en;q=0.8",
    "en-US,en;q=0.9",
    "en-GB,en;q=0.9",
]

# Header names that can reveal the proxy chain or the original client.
LEAKY_HEADERS = (
    "x-forwarded-for",
    "x-real-ip",
    "x-client-ip",
    "x-originating-ip",
    "x-remote-ip",
    "x-remote-addr",
    "forwarded",
    "via",
    "proxy-connection",
    "x-proxyuser-ip",
    "cf-connecting-ip",
    "true-client-ip",
    "authorization",
    "proxy-authorization",
)


def random_user_agent(rng: Optional[random.Random] = None) -> str:
    rng = rng or random
    return rng.choice(USER_AGENTS)


def random_headers(
    accept_languages: Optional[List[str]] = None,
    user_agent: Optional[str] = None,
    rng: Optional[random.Random] = None,
) -> Dict[str, str]:
    """Return a plausible, internally consistent browser header set."""
    rng = rng or random
    ua = user_agent or random_user_agent(rng)
    languages = accept_languages or DEFAULT_ACCEPT_LANGUAGES

    headers = {
        "User-Agent": ua,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": rng.choice(languages),
        "Cache-Control": rng.choice(["no-cache", "max-age=0"]),
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Connection": "close",
    }
    return headers


def scrub_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """Drop headers that leak the proxy chain or a stable identity."""
    cleaned = {}
    for key, value in headers.items():
        lower = key.strip().lower()
        if lower in LEAKY_HEADERS:
            continue
        if lower in ("cookie", "cookie2", "authorization", "proxy-authorization"):
            continue
        cleaned[key] = value
    return cleaned
