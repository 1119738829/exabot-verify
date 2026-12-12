"""Real Chromium session for the SheerID submit steps.

The HTTP client is still used for status reads and document upload. The two
steps that SheerID checks against the browser (``collectStudentPersonalInfo``
and ``emailLoop``) are sent from inside the open page, so the browser makes the
cookie, the User-Agent and the request headers itself.

One context is opened per ``verificationId`` and is closed by the caller.
"""
import json
import logging
import os
import random
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, unquote

logger = logging.getLogger(__name__)


class _PrivacyFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            import config as _config

            if getattr(_config, "LOG_SENSITIVE_DATA", False):
                return True
        except Exception:
            pass
        try:
            import re

            msg = record.getMessage()
            msg = re.sub(r"\b[a-f0-9]{20,}\b", "********", msg)
            msg = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "***.***.***.***", msg)
            record.msg = msg
            record.args = ()
        except Exception:
            pass
        return True


logger.addFilter(_PrivacyFilter())

# Viewport choices for one attempt (selected at random, never a single fixed value).
VIEWPORT_OPTIONS = [
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
    {"width": 1366, "height": 768},
]
VIEWPORTS = VIEWPORT_OPTIONS
VIEWPORT_CHOICES = VIEWPORT_OPTIONS

LOCALE = "en-US"

# Timezone choices keyed by IP geo bucket. Resolved at runtime from ipinfo.
TIMEZONE_BY_REGION = {
    "east": "America/New_York",
    "central": "America/Chicago",
    "west": "America/Los_Angeles",
}
TIMEZONES = list(TIMEZONE_BY_REGION.values())


def pick_viewport() -> Dict[str, int]:
    return dict(random.choice(VIEWPORT_OPTIONS))


def timezone_for_region(region: str) -> str:
    region = (region or "").strip().lower()
    if region in TIMEZONE_BY_REGION:
        return TIMEZONE_BY_REGION[region]
    # Best-effort mapping from a timezone string.
    if "los_angeles" in region or "pacific" in region:
        return "America/Los_Angeles"
    if "chicago" in region or "central" in region:
        return "America/Chicago"
    return "America/New_York"


def human_pause(a, b):
    """Pause for an uneven amount of time between ``a`` and ``b``.

    ``a`` and ``b`` may be given in seconds or milliseconds; values larger
    than 10 are treated as milliseconds. The distribution is triangular so the
    wait is never perfectly uniform.
    """
    lo, hi = (a, b) if a <= 10 and b <= 10 else (a / 1000.0, b / 1000.0)
    if lo > hi:
        lo, hi = hi, lo
    mid = (lo + hi) / 2.0
    time.sleep(random.triangular(lo, hi, mid))


def windows_user_agent(user_agent: str) -> str:
    """Return the Windows form of a Chrome User-Agent, same Chrome version."""
    match = re.search(r"Chrome/([\d.]+)", user_agent or "")
    version = match.group(1) if match else "136.0.0.0"
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{version} Safari/537.36"
    )


def playwright_proxy(proxy: str) -> Optional[Dict[str, str]]:
    """Turn ``http://user:pass@host:port`` into a Playwright proxy dict.

    The browser must use the same exit IP as the HTTP client. SheerID's risk
    rules reject a datacenter IP, so the browser steps fail without it.
    """
    value = (proxy or "").strip()
    if not value:
        return None
    server = value
    username = ""
    password = ""
    if "://" in server:
        scheme, rest = server.split("://", 1)
        server = f"{scheme}://{rest}"
    after_scheme = server.split("://", 1)[-1]
    if "@" in after_scheme:
        auth, host = after_scheme.rsplit("@", 1)
        if ":" in auth:
            username, password = auth.split(":", 1)
        else:
            username = auth
        # The link stores the credentials percent-encoded. Decode first, then
        # encode again as UTF-8, so Playwright receives one canonical value.
        # A raw ``@`` or ``:`` in the password breaks the proxy handshake
        # (Chromium reports ERR_TUNNEL_CONNECTION_FAILED).
        username = quote(unquote(username), safe="")
        password = quote(unquote(password), safe="")
        prefix = server.split("://", 1)[0] + "://" if "://" in server else ""
        server = f"{prefix}{host}"
    config = {"server": server}
    if username:
        config["username"] = username
    if password:
        config["password"] = password
    return config


