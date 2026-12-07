"""Base SheerID Verifier - Shared logic for all verification modules."""
import logging
import random
from contextlib import contextmanager
from typing import Dict, Optional, Tuple

import httpx

from utils.captcha_solver import CaptchaSolver

logger = logging.getLogger(__name__)


class BaseSheerIDVerifier:
    """Base class for SheerID verification across all service modules."""

    def __init__(
        self,
        verification_id: Optional[str] = None,
        program_id: Optional[str] = None,
        base_url: str = "https://services.sheerid.com",
        my_sheerid_url: str = "https://my.sheerid.com",
        timeout: float = 30.0,
        captcha_solver: Optional[CaptchaSolver] = None,
    ):
        self.verification_id = verification_id
        self.program_id = program_id
        self.base_url = base_url
        self.my_sheerid_url = my_sheerid_url
        self.device_fingerprint = self._generate_device_fingerprint()
        self._http_client = httpx.Client(timeout=timeout)
        self.captcha_token: Optional[str] = None
        self.captcha_solver = captcha_solver
        self._closed = False
        # Whether the current token came from the user (manual) or a solver
        self._manual_captcha_token = False
        # A rejected token is retried at most once with a freshly solved token
        self._captcha_retry_used = False

    @property
    def http_client(self) -> httpx.Client:
        """Get the HTTP client, raising if closed."""
        if self._closed:
            raise RuntimeError("Verifier has been closed")
        return self._http_client

    def set_captcha_token(self, token: str) -> None:
        """Set the CAPTCHA token (hCaptcha / Turnstile) required by SheerID 2026 API."""
        self.captcha_token = token
        self._manual_captcha_token = True
        logger.info("CAPTCHA token set manually (length=%d)", len(token))

    def _auto_solve_captcha(self) -> bool:
        """Attempt to automatically solve CAPTCHA using configured solving service.

        Returns True if a token was obtained and set.
        """
        if not self.captcha_solver or not self.captcha_solver.is_enabled():
            logger.warning(
                "Automatic CAPTCHA solving not configured. "
                "Set CAPTCHA_SERVICE (capsolver/2captcha/anticaptcha/capmonster), "
                "the matching API key and SHEERID_CAPTCHA_SITEKEY in .env"
            )
            return False

        if self.captcha_token:
            # Token already available, skip auto-solve
            return True

        logger.info("Attempting automatic CAPTCHA solving...")
        token = self.captcha_solver.solve_hcaptcha()
        if token:
            self.captcha_token = token
            self._manual_captcha_token = False
            logger.info("Automatic CAPTCHA solving succeeded")
            return True
        else:
            logger.error("Automatic CAPTCHA solving failed")
            return False

    def _inject_captcha(self, metadata: Dict) -> Dict:
        """Inject CAPTCHA token into request metadata.

        If no manual token is set, attempts automatic solving as fallback.
        """
        if not self.captcha_token:
            self._auto_solve_captcha()

        if self.captcha_token:
            metadata["captchaToken"] = self.captcha_token
        return metadata

    def close(self) -> None:
        """Close the verifier and release resources."""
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

    @staticmethod
    def _generate_device_fingerprint() -> str:
        """Generate a random 32-char hex device fingerprint."""
        chars = "0123456789abcdef"
        return "".join(random.choice(chars) for _ in range(32))

    @staticmethod
    def parse_verification_id(url: str) -> Optional[str]:
        """Extract verificationId from a SheerID URL."""
        import re

        match = re.search(r"verificationId=([a-f0-9]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def _is_captcha_error(data: object) -> bool:
        """Return True when a SheerID response reports a rejected CAPTCHA token."""
        if not isinstance(data, dict):
            return False
        if data.get("currentStep") != "error":
            return False
        error_ids = data.get("errorIds") or []
        if isinstance(error_ids, str):
            error_ids = [error_ids]
        return any("captcha" in str(err).lower() for err in error_ids)

    def _can_retry_with_new_captcha(self) -> bool:
        """Return True when a rejected token may be replaced by a fresh one."""
        if self._captcha_retry_used:
            return False
        if not self.captcha_solver or not self.captcha_solver.is_enabled():
            return False
        return True

    def _apply_captcha_token(self, body: Optional[Dict], token: str) -> Optional[Dict]:
        """Return a copy of the request body carrying the given CAPTCHA token."""
        if not isinstance(body, dict):
            return body
        new_body = dict(body)
        metadata = new_body.get("metadata")
        metadata = dict(metadata) if isinstance(metadata, dict) else {}
        metadata["captchaToken"] = token
        new_body["metadata"] = metadata
        return new_body

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[Dict] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[object, int]:
        """Send an HTTP request to SheerID API and return (parsed_data, status_code).

        When SheerID rejects the CAPTCHA token and automatic solving is
        configured, the request is retried once with a freshly solved token.
        """
        data, status = self._send_request(method, url, body, timeout)

        if self._is_captcha_error(data) and self._can_retry_with_new_captcha():
            logger.warning("SheerID rejected the CAPTCHA token - solving a new one")
            self._captcha_retry_used = True
            token = None
            try:
                token = self.captcha_solver.solve_hcaptcha()
            except Exception as e:
                logger.error("Failed to solve a new CAPTCHA token: %s", e)
            if token:
                self.captcha_token = token
                self._manual_captcha_token = False
                data, status = self._send_request(
                    method, url, self._apply_captcha_token(body, token), timeout
                )

        return data, status

    def _send_request(
        self,
        method: str,
        url: str,
        body: Optional[Dict] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[object, int]:
        """Perform the raw HTTP request and decode the JSON payload."""
        headers = {"Content-Type": "application/json"}
        try:
            response = self.http_client.request(
                method=method,
                url=url,
                json=body,
                headers=headers,
                timeout=timeout or 30.0,
            )
            try:
                data = response.json()
            except Exception:
                data = response.text
            return data, response.status_code
        except Exception as e:
            logger.error("SheerID request failed: %s", e)
            raise

    def _upload_to_s3(self, upload_url: str, content: bytes, mime_type: str) -> bool:
        """Upload file bytes to a pre-signed S3 URL."""
        try:
            headers = {"Content-Type": mime_type}
            response = self.http_client.put(
                upload_url, content=content, headers=headers, timeout=60.0
            )
            return 200 <= response.status_code < 300
        except Exception as e:
            logger.error("S3 upload failed: %s", e)
            return False

    def _check_step_error(self, data: object, step_name: str) -> None:
        """Raise if a SheerID step response contains an error."""
        if isinstance(data, dict) and data.get("currentStep") == "error":
            error_ids = data.get("errorIds", ["Unknown error"])
            msg = ", ".join(error_ids) if isinstance(error_ids, list) else str(error_ids)
            raise Exception(f"{step_name} error: {msg}")

    def fetch_verification_status(self, verification_id: str) -> Tuple[object, int]:
        """Fetch current verification status from my.sheerid.com."""
        return self._request(
            "GET",
            f"{self.my_sheerid_url}/rest/v2/verification/{verification_id}",
        )

    @staticmethod
    def extract_reward_code(status_data: object) -> Optional[str]:
        """Extract reward code from verification status response."""
        if not isinstance(status_data, dict):
            return None
        return status_data.get("rewardCode") or (
            status_data.get("rewardData") or {}
        ).get("rewardCode")
