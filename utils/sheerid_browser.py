"""Real Chromium session for the SheerID submit steps.

The HTTP client is still used for status reads and document upload. The two
steps that SheerID checks against the browser (``collectStudentPersonalInfo``
and ``emailLoop``) are sent from inside the open page, so the browser makes the
cookie, the User-Agent and the request headers itself.

One context is opened per ``verificationId`` and is closed by the caller.
"""
import json
import logging
from typing import Dict, Optional, Tuple
from urllib.parse import unquote

logger = logging.getLogger(__name__)

VIEWPORT = {"width": 1366, "height": 768}
LOCALE = "en-US"
TIMEZONE = "America/New_York"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)
UA_HINT = (
    '"Not.A/Brand";v="99", "Chromium";v="136", '
    '"Google Chrome";v="136"'
)
IDENTITY_SCRIPT = """
(() => {
  const brands = [
    { brand: 'Not.A/Brand', version: '99' },
    { brand: 'Chromium', version: '136' },
    { brand: 'Google Chrome', version: '136' }
  ];
  const platform = 'Windows';
  const uaData = {
    brands: brands,
    platform: platform,
    mobile: false,
    getHighEntropyValues: async () => ({
      brands: brands,
      fullVersionList: brands,
      platform: platform,
      platformVersion: '10.0.0',
      mobile: false,
      architecture: 'x86',
      bitness: '64',
      model: '',
      uaFullVersion: '136.0.0.0'
    })
  };
  const define = (name, getter) => {
    try {
      Object.defineProperty(Navigator.prototype, name, {
        get: getter, configurable: true
      });
    } catch (e) {}
  };
  define('userAgentData', () => uaData);
  define('platform', () => 'Win32');
  define('language', () => 'en-US');
  define('languages', () => ['en-US', 'en']);
})();
"""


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
        # httpx unquotes the URL before it builds the auth header, so the
        # browser must receive the same clear text. A proxy password with
        # ``@`` or ``:`` only works when it is sent as ``%40`` or ``%3A``.
        username = unquote(username)
        password = unquote(password)
        prefix = server.split("://", 1)[0] + "://" if "://" in server else ""
        server = f"{prefix}{host}"
    config = {"server": server}
    if username:
        config["username"] = username
    if password:
        config["password"] = password
    return config


def open_ctx(
    verification_id: str,
    url: Optional[str] = None,
    headless: bool = True,
    proxy: str = "",
):
    """Open one independent Chromium context for one verificationId.

    The page goes to the real offer URL, unchanged. When ``url`` is omitted,
    the public SheerID verify URL for the id is used. The context uses a fixed
    viewport, locale and timezone. ``proxy`` sends the browser through the
    same proxy as the HTTP client. Returns ``SheerIDBrowser`` or raises when
    Chromium cannot start.
    """
    if not url:
        url = (
            "https://services.sheerid.com/verify/"
            f"?verificationId={verification_id}"
        )
    return SheerIDBrowser(
        verification_id=verification_id, url=url, headless=headless, proxy=proxy
    )


class BrowserUnavailable(RuntimeError):
    """Chromium could not start; the caller can fall back to HTTP."""


class SheerIDBrowser:
    """One Chromium context and page for one verificationId."""

    def __init__(
        self,
        verification_id: str,
        url: str,
        headless: bool = True,
        proxy: str = "",
    ):
        self.verification_id = verification_id
        self.url = url
        self.headless = headless
        self.proxy = proxy
        self._pw = None
        self._browser = None
        self._context = None
        self.page = None
        self.user_agent = ""
        self.cookies: list = []
        self._last_url = ""

    def open(self) -> "SheerIDBrowser":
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
            self._context = self._browser.new_context(
                viewport=VIEWPORT,
                locale=LOCALE,
                timezone_id=TIMEZONE,
                user_agent=BROWSER_USER_AGENT,
            )
            # Must run on the context before new_page(), so every page starts
            # with the same UA-Data, platform and language.
            self._context.add_init_script(IDENTITY_SCRIPT)
            self.page = self._context.new_page()
            self.page.on("framenavigated", self._log_navigation)
            logger.info(
                "Browser context opened: verificationId=%s viewport=%sx%s "
                "locale=%s timezone=%s",
                self.verification_id,
                VIEWPORT["width"],
                VIEWPORT["height"],
                LOCALE,
                TIMEZONE,
            )
            response = self.page.goto(
                self.url, wait_until="domcontentloaded", timeout=90000
            )
            status = response.status if response is not None else None
            logger.info(
                "Browser navigated to offer URL: status=%s url=%s",
                status,
                self.page.url,
            )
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
        except Exception as exc:
            self.close()
            raise BrowserUnavailable(f"Chromium did not start: {exc}") from exc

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

    def inject_captcha_token(self, token: str) -> None:
        """Write the solved Turnstile token into the page field."""
        if not token or self.page is None:
            return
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
            brands = UA_HINT
        platform = info.get("platform") or "Windows"
        return {
            "user_agent": user_agent,
            "accept_language": language,
            "sec_ch_ua": brands,
            "sec_ch_ua_platform": f'"{platform}"',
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
                    # all_headers() adds the cookie Chromium put on the wire;
                    # headers alone never lists it, so it would look missing.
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