# A generic init script: no hardcoded version numbers. The version is read
# from the browser's own user agent at runtime.
IDENTITY_SCRIPT = r"""
(() => {
  try {
    const ua = navigator.userAgent || '';
    const m = ua.match(/Chrome\/(\d+)/);
    const version = m ? m[1] : '136';
    // The headless build runs on Linux and reports a Linux User-Agent. The
    // getter below replaces it, so the page and the network see Windows.
    const windowsUa = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
      + 'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/' + version
      + ' Safari/537.36';
    const brands = [
      { brand: 'Not.A/Brand', version: '99' },
      { brand: 'Chromium', version: version },
      { brand: 'Google Chrome', version: version }
    ];
    const uaData = {
      brands: brands,
      platform: 'Windows',
      mobile: false,
      getHighEntropyValues: async () => ({
        brands: brands,
        fullVersionList: brands,
        platform: 'Windows',
        platformVersion: '10.0.0',
        mobile: false,
        architecture: 'x86',
        bitness: '64',
        model: '',
        uaFullVersion: version + '.0.0.0'
      })
    };
    const define = (name, getter) => {
      try {
        Object.defineProperty(Navigator.prototype, name, { get: getter, configurable: true });
      } catch (e) {}
    };
    define('userAgent', () => windowsUa);
    define('appVersion', () => windowsUa.replace('Mozilla/', ''));
    define('userAgentData', () => uaData);
    define('platform', () => 'Win32');
    define('language', () => 'en-US');
    define('languages', () => ['en-US', 'en']);
    // plugins
    try {
      Object.defineProperty(Navigator.prototype, 'plugins', {
        get: () => [1, 2, 3, 4, 5],
        configurable: true
      });
    } catch (e) {}
    // webdriver
    try {
      Object.defineProperty(Navigator.prototype, 'webdriver', {
        get: () => undefined,
        configurable: true
      });
    } catch (e) {}
    // chrome.runtime
    if (!window.chrome) window.chrome = {};
    if (!window.chrome.runtime) {
      window.chrome.runtime = { connect: function(){}, sendMessage: function(){} };
    }
    // WebGL
    try {
      const getParameter = WebGLRenderingContext.prototype.getParameter;
      WebGLRenderingContext.prototype.getParameter = function (param) {
        if (param === 37445) return 'Intel Inc.';
        if (param === 37446) return 'Intel Iris OpenGL Engine';
        return getParameter.call(this, param);
      };
    } catch (e) {}
  } catch (e) {}
})();
"""


def open_ctx(
    verification_id: str,
    url: Optional[str] = None,
    headless: bool = False,
    proxy: str = "",
    viewport: Optional[Dict[str, int]] = None,
    timezone_id: Optional[str] = None,
):
    """Open one independent Chromium context for one verificationId.

    The page goes to the real offer URL, unchanged. When ``url`` is omitted,
    the public SheerID verify URL for the id is used. The context uses a random
    viewport, locale en-US and a timezone chosen for the IP geo. ``proxy``
    sends the browser through the same proxy as the HTTP client. Returns
    ``SheerIDBrowser`` or raises when Chromium cannot start.
    """
    if not url:
        url = (
            "https://services.sheerid.com/verify/"
            f"?verificationId={verification_id}"
        )
    return SheerIDBrowser(
        verification_id=verification_id,
        url=url,
        headless=headless,
        proxy=proxy,
        viewport=viewport,
        timezone_id=timezone_id,
    )


class BrowserUnavailable(RuntimeError):
    """Chromium could not start; the caller can fall back to HTTP."""


