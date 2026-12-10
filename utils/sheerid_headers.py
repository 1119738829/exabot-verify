"""Browser-like headers for SheerID API calls.

SheerID's browser client (``jslib``) sends its own version headers and
New Relic tracing headers with every request. A request that carries only
``Content-Type`` looks like a script to SheerID's fraud engine, which is one
cause of ``fraudRulesReject``. These helpers copy the shape of the real client:
a desktop browser User-Agent, ``sec-ch-ua`` hints, ``clientname`` /
``clientversion`` and a valid New Relic trace.
"""
import base64
import json
import logging
import os
import random
import time
import uuid
from typing import Dict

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

# Version of SheerID's browser client, reported by the real page.
CLIENT_VERSION = "2.158.0"
CLIENT_NAME = "jslib"


def _newrelic_headers() -> Dict[str, str]:
    """Build a New Relic browser trace, as the SheerID page does."""
    trace_id = (uuid.uuid4().hex + uuid.uuid4().hex[:8])[:32]
    span_id = uuid.uuid4().hex[:16]
    timestamp = int(time.time() * 1000)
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


def build_headers(extra: Dict[str, str] = None) -> Dict[str, str]:
    """Return a full browser-like header set for one SheerID request."""
    platform, ch_ua = random.choice(PLATFORMS)
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-encoding": "gzip, deflate, br",
        "accept-language": random.choice(LANGUAGES),
        "cache-control": "no-cache",
        "content-type": "application/json",
        "sec-ch-ua": ch_ua,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": platform,
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "user-agent": random.choice(USER_AGENTS),
        "clientversion": CLIENT_VERSION,
        "clientname": CLIENT_NAME,
        "origin": "https://services.sheerid.com",
        "referer": "https://services.sheerid.com/",
    }
    headers.update(_newrelic_headers())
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
