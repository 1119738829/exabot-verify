"""Live check: print the real headers Chromium sends for a page request.

Set SHEERID_LIVE_TEST=1 to run it. SHEERID_TEST_ID sets the verification id.
"""
import os
import unittest

from utils import sheerid_browser


class BrowserHeaderTests(unittest.TestCase):
    @unittest.skipUnless(
        os.getenv("SHEERID_LIVE_TEST") == "1", "set SHEERID_LIVE_TEST=1"
    )
    def test_page_request_sends_matching_client_hints(self):
        verification_id = os.getenv("SHEERID_TEST_ID", "test")
        offer_url = (
            "https://services.sheerid.com/verify/"
            f"?verificationId={verification_id}"
        )
        api_url = f"https://services.sheerid.com/rest/v2/verification/{verification_id}"
        browser = sheerid_browser.open_ctx(
            verification_id, offer_url, headless=True
        )
        sent = {}

        def remember(request):
            if request.url.split("?")[0] == api_url:
                sent.clear()
                sent.update(request.headers)

        try:
            browser.open()
            # Register before the send, so the request is captured.
            browser.page.on("request", remember)
            headers = browser._browser_headers()
            # Run the GET inside the page: Chromium makes the request, so the
            # cookies and client hints are the real ones, and page.on sees it.
            result = browser.page.evaluate(
                """
                async (url) => {
                  const response = await fetch(url, {
                    method: 'GET',
                    credentials: 'include',
                    headers: {'accept': 'application/json, text/plain, */*'}
                  });
                  return {status: response.status};
                }
                """,
                api_url,
            )
            self.assertTrue(sent, "page.on('request') did not report the GET")
            print(
                "status=%s sec-ch-ua=%s sec-ch-ua-platform=%s user-agent=%s "
                "cookie=%s"
                % (
                    result.get("status"),
                    sent.get("sec-ch-ua"),
                    sent.get("sec-ch-ua-platform"),
                    sent.get("user-agent"),
                    sent.get("cookie"),
                )
            )
            platform = (sent.get("sec-ch-ua-platform") or "").strip('"')
            self.assertEqual(
                platform,
                "Windows",
                f"sec-ch-ua-platform is not Windows: {sent.get('sec-ch-ua-platform')!r}",
            )
            self.assertIn(
                "Google Chrome",
                sent.get("sec-ch-ua") or "",
                f"sec-ch-ua has no Google Chrome: {sent.get('sec-ch-ua')!r}",
            )
            self.assertEqual(sent.get("user-agent"), headers["user-agent"])
        finally:
            browser.close()


class BrowserProxyTests(unittest.TestCase):
    """The browser must use the same exit IP as the HTTP client."""

    def test_empty_proxy_means_direct(self):
        self.assertIsNone(sheerid_browser.playwright_proxy(""))
        self.assertIsNone(sheerid_browser.playwright_proxy("   "))

    def test_proxy_with_credentials_is_split(self):
        config = sheerid_browser.playwright_proxy("http://bob:s3cret@1.2.3.4:8000")

        self.assertEqual(config["server"], "http://1.2.3.4:8000")
        self.assertEqual(config["username"], "bob")
        self.assertEqual(config["password"], "s3cret")

    def test_encoded_password_is_decoded_for_the_browser(self):
        config = sheerid_browser.playwright_proxy(
            "http://bob:p%40ss%3Aword@1.2.3.4:8000"
        )

        self.assertEqual(config["server"], "http://1.2.3.4:8000")
        self.assertEqual(config["username"], "bob")
        self.assertEqual(config["password"], "p@ss:word")

    def test_proxy_without_credentials_is_kept(self):
        config = sheerid_browser.playwright_proxy("socks5://1.2.3.4:1080")

        self.assertEqual(config, {"server": "socks5://1.2.3.4:1080"})

    def test_open_ctx_hands_the_proxy_to_the_session(self):
        browser = sheerid_browser.open_ctx(
            "abc", "https://services.sheerid.com/verify/?verificationId=abc",
            proxy="http://1.2.3.4:8000",
        )

        self.assertEqual(browser.proxy, "http://1.2.3.4:8000")


if __name__ == "__main__":
    unittest.main()
