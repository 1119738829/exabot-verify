"""Browser-like headers for SheerID API calls.

SheerID's browser client (``jslib``) sends its own version headers and
New Relic tracing headers with every request. A request that carries only
``Content-Type`` looks like a script to SheerID's fraud engine, which is one
cause of ``fraudRulesReject``. These helpers copy the shape of the real client:
a desktop browser User-Agent, ``sec-ch-ua`` hints, ``clientname`` /
``clientversion`` and a valid New Relic trace.
"""
import base64
import hashlib
import json
import logging
import os
import random
import time
import uuid
from dataclasses import dataclass
from typing import Dict, Optional

logger = logging.getLogger(__name__)

USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:134.0) Gecko/20100101 Firefox/134.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36 Edg/132.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Safari/605.1.15",
)

LANGUAGES = ("en-US,en;q=0.9", "en-US,en;q=0.9,es;q=0.8", "en-GB,en;q=0.9")

# (sec-ch-ua-platform value, sec-ch-ua value)
PLATFORMS = (
    ('"Windows"', '"Chromium";v="132", "Google Chrome";v="132"'),
    ('"macOS"', '"Chromium";v="132", "Google Chrome";v="132"'),
)


# Consistent browser families: one user-agent, one matching sec-ch-ua and one
# matching sec-ch-ua-platform. Families that cannot be made consistent (for
# example Safari or Firefox, which do not send a matching sec-ch-ua) are
# deliberately left out, so no family is ever mixed with another.
CONSISTENT_FAMILIES = (
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
        '"Windows"',
        '"Chromium";v="132", "Google Chrome";v="132", "Not:A-Brand";v="99"',
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
        '"macOS"',
        '"Chromium";v="132", "Google Chrome";v="132", "Not:A-Brand";v="99"',
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        '"Windows"',
        '"Chromium";v="131", "Google Chrome";v="131", "Not:A-Brand";v="99"',
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36 Edg/132.0.0.0",
        '"Windows"',
        '"Chromium";v="132", "Microsoft Edge";v="132", "Not:A-Brand";v="99"',
    ),
)


@dataclass(frozen=True)
class BrowserProfile:
    """One identity bundle: five values chosen together and fixed together."""

    user_agent: str
    accept_language: str
    sec_ch_ua: str
    sec_ch_ua_platform: str
    device_fingerprint_hash: str
    nonce: str = ""
    trace_id: str = ""

    def to_headers(self) -> Dict[str, str]:
        """Return the HTTP headers that come from this profile."""
        return {
            "user-agent": self.user_agent,
            "accept-language": self.accept_language,
            "sec-ch-ua": self.sec_ch_ua,
            "sec-ch-ua-platform": self.sec_ch_ua_platform,
        }

# Version of SheerID's browser client, reported by the real page.
CLIENT_VERSION = "2.158.0"
CLIENT_NAME = "jslib"


def _newrelic_headers(profile: Optional[BrowserProfile] = None) -> Dict[str, str]:
    """Build a New Relic browser trace.

    ``trace_id`` is taken from the profile (fixed for one attempt). ``span_id``
    is fresh for every request, so different requests get different spans while
    retries of the same request keep the headers built once.
    """
    if profile is not None and getattr(profile, "trace_id", ""):
        trace_id = profile.trace_id
    elif profile is not None:
        trace_id = hashlib.sha256(
            profile.device_fingerprint_hash.encode() + b"trace"
        ).hexdigest()[:32]
    else:
        trace_id = hashlib.sha256(b"freebuff" + b"trace").hexdigest()[:32]
    span_id = uuid.uuid4().hex[:16]
    timestamp = 0
    payload = {
        "v": [0, 1],
        "d": {
            "ty": "Browser",
            "ac": "364029",
            "ap": "134291347",
            "id": span_id,
            "tr": trace_id,
            "ti": timestamp,
        },
    }
    return {
        "newrelic": base64.b64encode(json.dumps(payload).encode()).decode(),
        "traceparent": f"00-{trace_id}-{span_id}-01",
        "tracestate": f"364029@nr=0-1-364029-134291347-{span_id}----{timestamp}",
    }


def build_headers(profile, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Return a full browser-like header set for one SheerID request.

    Every value comes from ``profile``; nothing is chosen randomly here.
    """
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-encoding": "gzip, deflate, br",
        "accept-language": profile.accept_language,
        "cache-control": "no-cache",
        "content-type": "application/json",
        "sec-ch-ua": profile.sec_ch_ua,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": profile.sec_ch_ua_platform,
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "user-agent": profile.user_agent,
        "clientversion": CLIENT_VERSION,
        "clientname": CLIENT_NAME,
        "origin": "https://services.sheerid.com",
        "referer": "https://services.sheerid.com/",
    }
    headers.update(_newrelic_headers(profile))
    if extra:
        headers.update(extra)
    return headers


def request_delay() -> float:
    """Return the delay to apply before a request, in seconds.

    Off by default so tests stay fast. Set ``SHEERID_REQUEST_DELAY=0.3`` in
    ``.env`` to send requests at a human-like pace.
    """
    try:
        return max(0.0, float(os.getenv("SHEERID_REQUEST_DELAY") or 0.0))
    except ValueError:
        return 0.0
