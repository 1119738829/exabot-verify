"""Live check: print the real sec-ch-ua headers of a page.request GET.

Set SHEERID_LIVE_TEST=1 to run it. SHEERID_TEST_ID sets the verification id.
"""
import os
import unittest

from utils import sheerid_browser


class BrowserHeaderTests(unittest.TestCase):
    @unittest.skipUnless(
        os.getenv("SHEERID_LIVE_TEST") == "1", "set SHEERID_LIVE_TEST=1"
    )
    def test_page_request_get_prints_client_hints(self):
        verification_id = os.getenv("SHEERID_TEST_ID", "test")
        browser = sheerid_browser.open_ctx(
            verification_id,
            "https://services.sheerid.com/verify/"
            f"?verificationId={verification_id}",
            headless=True,
        )
        try:
            browser.open()
            headers = browser._browser_headers()
            response = browser.page.request.get(
                "https://services.sheerid.com/rest/v2/verification/"
                f"{verification_id}",
                headers=headers,
                timeout=90000,
            )
            sent = response.request.headers
            print("status:", response.status)
            print("sec-ch-ua:", sent.get("sec-ch-ua"))
            print("sec-ch-ua-platform:", sent.get("sec-ch-ua-platform"))
            self.assertEqual(sent.get("sec-ch-ua"), headers["sec-ch-ua"])
            self.assertEqual(
                sent.get("sec-ch-ua-platform"), headers["sec-ch-ua-platform"]
            )
        finally:
            browser.close()


if __name__ == "__main__":
    unittest.main()
