"""Automatic CAPTCHA Solver - Fallback for SheerID 2026 CAPTCHA requirement.

Supports 2captcha API by default. Can be extended for Anti-Captcha, CapMonster, etc.
"""
import logging
import time
from contextlib import contextmanager
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


class CaptchaSolver:
    """Automatic CAPTCHA solver using third-party solving services."""

    def __init__(
        self,
        service: str = "",
        api_key: str = "",
        timeout: int = 120,
        sitekey: str = "",
        page_url: str = "https://services.sheerid.com/verify/",
    ):
        self.service = service.lower() if service else ""
        self.api_key = api_key
        self.timeout = timeout
        self.sitekey = sitekey
        self.page_url = page_url
        self._http_client = httpx.Client(timeout=30.0)
        self._closed = False

    @property
    def http_client(self) -> httpx.Client:
        """Get the HTTP client, raising if closed."""
        if self._closed:
            raise RuntimeError("CaptchaSolver has been closed")
        return self._http_client

    def is_enabled(self) -> bool:
        """Return True if automatic CAPTCHA solving is configured."""
        return bool(self.service and self.api_key and self.sitekey)

    def solve_hcaptcha(
        self, sitekey: Optional[str] = None, page_url: Optional[str] = None
    ) -> Optional[str]:
        """Solve hCaptcha challenge and return the token.

        Returns None if solving fails or service is not configured.
        """
        if not self.is_enabled():
            logger.warning(
                "CAPTCHA solver not enabled. Set CAPTCHA_SERVICE, CAPTCHA_API_KEY, and SHEERID_CAPTCHA_SITEKEY."
            )
            return None

        sitekey = sitekey or self.sitekey
        page_url = page_url or self.page_url

        try:
            if self.service == "2captcha":
                return self._solve_2captcha(sitekey, page_url)
            elif self.service in ("anticaptcha", "capmonster"):
                logger.warning(
                    "Service '%s' not yet implemented. Only 2captcha is supported.",
                    self.service,
                )
                return None
            else:
                logger.warning("Unknown CAPTCHA service: %s", self.service)
                return None
        except Exception as e:
            logger.error("CAPTCHA solving failed: %s", e)
            return None

    def _solve_2captcha(self, sitekey: str, page_url: str) -> Optional[str]:
        """Solve hCaptcha using 2captcha.com API."""
        try:
            # Step 1: Submit CAPTCHA for solving
            submit_data = {
                "key": self.api_key,
                "method": "hcaptcha",
                "sitekey": sitekey,
                "pageurl": page_url,
                "json": 1,
            }
            response = self.http_client.post(
                "https://2captcha.com/in.php", data=submit_data, timeout=30.0
            )
            result = response.json()

            if result.get("status") != 1:
                logger.error(
                    "2captcha submit failed: %s", result.get("request", "unknown error")
                )
                return None

            captcha_id = result["request"]
            logger.info("CAPTCHA submitted to 2captcha, ID: %s", captcha_id)

            # Step 2: Poll for result
            start_time = time.time()
            while time.time() - start_time < self.timeout:
                time.sleep(5)
                res_response = self.http_client.get(
                    "https://2captcha.com/res.php",
                    params={
                        "key": self.api_key,
                        "action": "get",
                        "id": captcha_id,
                        "json": 1,
                    },
                    timeout=30.0,
                )
                res_result = res_response.json()

                if res_result.get("status") == 1:
                    token = res_result["request"]
                    logger.info("CAPTCHA solved successfully (ID: %s)", captcha_id)
                    return token
                elif res_result.get("request") == "CAPCHA_NOT_READY":
                    continue
                else:
                    logger.error(
                        "2captcha solve failed: %s", res_result.get("request", "unknown")
                    )
                    return None

            logger.error("2captcha solving timed out after %ds", self.timeout)
            return None

        except Exception as e:
            logger.error("2captcha API error: %s", e)
            return None

    def close(self) -> None:
        """Close the solver and release resources."""
        if not self._closed:
            try:
                self._http_client.close()
            except Exception:
                pass
            self._closed = True

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensures resources are cleaned up."""
        self.close()

    def __del__(self):
        """Destructor - best effort cleanup."""
        try:
            self.close()
        except Exception:
            pass
