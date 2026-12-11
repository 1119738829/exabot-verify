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


if __name__ == "__main__":
    unittest.main()
