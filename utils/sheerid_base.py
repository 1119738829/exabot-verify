"""Base SheerID Verifier - Shared logic for all verification modules."""
import logging
import random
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
        # Updated from the actual SheerID response, never from the solver
        self._captcha_accepted_by_sheerid: Optional[bool] = None
        # Whether the most recent SheerID response rejected the CAPTCHA token.
        # A solver returning a token does not clear this: only SheerID accepting
        # the step does.
        self._captcha_rejected = False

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
        self._captcha_accepted_by_sheerid = None
        logger.info("CAPTCHA token set manually (length=%d)", len(token))

    def resolve_captcha_page_url(self, metadata: Optional[Dict] = None) -> str:
        """Return the page URL the solver should use for this verification.

        Turnstile/hCaptcha tokens are bound to the page that produced them.
        Solving against the generic ``https://services.sheerid.com/verify/``
        while submitting a different verification URL is a common reason for
        ``invalidCaptchaToken``, so prefer the page URL actually sent to
        SheerID (``metadata.refererUrl``) and fall back to the configured
        solver URL.
        """
        if isinstance(metadata, dict):
            referer = metadata.get("refererUrl")
            if not referer and isinstance(metadata.get("metadata"), dict):
                referer = metadata["metadata"].get("refererUrl")
            if isinstance(referer, str) and referer.strip():
                return referer.strip()
        configured = getattr(self.captcha_solver, "page_url", "") or ""
        return configured.strip()

    def _auto_solve_captcha(self, page_url: Optional[str] = None) -> bool:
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
        token = self.captcha_solver.solve_hcaptcha(page_url=page_url)
        if token:
            self.captcha_token = token
            self._manual_captcha_token = False
            logger.info(
                "Automatic CAPTCHA solving returned a token (%s, task_type=%s) "
                "- this only means the solver produced a token, NOT that SheerID "
                "accepted it",
                getattr(self.captcha_solver, "service", "solver"),
                (getattr(self.captcha_solver, "last_solve", {}) or {}).get(
                    "task_type", "unknown"
                ),
            )
            return True
        else:
            logger.error(
                "Automatic CAPTCHA solving failed (solver=%s, last_status=%s, "
                "error=%s)",
                getattr(self.captcha_solver, "service", "solver"),
                (getattr(self.captcha_solver, "last_solve", {}) or {}).get(
                    "status", "unknown"
                ),
                (getattr(self.captcha_solver, "last_solve", {}) or {}).get(
                    "error", ""
                )
                or "none",
            )
            return False

    def _inject_captcha(self, metadata: Dict) -> Dict:
        """Inject CAPTCHA token into request metadata.

        If no manual token is set, attempts automatic solving as fallback.
        """
        if not self.captcha_token:
            self._auto_solve_captcha(self.resolve_captcha_page_url(metadata))

        if self.captcha_token:
            metadata["captchaToken"] = self.captcha_token
        else:
            logger.warning(
                "No CAPTCHA token available for this request; SheerID is "
                "expected to reject it (solver configured=%s)",
                bool(self.captcha_solver and self.captcha_solver.is_enabled()),
            )
        return metadata

    def describe_captcha_state(self) -> Dict:
        """Return a secret-free snapshot of the CAPTCHA state for logging."""
        solver_state = getattr(self.captcha_solver, "last_solve", None) or {}
        return {
            "token_present": bool(self.captcha_token),
            "token_source": (
                "manual"
                if self._manual_captcha_token
                else "solver"
                if self.captcha_token
                else "none"
            ),
            "solver_configured": bool(
                self.captcha_solver and self.captcha_solver.is_enabled()
            ),
            "solver_service": getattr(self.captcha_solver, "service", ""),
            "solver_page_url": getattr(self.captcha_solver, "page_url", ""),
            "solver_page_action": getattr(self.captcha_solver, "page_action", ""),
            "solver_last_status": solver_state.get("status", "idle"),
            "solver_last_task_type": solver_state.get("task_type", ""),
            "solver_last_provider_status": solver_state.get("provider_status", ""),
            "solver_last_error": solver_state.get("error", ""),
            "captcha_rejected": self._captcha_rejected,
            "captcha_accepted_by_sheerid": self._captcha_accepted_by_sheerid,
            "retry_used": self._captcha_retry_used,
        }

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
    def _error_ids(data: object) -> list:
        """Return the ``errorIds`` of a SheerID response as a list.

        SheerID does not always set ``currentStep`` to ``"error"`` when a step
        is rejected. The observed CAPTCHA failure keeps
        ``currentStep: "collectStudentPersonalInfo"`` and reports the problem
        only through ``errorIds: ["invalidCaptchaToken"]``. Callers must
        therefore look at ``errorIds`` first, not at ``currentStep``.
        """
        if not isinstance(data, dict):
            return []
        error_ids = data.get("errorIds") or []
        if isinstance(error_ids, str):
            error_ids = [error_ids]
        if not isinstance(error_ids, (list, tuple)):
            return []
        return [str(error_id) for error_id in error_ids if error_id]

    @staticmethod
    def _is_captcha_error(data: object) -> bool:
        """Return True when a SheerID response reports a rejected CAPTCHA token.

        Detection is based on ``errorIds`` (case-insensitive) so it works for
        both response shapes SheerID uses: ``currentStep == "error"`` and the
        step-local rejection where ``currentStep`` is still the submitted step.
        """
        return any(
            "captcha" in error_id.lower()
            for error_id in BaseSheerIDVerifier._error_ids(data)
        )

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

    def _log_captcha_rejection(self, data: object) -> None:
        """Log a SheerID CAPTCHA rejection with solver state (no secrets)."""
        state = self.describe_captcha_state()
        logger.error(
            "SheerID rejected the CAPTCHA token (errors=%s, currentStep=%s, "
            "token_source=%s, solver=%s, solver_status=%s, task_type=%s)",
            ",".join(self._error_ids(data)) or "unknown",
            data.get("currentStep") if isinstance(data, dict) else "?",
            state["token_source"],
            state["solver_service"] or "(none)",
            state["solver_last_status"] or "unknown",
            state["solver_last_task_type"] or "unknown",
        )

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
        A solver returning a token is *not* proof that SheerID accepts it; the
        returned response is the source of truth.
        """
        data, status = self._send_request(method, url, body, timeout)
        self._captcha_rejected = self._is_captcha_error(data)
        if self._is_captcha_error(data):
            self._captcha_accepted_by_sheerid = False
            self._log_captcha_rejection(data)
            if self._can_retry_with_new_captcha():
                logger.warning("Retrying once with a freshly solved CAPTCHA token")
                self._captcha_retry_used = True
                token = None
                try:
                    token = self.captcha_solver.solve_hcaptcha(
                        page_url=self.resolve_captcha_page_url(body)
                    )
                except Exception as e:
                    logger.error("Failed to solve a new CAPTCHA token: %s", e)
                if token:
                    self.captcha_token = token
                    self._manual_captcha_token = False
                    data, status = self._send_request(
                        method, url, self._apply_captcha_token(body, token), timeout
                    )
                    self._captcha_rejected = self._is_captcha_error(data)
                    if self._captcha_rejected:
                        self._captcha_accepted_by_sheerid = False
                        logger.error(
                            "SheerID still rejects the freshly solved CAPTCHA "
                            "token (%s); automatic solving cannot satisfy this "
                            "verification",
                            ",".join(self._error_ids(data)) or "unknown",
                        )
                    elif self._error_ids(data):
                        # CAPTCHA passed but the step failed for another reason.
                        self._captcha_accepted_by_sheerid = True
                        logger.warning(
                            "SheerID accepted the CAPTCHA token but rejected the "
                            "step for another reason (%s)",
                            ",".join(self._error_ids(data)),
                        )
                    elif status >= 400:
                        # No CAPTCHA error, but the request itself failed; do
                        # not claim SheerID accepted the token.
                        self._captcha_accepted_by_sheerid = None
                        logger.warning(
                            "SheerID returned HTTP %s without a CAPTCHA error "
                            "after the retry; token acceptance is unknown",
                            status,
                        )
                    else:
                        self._captcha_accepted_by_sheerid = True
                        logger.info(
                            "SheerID accepted the freshly solved CAPTCHA token "
                            "(step response received; verify currentStep/errors)"
                        )
                else:
                    logger.error(
                        "No fresh CAPTCHA token available for the retry; "
                        "the original SheerID error is returned"
                    )
        elif (
            status < 400
            and not self._error_ids(data)
            and isinstance(body, dict)
            and (body.get("metadata") or {}).get("captchaToken")
        ):
            # No error at all on a request that carried a token.
            self._captcha_accepted_by_sheerid = True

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

    def _verification_failure(self, error: object) -> Dict:
        """Build a failure result that separates solver and SheerID outcomes.

        A solver can return a token while SheerID still answers
        ``invalidCaptchaToken``. The result exposes both stages so handlers and
        logs do not present "solver returned a token" as "verification passed".
        """
        message = str(error)
        captcha_rejected = self._captcha_rejected or "captcha" in message.lower()
        return {
            "success": False,
            "message": message,
            "verification_id": self.verification_id,
            "captcha_state": self.describe_captcha_state(),
            "captcha_rejected": captcha_rejected,
        }

    def _check_step_error(self, data: object, step_name: str) -> None:
        """Raise if a SheerID step response contains an error.

        SheerID may reject a step while leaving ``currentStep`` set to the
        submitted step (for example ``collectStudentPersonalInfo`` with
        ``errorIds: ["invalidCaptchaToken"]``), so the presence of
        ``errorIds`` is authoritative.
        """
        error_ids = self._error_ids(data)
        if isinstance(data, dict) and (
            data.get("currentStep") == "error" or error_ids
        ):
            msg = ", ".join(error_ids) if error_ids else "Unknown error"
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