class SheerIDBrowser:
    """One Chromium context and page for one verificationId."""

    def __init__(
        self,
        verification_id: str,
        url: str,
        headless: bool = False,
        proxy: str = "",
        viewport: Optional[Dict[str, int]] = None,
        timezone_id: Optional[str] = None,
    ):
        self.verification_id = verification_id
        self.url = url
        self.headless = headless
        self.proxy = proxy
        self.viewport = viewport or pick_viewport()
        self.timezone_id = timezone_id or "America/New_York"
        self._pw = None
        self._browser = None
        self._context = None
        self.page = None
        self.user_agent = ""
        self.cookies: list = []
        self._last_url = ""
        self.creation_mode = "reused" if "verificationId" in (url or "") else "created"

    def open(self) -> "SheerIDBrowser":
        try:
            import asyncio

            asyncio.set_event_loop(None)
        except Exception:
            pass
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise BrowserUnavailable(
                "Playwright is not installed; run pip install playwright and "
                "playwright install chromium"
            ) from exc
        try:
            self._pw = sync_playwright().start()
            launch_kwargs = {
                "headless": self.headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            }
            proxy_config = playwright_proxy(self.proxy)
            if proxy_config:
                launch_kwargs["proxy"] = proxy_config
                logger.info("Browser proxy enabled: server=%s", proxy_config["server"])
            self._browser = self._pw.chromium.launch(**launch_kwargs)
            # The launch build is Linux. Read its real Chrome version and
            # open the context with the same version on Windows, so the
            # User-Agent and the page agree.
            windows_ua = windows_user_agent(getattr(self._browser, "version", ""))
            self._context = self._browser.new_context(
                viewport=self.viewport,
                locale=LOCALE,
                timezone_id=self.timezone_id,
                user_agent=windows_ua,
                extra_http_headers={
                    "sec-ch-ua-platform": '"Windows"',
                    "sec-ch-ua-mobile": "?0",
                },
            )
            # Must run on the context before new_page(), so every page starts
            # with the same UA-Data, platform and language.
            self._context.add_init_script(IDENTITY_SCRIPT)
            self.page = self._context.new_page()
            self.page.on("framenavigated", self._log_navigation)
            logger.info(
                "Browser context opened: verificationId=%s viewport=%sx%s "
                "locale=%s timezone=%s userAgent=%s proxy=%s",
                self.verification_id,
                self.viewport["width"],
                self.viewport["height"],
                LOCALE,
                self.timezone_id,
                windows_ua,
                (proxy_config or {}).get("server") or "direct",
            )
            response = None
            navigation_error = None
            try:
                response = self.page.goto(
                    self.url, wait_until="domcontentloaded", timeout=90000
                )
            except Exception as exc:  # headed Chromium throws on empty 4xx/5xx
                navigation_error = exc
                text = str(exc)
                logger.warning(
                    "Browser navigation raised %s at %s", type(exc).__name__, self.url
                )
                # A proxy that httpx accepts can still fail inside Chromium:
                # the CONNECT tunnel breaks before any page is loaded. Say so
                # in clear words instead of retrying the whole flow.
                if "ERR_TUNNEL_CONNECTION_FAILED" in text or "ERR_PROXY_CONNECTION_FAILED" in text:
                    self.close()
                    server = (proxy_config or {}).get("server") or "direct"
                    logger.error(
                        "browser proxy tunnel failed: Chromium could not reach "
                        "%s through proxy %s (%s)",
                        self.url,
                        server,
                        type(exc).__name__,
                    )
                    raise BrowserUnavailable(
                        f"browser proxy tunnel failed: Chromium could not open a "
                        f"tunnel through {server} ({text.splitlines()[0]})"
                    ) from exc
                if "ERR_HTTP_RESPONSE_CODE_FAILURE" not in text:
                    self.close()
                    raise BrowserUnavailable(f"Chromium did not start: {exc}") from exc
                # Headed Chromium surfaces an empty non-2xx body as a failure;
                # the page may still have rendered. Wait briefly, then continue.
                try:
                    self.page.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:
                    pass
            status = response.status if response is not None else None
            logger.info(
                "Browser navigated to offer URL: status=%s url=%s",
                status,
                self.page.url,
            )
            if navigation_error is not None and status is None:
                # Try to recover a status from the last response via the page.
                try:
                    status = self.page.evaluate(
                        "() => (window.performance && window.performance.getEntriesByType"
                        "('navigation')[0]?.responseStatus) || null"
                    )
                except Exception:
                    status = None
                logger.warning(
                    "Navigation error persisted; continuing with page.url=%s status=%s",
                    self.page.url,
                    status,
                )
            # Wait for the URL to stabilise and possibly contain a verificationId.
            self._wait_for_url_stable()
            self.user_agent = self.page.evaluate("navigator.userAgent")
            self.cookies = self._context.cookies()
            identity = self.read_identity()
            logger.info(
                "Browser identity: userAgent=%s brands=%s platform=%s "
                "cookies=%d url=%s",
                identity["user_agent"],
                identity["sec_ch_ua"],
                identity["sec_ch_ua_platform"],
                len(self.cookies),
                self.page.url,
            )
            self._last_url = self.page.url
            return self
        except BrowserUnavailable:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise BrowserUnavailable(f"Chromium did not start: {exc}") from exc

    def _wait_for_url_stable(self, timeout_ms: int = 10000) -> None:
        if self.page is None:
            return
        deadline = time.time() + timeout_ms / 1000.0
        last = ""
        stable_for = 0
        while time.time() < deadline:
            try:
                current = self.page.url
            except Exception:
                break
            if current == last:
                stable_for += 1
                if stable_for >= 3:
                    break
            else:
                stable_for = 0
                last = current
            time.sleep(0.2)

    def _log_navigation(self, frame) -> None:
        try:
            url = frame.url
        except Exception:
            return
        if not url or url == self._last_url:
            return
        self._last_url = url
        if frame == getattr(self.page, "main_frame", None) or getattr(
            frame, "parent_frame", None
        ) is None:
            logger.info("Browser URL changed: %s", url)

    def goto(self, url: str, timeout_ms: int = 90000) -> str:
        """Open ``url`` in the open page, like a click in the email.

        Returns the page URL after the navigation. The cookies are refreshed,
        because SheerID may set new ones on the way.
        """
        if self.page is None:
            raise BrowserUnavailable("Browser page is not open")
        logger.info("Browser opens %s", url)
        self.page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            self.page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:  # a page that keeps a connection open must not stop us
            pass
        if self._context is not None:
            try:
                self.cookies = self._context.cookies()
            except Exception:
                pass
        logger.info("Browser URL after opening the link: %s", self.page.url)
        return self.page.url

    def warm_up(self) -> None:
        """Warm up the session: visit services.sheerid.com before the offer URL."""
        if self.page is None:
            return
        try:
            self.page.goto("https://services.sheerid.com", wait_until="networkidle", timeout=60000)
        except Exception:
            try:
                self.page.goto("https://services.sheerid.com", wait_until="domcontentloaded", timeout=60000)
            except Exception as exc:
                logger.warning("Warm-up navigation failed: %s", exc)
                return
        # accept cookies if shown
        try:
            for selector in ("button:has-text('Accept')", "button:has-text('Accept all')", "#onetrust-accept-btn-handler"):
                loc = self.page.locator(selector)
                if loc.count() > 0:
                    loc.first.click(timeout=2000)
                    break
        except Exception:
            pass
        # scroll
        try:
            self.page.mouse.wheel(0, random.randint(200, 600))
            time.sleep(random.uniform(0.2, 0.6))
            self.page.mouse.wheel(0, -random.randint(100, 300))
        except Exception:
            pass
        time.sleep(random.uniform(4.0, 8.0))

    def inject_captcha_token(self, token: str) -> None:
        """Write the solved Turnstile token into the page field.

        Waits for the widget to exist before injecting, then waits for an
        acceptance signal (widget disappears or state changes) afterwards.
        """
        if not token or self.page is None:
            return
        # Wait for the widget element to exist.
        try:
            self.page.wait_for_selector(
                "input[name='cf-turnstile-response'], textarea[name='cf-turnstile-response'], .cf-turnstile",
                timeout=10000,
            )
        except Exception:
            pass
        # Initial delay 2-4s before injecting.
        time.sleep(random.uniform(2.0, 4.0))
        script = """
        (token) => {
          const names = [
            'cf-turnstile-response',
            'captchaToken',
            'captcha-token',
            'turnstileToken'
          ];
          let written = 0;
          for (const name of names) {
            const nodes = document.querySelectorAll(
              `input[name="${name}"], textarea[name="${name}"], #${name}`
            );
            for (const node of nodes) {
              node.value = token;
              node.dispatchEvent(new Event('input', { bubbles: true }));
              node.dispatchEvent(new Event('change', { bubbles: true }));
              written += 1;
            }
          }
          return written;
        }
        """
        try:
            written = self.page.evaluate(script, token)
            logger.info(
                "Turnstile token written into the page (%d field(s))", written
            )
        except Exception as exc:
            logger.warning("Could not write the Turnstile token into the page: %s", exc)
        # Wait for acceptance signal: widget disappears or state changes.
        try:
            self.page.wait_for_function(
                "() => !document.querySelector('.cf-turnstile') || document.querySelector('input[name=\"cf-turnstile-response\"]')?.value",
                timeout=5000,
            )
        except Exception:
            pass

    def read_identity(self) -> Dict[str, object]:
        """Read the full identity the browser reports for this context."""
        script = """
        () => {
          const d = navigator.userAgentData || {};
          const brands = (d.brands || [])
            .map((b) => `"${b.brand}";v="${b.version}"`)
            .join(', ');
          return {
            ua: navigator.userAgent,
            language: navigator.language || 'en-US',
            languages: (navigator.languages || []).join(',') || 'en-US',
            brands: brands,
            mobile: d.mobile ? '?1' : '?0',
            platform: d.platform || ''
          };
        }
        """
        info = self.page.evaluate(script) if self.page is not None else {}
        user_agent = info.get("ua") or self.user_agent
        language = info.get("languages") or info.get("language") or "en-US"
        brands = info.get("brands") or ""
        brands_empty = not brands
        if brands_empty:
            logger.warning("brands empty in page; UA hint applied")
            # Build a hint from the real UA version instead of a hardcoded one.
            m = re.search(r"Chrome/(\d+)", user_agent or "")
            ver = m.group(1) if m else "136"
            brands = (
                f'"Not.A/Brand";v="99", "Chromium";v="{ver}", '
                f'"Google Chrome";v="{ver}"'
            )
        platform = info.get("platform") or ""
        # Normalize sec-ch-ua-platform to a quoted OS string. The value the
        # page reports wins; the User-Agent is only a fallback.
        platform_str = "Windows"
        if platform in ("Windows", "macOS", "Linux", "Android", "Chrome OS"):
            platform_str = platform
        elif "Mac" in (user_agent or ""):
            platform_str = "macOS"
        elif "Linux" in (user_agent or ""):
            platform_str = "Linux"
        applied = "Windows" in (user_agent or "") and platform == "Windows"
        if not applied:
            logger.warning(
                "Identity script not applied: navigator.userAgent=%s "
                "userAgentData.platform=%r (expected a Windows User-Agent "
                "and platform=Windows)",
                user_agent,
                platform,
            )
        logger.info(
            "Identity after init script: userAgent=%s platform=%s brands=%s "
            "window_ua=%s applied=%s",
            user_agent,
            platform_str,
            brands or "(empty)",
            "Windows" in (user_agent or ""),
            applied,
        )
        return {
            "user_agent": user_agent,
            "accept_language": language,
            "sec_ch_ua": brands,
            "sec_ch_ua_platform": f'"{platform_str}"',
            "brands_empty": brands_empty,
        }

    def _browser_headers(self) -> Dict[str, str]:
        """Read the headers the page itself reports (UA, hints, language)."""
        identity = self.read_identity()
        headers = {
            "content-type": "application/json",
            "accept": "application/json, text/plain, */*",
            "accept-language": identity["accept_language"],
            "user-agent": identity["user_agent"],
            "origin": "https://services.sheerid.com",
            "referer": self.page.url if self.page is not None else self.url,
            "sec-ch-ua": identity["sec_ch_ua"],
            "sec-ch-ua-platform": identity["sec_ch_ua_platform"],
            "sec-ch-ua-mobile": "?0",
        }
        return headers

    FETCH_SCRIPT = """
    async ({url, payload, timeoutMs}) => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      try {
        const response = await fetch(url, {
          method: 'POST',
          credentials: 'include',
          headers: {'content-type': 'application/json'},
          body: payload,
          signal: controller.signal
        });
        const text = await response.text();
        return {status: response.status, text: text, url: response.url};
      } finally {
        clearTimeout(timer);
      }
    }
    """

    def _fetch_in_page(
        self, url: str, payload: str, timeout_ms: int
    ) -> Tuple[int, str]:
        """Run the POST as a page fetch, so Chromium makes the headers."""
        result = self.page.evaluate(
            self.FETCH_SCRIPT,
            {"url": url, "payload": payload, "timeoutMs": timeout_ms},
        )
        return int(result.get("status") or 0), result.get("text") or ""

    def post_json(
        self, url: str, body: Optional[Dict], timeout_ms: int = 90000
    ) -> Tuple[object, int]:
        """POST JSON from inside the open page and return (data, status).

        The POST runs as a page ``fetch`` first, so Chromium writes the
        cookies and the client hints itself and ``page.on('request')`` can
        report them. When that fails, ``page.request.post`` is the fallback.
        The page stays open.
        """
        if self.page is None:
            raise BrowserUnavailable("Browser page is not open")
        payload = json.dumps(body if isinstance(body, dict) else {})
        before = self.page.url
        target = url.split("?")[0]
        sent: Dict[str, str] = {}

        def remember(request) -> None:
            try:
                if request.url.split("?")[0] == target:
                    try:
                        headers = request.all_headers()
                    except Exception:
                        headers = request.headers
                    sent.clear()
                    sent.update(headers)
            except Exception:
                return

        self.page.on("request", remember)
        try:
            try:
                status, text = self._fetch_in_page(url, payload, timeout_ms)
            except Exception as exc:
                logger.warning(
                    "In-page POST failed (%s); retrying with page.request", exc
                )
                response = self.page.request.post(
                    url,
                    data=payload,
                    headers=self._browser_headers(),
                    timeout=timeout_ms,
                )
                status = int(response.status)
                text = response.text()
        finally:
            try:
                self.page.remove_listener("request", remember)
            except Exception:
                pass
        after = self.page.url
        if after != before:
            logger.info("Browser URL changed after POST: %s -> %s", before, after)
        try:
            data = json.loads(text) if text else {}
        except Exception:
            data = text
        if sent:
            logger.info(
                "Browser POST %s sent: sec-ch-ua=%s sec-ch-ua-platform=%s "
                "user-agent=%s cookie=%s",
                url.rsplit("/", 1)[-1],
                sent.get("sec-ch-ua"),
                sent.get("sec-ch-ua-platform"),
                sent.get("user-agent"),
                "present" if sent.get("cookie") else "missing",
            )
        else:
            logger.warning(
                "Browser POST %s: the request event did not report headers",
                url.rsplit("/", 1)[-1],
            )
        logger.info(
            "Browser POST %s -> HTTP %s (currentStep=%s, errorIds=%s)",
            url.rsplit("/", 1)[-1],
            status,
            data.get("currentStep") if isinstance(data, dict) else "?",
            ",".join(self._error_ids(data)) or "none",
        )
        return data, status

    @staticmethod
    def _error_ids(data: object) -> list:
        if not isinstance(data, dict):
            return []
        value = data.get("errorIds") or []
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value if item]

    def extract_verification_id(self) -> Optional[str]:
        """Extract verificationId from the open page."""
        if self.page is None:
            return None
        # from URL
        try:
            from utils.sheerid_base import BaseSheerIDVerifier
            vid = BaseSheerIDVerifier.parse_verification_id(self.page.url)
            if vid:
                return vid
        except Exception:
            pass
        # __NEXT_DATA__
        try:
            data = self.page.evaluate("() => window.__NEXT_DATA__")
            vid = self._find_verification_id(data)
            if vid:
                return vid
        except Exception:
            pass
        # window.__INITIAL_STATE__
        try:
            data = self.page.evaluate("() => window.__INITIAL_STATE__")
            vid = self._find_verification_id(data)
            if vid:
                return vid
        except Exception:
            pass
        return None

    @staticmethod
    def _find_verification_id(obj) -> Optional[str]:
        import re

        if isinstance(obj, str):
            m = re.search(r"verificationId=([a-f0-9]+)", obj, re.IGNORECASE)
            if m:
                return m.group(1)
            if re.fullmatch(r"[a-f0-9]{20,}", obj):
                return obj
            return None
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(k, str) and "verificationid" in k.lower():
                    if isinstance(v, str) and re.fullmatch(r"[a-f0-9]{20,}", v):
                        return v
                found = SheerIDBrowser._find_verification_id(v)
                if found:
                    return found
        if isinstance(obj, list):
            for item in obj:
                found = SheerIDBrowser._find_verification_id(item)
                if found:
                    return found
        return None

    def close(self) -> None:
        """Close page, context, browser and Playwright, in that order."""
        page = self.page
        context = self._context
        browser = self._browser
        playwright = self._pw
        for item in (page, context, browser):
            try:
                if item is not None:
                    item.close()
            except Exception:
                pass
        try:
            if playwright is not None:
                playwright.stop()
        except Exception:
            pass
        self.page = None
        self._context = None
        self._browser = None
        self._pw = None
        logger.info("Browser context closed: verificationId=%s", self.verification_id)