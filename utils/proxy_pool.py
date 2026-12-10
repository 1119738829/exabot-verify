"""Free, open-source proxy pool for SheerID requests.

Public proxy lists are the only zero-cost way to change the IP SheerID sees.
They are not as clean as a paid residential proxy: many entries are dead or
already blocked, so every candidate is tested before it is used.

The pool is off by default. Set ``SHEERID_PROXY_POOL=1`` in ``.env`` to enable
it. A fixed ``SHEERID_PROXY`` still takes precedence.

Environment:

* ``SHEERID_PROXY_POOL`` - ``1`` enables the pool (default ``0``).
* ``SHEERID_PROXY_POOL_SOURCES`` - comma-separated list of proxy list URLs.
* ``SHEERID_PROXY_POOL_TEST_URL`` - URL used to test one proxy
  (default ``https://services.sheerid.com/``).
* ``SHEERID_PROXY_POOL_TIMEOUT`` - seconds per test (default 6).
* ``SHEERID_PROXY_POOL_MAX`` - how many working proxies to keep (default 25).
* ``SHEERID_PROXY_POOL_TTL`` - seconds before the working list is rebuilt
  (default 600).
"""
import logging
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional

import httpx

logger = logging.getLogger(__name__)

# Open-source / free public proxy list endpoints (plain ``host:port`` text).
GITHUB_SOURCES = (
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt",
)


def proxyscrape_url() -> str:
    """Build the ProxyScrape list URL, with the account key when set.

    ``PROXYSCRAPE_API_KEY`` raises the rate limit and gives a larger list.
    ``PROXYSCRAPE_TIMEOUT`` and ``PROXYSCRAPE_ANONYMITY`` filter the result.
    """
    url = (
        "https://api.proxyscrape.com/v4/free-proxy-list/get"
        "?request=display_proxies&protocol=http&proxy_format=ipport&format=text"
    )
    key = (os.getenv("PROXYSCRAPE_API_KEY") or "").strip()
    if key:
        url += f"&api_key={key}"
    timeout = (os.getenv("PROXYSCRAPE_TIMEOUT") or "").strip()
    if timeout.isdigit():
        url += f"&timeout={timeout}"
    anonymity = (os.getenv("PROXYSCRAPE_ANONYMITY") or "").strip()
    if anonymity:
        url += f"&anonymity={anonymity}"
    return url


def default_sources():
    """Return the built-in source list, including the ProxyScrape URL."""
    return list(GITHUB_SOURCES) + [proxyscrape_url()]

# The status endpoint host. A working proxy must reach it, not just the offer
# page: my.sheerid.com is where the step states are read and written.
TEST_URL = "https://my.sheerid.com/"
TEST_TIMEOUT = 6.0
POOL_MAX = 25
POOL_TTL = 600.0
# How long an empty result is trusted before the lists are scanned again.
EMPTY_TTL = 300.0

_cache: dict = {"proxies": [], "built_at": 0.0}


def is_enabled() -> bool:
    """Return True when the free proxy pool should be used."""
    value = (os.getenv("SHEERID_PROXY_POOL") or "0").strip().lower()
    return value in ("1", "true", "yes", "on")


def _sources() -> List[str]:
    raw = (os.getenv("SHEERID_PROXY_POOL_SOURCES") or "").strip()
    if raw:
        return [item.strip() for item in raw.split(",") if item.strip()]
    return default_sources()


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name) or default)
    except ValueError:
        return default


def _normalise(line: str) -> Optional[str]:
    """Return ``http://host:port`` for one proxy list line, or None."""
    line = (line or "").strip()
    if not line or line.startswith("#"):
        return None
    # Some lists use ``host:port:user:pass`` or full URLs.
    if line.startswith(("http://", "https://", "socks5://", "socks4://")):
        return line
    parts = line.split(":")
    if len(parts) < 2:
        return None
    host, port = parts[0].strip(), parts[1].strip()
    if not host or not port.isdigit():
        return None
    return f"http://{host}:{port}"


def fetch_candidates(timeout: float = 10.0) -> List[str]:
    """Download every configured list and return unique proxy URLs."""
    seen: set = set()
    candidates: List[str] = []
    for source in _sources():
        try:
            response = httpx.get(source, timeout=timeout, follow_redirects=True)
            if response.status_code != 200:
                logger.warning("Proxy list %s returned HTTP %s", source, response.status_code)
                continue
            for line in response.text.splitlines():
                proxy = _normalise(line)
                if proxy and proxy not in seen:
                    seen.add(proxy)
                    candidates.append(proxy)
        except Exception as exc:
            logger.warning("Proxy list %s could not be read: %s", source, exc)
    logger.info("Proxy pool: %d candidate(s) from %d source(s)", len(candidates), len(_sources()))
    return candidates


def test_proxy(proxy: str) -> bool:
    """Return True when the proxy reaches the test URL."""
    test_url = (os.getenv("SHEERID_PROXY_POOL_TEST_URL") or TEST_URL).strip()
    timeout = _env_float("SHEERID_PROXY_POOL_TIMEOUT", TEST_TIMEOUT)
    try:
        with httpx.Client(proxy=proxy, timeout=timeout) as client:
            response = client.get(test_url)
            # A dead or captive proxy often answers one canned page; only a
            # normal document answer proves the SheerID host was reached.
            return response.status_code < 400
    except Exception:
        return False


def refresh(limit: Optional[int] = None, scan: Optional[int] = None) -> List[str]:
    """Rebuild the working list by downloading and testing proxies.

    Public lists hold thousands of entries and most are dead, so the test runs
    in parallel over a random sample and stops at a deadline. This keeps bot
    startup to a few seconds instead of many minutes.
    """
    limit = limit or _env_int("SHEERID_PROXY_POOL_MAX", POOL_MAX)
    scan = scan or _env_int("SHEERID_PROXY_POOL_SCAN", 240)
    deadline = time.time() + _env_float("SHEERID_PROXY_POOL_DEADLINE", 90.0)
    candidates = fetch_candidates()
    random.shuffle(candidates)
    candidates = candidates[:scan]
    working: List[str] = []
    if not candidates:
        _cache["proxies"] = working
        _cache["built_at"] = time.time()
        return working
    with ThreadPoolExecutor(max_workers=min(50, len(candidates))) as pool:
        futures = {pool.submit(test_proxy, proxy): proxy for proxy in candidates}
        for future in as_completed(futures):
            if len(working) >= limit or time.time() > deadline:
                break
            proxy = futures[future]
            try:
                if future.result():
                    working.append(proxy)
                    logger.info(
                        "Proxy pool: working proxy found (%d/%d)", len(working), limit
                    )
            except Exception:
                continue
        for future in futures:
            future.cancel()
    _cache["proxies"] = working
    _cache["built_at"] = time.time()
    logger.info("Proxy pool: %d working proxy(ies) ready", len(working))
    return working


def working_proxies() -> List[str]:
    """Return the cached working list, rebuilding it when it is too old.

    An empty result is kept for ``SHEERID_PROXY_POOL_EMPTY_TTL`` seconds. Without
    that, a server where every free proxy fails would rescan thousands of entries
    on every request and stall it for a minute or more each time.
    """
    ttl = _env_float("SHEERID_PROXY_POOL_TTL", POOL_TTL)
    empty_ttl = _env_float("SHEERID_PROXY_POOL_EMPTY_TTL", EMPTY_TTL)
    age = time.time() - _cache.get("built_at", 0.0)
    if not _cache.get("proxies"):
        if not _cache.get("built_at") or age > empty_ttl:
            refresh()
    elif age > ttl:
        refresh()
    return list(_cache.get("proxies") or [])


def next_proxy() -> Optional[str]:
    """Return one random working proxy, or None when none works."""
    proxies = working_proxies()
    if not proxies:
        logger.warning("Proxy pool: no working proxy found; connecting directly")
        return None
    return random.choice(proxies)
