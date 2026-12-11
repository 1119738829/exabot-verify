"""Automatic CAPTCHA Solver - fallback for the SheerID 2026 CAPTCHA requirement.

Supported solving services:

* ``capsolver``    - https://capsolver.com (hCaptcha / Cloudflare Turnstile / reCAPTCHA v3)
* ``2captcha``     - https://2captcha.com
* ``anticaptcha``  - https://anti-captcha.com
* ``capmonster``   - https://capmonster.cloud

The service and the API key are configured through ``.env`` (see ``env.example``)::

    CAPTCHA_SERVICE=capsolver
    CAPSOLVER_API_KEY=your_key_here      # or CAPTCHA_API_KEY=your_key_here
    SHEERID_CAPTCHA_SITEKEY=your_sitekey
    SHEERID_CAPTCHA_PAGE_URL=https://services.sheerid.com/verify/
    CAPTCHA_SOLVE_TIMEOUT=120            # overall solving deadline (seconds)
    CAPTCHA_SOLVE_INTERVAL=2             # delay between getTaskResult polls
    CAPTCHA_TASK_TYPE=auto               # auto | hcaptcha | turnstile | recaptcha
    CAPTCHA_PAGE_ACTION=verify           # reCAPTCHA v3 action name

Every value can be overridden per platform, e.g. ``CAPTCHA_SERVICE_SPOTIFY``,
``SHEERID_CAPTCHA_SITEKEY_YOUTUBE`` or ``CAPTCHA_API_KEY_SPOTIFY``.

The CapSolver API base URL can be overridden with ``CAPSOLVER_API_BASE`` (useful
for a self-hosted proxy and required by the socket level integration tests in
``tests/test_captcha_integration.py``).
"""
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
import json
import logging
import os
import time
from typing import Dict, Optional, Tuple

import httpx

from utils import platforms
from utils.verification_progress import report

logger = logging.getLogger(__name__)

# Service name aliases -> canonical service name (single source: utils.platforms)
SERVICE_ALIASES = platforms.SERVICE_ALIASES


class CaptchaSolver:
    """Automatic CAPTCHA solver using third-party solving services."""

    # CapSolver endpoints (the base URL can be overridden with CAPSOLVER_API_BASE,
    # e.g. for a self-hosted proxy or for integration tests against a local server)
    CAPSOLVER_API_BASE = "https://api.capsolver.com"
    DEFAULT_PAGE_ACTION = "verify"

    def __init__(
        self,
        service: str = "",
        api_key: str = "",
        timeout: int = 120,
        sitekey: str = "",
        page_url: str = "https://services.sheerid.com/verify/",
        proxy: Optional[str] = None,
        user_agent: Optional[str] = None,
        task_type: str = "auto",
        poll_interval: int = 2,
        api_base: Optional[str] = None,
        page_action: Optional[str] = None,
        max_transient_errors: int = 3,
        task_extra: Optional[Dict] = None,
    ):
        self.service = platforms.normalize_service(service)
        self.api_key = api_key
        self.timeout = timeout
        self.sitekey = sitekey
        self.page_url = page_url
        self.proxy = (proxy or "").strip() if proxy else ""
        self.user_agent = (user_agent or "").strip() if user_agent else ""
        self.task_type = platforms.normalize_task_type(task_type)
        self.poll_interval = max(1, int(poll_interval or 2))
        self.capsolver_api_base = (
            api_base or os.getenv("CAPSOLVER_API_BASE") or self.CAPSOLVER_API_BASE
        ).strip().rstrip("/")
        if self.capsolver_api_base and not self.capsolver_api_base.startswith("https://"):
            logger.warning(
                "CapSolver API base %r does not use HTTPS - the API key would be "
                "sent in clear text",
                self.capsolver_api_base,
            )
        # reCAPTCHA v3 requires the action name that produced the challenge
        self.page_action = (
            page_action or os.getenv("CAPTCHA_PAGE_ACTION") or self.DEFAULT_PAGE_ACTION
        ).strip()
        try:
            self.max_transient_errors = max(1, int(max_transient_errors))
        except (TypeError, ValueError):
            self.max_transient_errors = 3
        self.task_extra = self._parse_task_extra(task_extra)
        self._http_client = httpx.Client(timeout=30.0)
        self._closed = False
        # Diagnostics of the most recent solve attempt (never contains the key)
        # Clients are cached per platform, but billing and status belong to the
        # worker performing this solve, not the most recent concurrent caller.
        self._attempt = ContextVar("captcha_attempt", default=None)

    @property
    def last_solve(self) -> Dict:
        return self._attempt.get() or {
            "service": self.service,
            "task_type": self.task_type,
            "status": "idle",
            "provider_status": "",
            "task_id": "",
            "token": False,
            "error": "",
        }

    def _parse_task_extra(self, task_extra: Optional[Dict]) -> Dict:
        """Return extra parameters merged into every task payload.

        Operators can pass provider specific options (for example an invisible
        or enterprise hCaptcha flag) through ``CAPTCHA_TASK_EXTRA`` as a JSON
        object, without touching the code::

            CAPTCHA_TASK_EXTRA={"isInvisible": true}

        Mandatory fields (type, websiteURL, websiteKey) always win, and invalid
        JSON is ignored with a warning so a typo cannot break verification.
        """
        if task_extra is None:
            raw = (os.getenv("CAPTCHA_TASK_EXTRA") or "").strip()
            if not raw:
                return {}
            try:
                task_extra = json.loads(raw)
            except ValueError as e:
                logger.warning("Ignoring CAPTCHA_TASK_EXTRA (invalid JSON): %s", e)
                return {}
        if not isinstance(task_extra, dict):
            logger.warning("Ignoring CAPTCHA_TASK_EXTRA (expected a JSON object)")
            return {}
        return dict(task_extra)

    @property
    def http_client(self) -> httpx.Client:
        """Get the HTTP client, raising if closed."""
        if self._closed:
            raise RuntimeError("CaptchaSolver has been closed")
        return self._http_client

    def is_enabled(self) -> bool:
        """Return True if automatic CAPTCHA solving is configured."""
        return bool(self.service and self.api_key and self.sitekey)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def solve_hcaptcha(
        self,
        sitekey: Optional[str] = None,
        page_url: Optional[str] = None,
        proxy: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Optional[str]:
        """Solve a CAPTCHA challenge and return the token.

        Returns None if solving fails or the service is not configured.
        """
        self._attempt.set(None)
        if not self.is_enabled():
            logger.warning(
                "CAPTCHA solver not enabled. Set CAPTCHA_SERVICE, CAPTCHA_API_KEY "
                "(or CAPSOLVER_API_KEY) and SHEERID_CAPTCHA_SITEKEY in .env"
            )
            self._record_solve("error", error="solver not configured")
            return None

        sitekey = sitekey or self.sitekey
        page_url = page_url or self.page_url
        if proxy:
            self.proxy = proxy
        if user_agent:
            self.user_agent = user_agent
        self._record_solve("idle", task_type=self.resolve_task_type(sitekey))

        try:
            if self.service == "capsolver":
                return self._solve_capsolver(sitekey, page_url, self.proxy, self.user_agent)
            if self.service == "2captcha":
                return self._solve_2captcha(sitekey, page_url)
            if self.service == "anticaptcha":
                return self._solve_anticaptcha(sitekey, page_url)
            if self.service == "capmonster":
                return self._solve_capmonster(sitekey, page_url)

            logger.warning(
                "Unknown CAPTCHA service: %s (supported: capsolver, 2captcha, "
                "anticaptcha, capmonster)",
                self.service,
            )
            self._record_solve("error", error=f"unknown service: {self.service}")
            return None
        except Exception as e:
            logger.error("CAPTCHA solving failed: %s", e)
            self._record_solve("error", error=str(e))
            return None

    # ``solve`` is a convenience alias used by newer call sites.
    solve = solve_hcaptcha

    def _record_solve(
        self,
        status: str,
        task_type: Optional[str] = None,
        provider_status: str = "",
        task_id: Optional[str] = None,
        token: bool = False,
        error: str = "",
    ) -> None:
        """Remember the last solve attempt for diagnostics (no secrets).

        ``status`` is one of ``idle``, ``solved`` (the provider returned a
        token), ``rejected`` (the provider answered with an error), ``empty``
        (status ``ready`` but no token), ``timeout`` or ``error``.
        """
        self._attempt.set({
            "create_requests": self.last_solve.get("create_requests", 0),
            "cost": self.last_solve.get("cost"),
            "service": self.service,
            "task_type": task_type or self.last_solve.get("task_type") or self.task_type,
            "status": status,
            "provider_status": provider_status,
            "task_id": str(task_id or self.last_solve.get("task_id") or ""),
            "token": bool(token),
            "error": str(error or ""),
        })

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def detect_task_type(sitekey: str) -> str:
        """Guess the CAPTCHA type from a site key.

        * Cloudflare Turnstile keys start with ``0x4AAAAAAA``
        * reCAPTCHA v3 keys start with ``6L``
        * everything else is treated as hCaptcha
        """
        key = (sitekey or "").strip()
        if key.startswith("0x4"):
            return "turnstile"
        if key.startswith("6L"):
            return "recaptcha"
        return "hcaptcha"

    def resolve_task_type(self, sitekey: str) -> str:
        """Return the effective task type honouring the ``auto`` setting."""
        if self.task_type and self.task_type != "auto":
            return self.task_type
        return self.detect_task_type(sitekey)

    def _sleep(self) -> None:
        """Sleep between polling attempts."""
        time.sleep(self.poll_interval)

    # ------------------------------------------------------------------
    # Shared HTTP / response helpers
    # ------------------------------------------------------------------
    def _post_json(
        self, url: str, payload: Dict, context: str, timeout: float = 30.0
    ) -> Tuple[Optional[Dict], bool]:
        """POST a JSON payload and decode the JSON answer.

        Returns ``(data, transient)``:

        * ``data`` is the decoded dict, or ``None`` on any failure,
        * ``transient`` is True when the failure looks temporary (network error,
          HTTP 429 or 5xx) and it makes sense to retry the same request.
        """
        try:
            response = self.http_client.post(url, json=payload, timeout=timeout)
        except Exception as e:
            logger.error("%s request failed: %s", context, e)
            return None, True

        status = getattr(response, "status_code", 200)
        if status == 429 or status >= 500:
            logger.warning("%s returned HTTP %s (temporary failure)", context, status)
            return None, True

        try:
            data = response.json()
        except Exception:
            body = str(getattr(response, "text", ""))[:120]
            logger.error("%s returned a non-JSON response (HTTP %s): %s", context, status, body)
            return None, False

        if status >= 400:
            if isinstance(data, dict):
                logger.error(
                    "%s returned HTTP %s: %s - %s",
                    context,
                    status,
                    data.get("errorCode", "unknown"),
                    data.get("errorDescription", "no description"),
                )
            else:
                logger.error("%s returned HTTP %s", context, status)
            return None, False

        if not isinstance(data, dict):
            logger.error("%s returned an unexpected payload: %r", context, type(data).__name__)
            return None, False

        return data, False

    @staticmethod
    def _has_error(result: Dict) -> bool:
        """Return True when a task API response reports an error."""
        try:
            return int(result.get("errorId", 0) or 0) != 0
        except (TypeError, ValueError):
            return True

    @staticmethod
    def _log_api_error(context: str, result: Dict) -> None:
        """Log a task API error without ever printing the API key."""
        logger.error(
            "%s error: %s - %s",
            context,
            result.get("errorCode", "unknown"),
            result.get("errorDescription", "no description"),
        )

    @staticmethod
    def _extract_token(result: Dict) -> Optional[str]:
        """Extract the solved token from a ``solution`` object.

        CapSolver / Anti-Captcha / CapMonster return the token under different
        keys depending on the task type (``token`` for Turnstile,
        ``gRecaptchaResponse`` for hCaptcha and reCAPTCHA).
        """
        solution = result.get("solution")
        if not isinstance(solution, dict):
            return None
        for key in (
            "token",
            "gRecaptchaResponse",
            "captchaResponse",
            "recaptchaResponse",
        ):
            value = solution.get(key)
            if value:
                return str(value)
        return None

    # ------------------------------------------------------------------
    # CapSolver (https://capsolver.com)
    # ------------------------------------------------------------------
    _CAPSOLVER_TASKS = {
        "hcaptcha": "HCaptchaTaskProxyLess",
        "turnstile": "AntiTurnstileTaskProxyLess",
        "recaptcha": "ReCaptchaV3TaskProxyLess",
    }

    def build_capsolver_task(self, task_type: str, sitekey: str, page_url: str, proxy: str = "", user_agent: str = "") -> Optional[Dict]:
        """Build the ``task`` object sent to CapSolver ``createTask``."""
        task_name = self._CAPSOLVER_TASKS.get(task_type)
        if not task_name:
            logger.error("CapSolver does not support task type '%s'", task_type)
            return None

        # Start from the optional operator extras, then apply the mandatory fields
        task = dict(self.task_extra)
        task.update(
            {
                "type": task_name,
                "websiteURL": page_url,
                "websiteKey": sitekey,
            }
        )
        if proxy:
            task["proxy"] = proxy
        if user_agent:
            task["userAgent"] = user_agent
        if proxy:
            task["proxyType"] = "http"

        if task_type == "recaptcha":
            # Required by ReCaptchaV3TaskProxyLess, otherwise CapSolver answers
            # with ERROR_INVALID_TASK_DATA.
            task["pageAction"] = self.page_action
        return task

    def _solve_capsolver(self, sitekey: str, page_url: str, proxy: str = "", user_agent: str = "") -> Optional[str]:
        """Solve a CAPTCHA through the CapSolver API."""
        task_type = self.resolve_task_type(sitekey)
        task = self.build_capsolver_task(task_type, sitekey, page_url, proxy, user_agent)
        if not task:
            return None

        self._attempt.set({**self.last_solve, "create_requests": 1})
        report("Submitting one CapSolver task (provider charges may apply).")
        result, _ = self._post_json(
            f"{self.capsolver_api_base}/createTask",
            {"clientKey": self.api_key, "task": task},
            "CapSolver createTask",
        )
        if result is None:
            self._record_solve(
                "error", task_type=task_type, error="createTask request failed"
            )
            return None

        if self._has_error(result):
            self._log_api_error("CapSolver createTask", result)
            self._record_solve(
                "rejected",
                task_type=task_type,
                error=f"{result.get('errorCode')}: {result.get('errorDescription')}",
            )
            return None

        task_id = result.get("taskId")
        if not task_id:
            logger.error("CapSolver did not return a taskId")
            self._record_solve(
                "error", task_type=task_type, error="missing taskId"
            )
            return None

        logger.info("CAPTCHA submitted to CapSolver (task %s, type %s)", task_id, task_type)
        self._record_solve("idle", task_type=task_type, task_id=str(task_id))

        return self._poll_task_result(
            service="CapSolver",
            result_url=f"{self.capsolver_api_base}/getTaskResult",
            task_id=str(task_id),
        )

    def _wait_for_capsolver_result(self, task_id: str) -> Optional[str]:
        """Poll CapSolver until the task is ready, fails or times out."""
        return self._poll_task_result(
            service="CapSolver",
            result_url=f"{self.capsolver_api_base}/getTaskResult",
            task_id=str(task_id),
        )

    def _poll_task_result(self, service: str, result_url: str, task_id: str) -> Optional[str]:
        """Poll a ``getTaskResult`` endpoint until solved, failed or timed out.

        CapSolver, Anti-Captcha and CapMonster share this contract: the answer
        carries ``errorId``/``errorCode`` when something went wrong and a
        ``status`` of ``idle``/``processing``/``ready`` while solving.

        Transient failures (network errors, HTTP 429/5xx) are retried
        ``max_transient_errors`` times in a row so a short network hiccup does
        not throw away a task that was already paid for.
        """
        report(f"Waiting for {service}'s result for the existing task.")
        start_time = time.time()
        transient_errors = 0

        while True:
            remaining = self.timeout - (time.time() - start_time)
            if remaining <= 0:
                break
            self._sleep()
            # Never wait longer than the remaining budget (at least 5s, at most 30s)
            request_timeout = max(5.0, min(30.0, remaining))
            result, transient = self._post_json(
                result_url,
                {"clientKey": self.api_key, "taskId": task_id},
                f"{service} getTaskResult",
                timeout=request_timeout,
            )

            if result is None:
                if transient:
                    transient_errors += 1
                    if transient_errors <= self.max_transient_errors:
                        logger.warning(
                            "%s getTaskResult temporary failure %d/%d - retrying",
                            service,
                            transient_errors,
                            self.max_transient_errors,
                        )
                        continue
                    logger.error(
                        "%s getTaskResult failed %d times in a row - giving up",
                        service,
                        transient_errors,
                    )
                self._record_solve(
                    "error",
                    task_id=task_id,
                    error="getTaskResult request failed",
                )
                return None

            transient_errors = 0
            if service == "CapSolver" and "cost" in result:
                try:
                    cost = Decimal(str(result["cost"]))
                    if cost.is_finite() and cost >= 0:
                        self._attempt.set({**self.last_solve, "cost": str(cost)})
                except InvalidOperation:
                    pass  # Optional field, not proof of a charge or refund.

            if self._has_error(result):
                self._log_api_error(f"{service} task", result)
                self._record_solve(
                    "rejected",
                    task_id=task_id,
                    error=f"{result.get('errorCode')}: {result.get('errorDescription')}",
                )
                return None

            status = str(result.get("status") or "").lower()
            if status == "ready":
                token = self._extract_token(result)
                if token:
                    logger.info(
                        "%s returned a solved token (task %s); the target "
                        "service has NOT validated it yet",
                        service,
                        task_id,
                    )
                    self._record_solve(
                        "solved",
                        provider_status=status,
                        task_id=task_id,
                        token=True,
                    )
                else:
                    logger.error("%s reported status 'ready' without a token", service)
                    self._record_solve(
                        "empty", provider_status=status, task_id=task_id
                    )
                return token
            if status in ("processing", "idle"):
                continue

            logger.error("%s returned unexpected status: %s", service, status or "(empty)")
            self._record_solve(
                "error", provider_status=status, task_id=task_id,
                error=f"unexpected status: {status or '(empty)'}",
            )
            return None

        logger.error("%s solving timed out after %ss", service, self.timeout)
        self._record_solve(
            "timeout", task_id=task_id, error=f"timeout after {self.timeout}s"
        )
        return None

    # ------------------------------------------------------------------
    # 2captcha
    # ------------------------------------------------------------------
    _TWOCAPTCHA_METHODS = {
        "hcaptcha": "hcaptcha",
        "turnstile": "turnstile",
        "recaptcha": "userrecaptcha",
    }

    def _solve_2captcha(self, sitekey: str, page_url: str) -> Optional[str]:
        """Solve a CAPTCHA using the 2captcha.com API."""
        task_type = self.resolve_task_type(sitekey)
        method = self._TWOCAPTCHA_METHODS.get(task_type)
        if not method:
            logger.error("2captcha does not support task type '%s'", task_type)
            return None
        try:
            # Step 1: Submit CAPTCHA for solving
            submit_data = {
                "key": self.api_key,
                "method": method,
                "sitekey": sitekey,
                "pageurl": page_url,
                "json": 1,
            }
            if task_type == "recaptcha":
                # 2captcha needs the reCAPTCHA version and action name
                submit_data["version"] = "v3"
                submit_data["action"] = self.page_action
            report("Submitting one task to 2captcha (provider charges may apply).")
            response = self.http_client.post(
                "https://2captcha.com/in.php", data=submit_data, timeout=30.0
            )
            result = response.json()

            if not isinstance(result, dict) or result.get("status") != 1:
                logger.error(
                    "2captcha submit failed: %s",
                    (result or {}).get("request", "unknown error")
                    if isinstance(result, dict)
                    else "invalid response",
                )
                self._record_solve("rejected", task_type=task_type, error="submit failed")
                return None

            captcha_id = result.get("request")
            if not captcha_id:
                logger.error("2captcha did not return a captcha id")
                self._record_solve(
                    "error", task_type=task_type, error="missing captcha id"
                )
                return None
            logger.info("CAPTCHA submitted to 2captcha, ID: %s", captcha_id)
            self._record_solve(
                "idle", task_type=task_type, task_id=str(captcha_id)
            )

            # Step 2: Poll for result
            report("Waiting for 2captcha's result for the existing task.")
            start_time = time.time()
            transient_errors = 0
            while time.time() - start_time < self.timeout:
                self._sleep()
                try:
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
                except Exception as e:
                    transient_errors += 1
                    if transient_errors <= self.max_transient_errors:
                        logger.warning(
                            "2captcha poll temporary failure %d/%d - retrying",
                            transient_errors,
                            self.max_transient_errors,
                        )
                        continue
                    logger.error("2captcha polling failed: %s", e)
                    self._record_solve(
                        "error", task_id=str(captcha_id), error=str(e)
                    )
                    return None

                transient_errors = 0
                if not isinstance(res_result, dict):
                    logger.error("2captcha returned an unexpected payload")
                    self._record_solve(
                        "error", task_id=str(captcha_id), error="unexpected payload"
                    )
                    return None
                if res_result.get("status") == 1:
                    token = res_result.get("request")
                    if token:
                        logger.info(
                            "2captcha returned a solved token (ID: %s); the "
                            "target service has NOT validated it yet",
                            captcha_id,
                        )
                        self._record_solve(
                            "solved",
                            task_id=str(captcha_id),
                            token=True,
                        )
                        return str(token)
                    logger.error("2captcha reported success without a token")
                    self._record_solve(
                        "empty", task_id=str(captcha_id), error="missing token"
                    )
                    return None
                if res_result.get("request") == "CAPCHA_NOT_READY":
                    continue

                logger.error(
                    "2captcha solve failed: %s", res_result.get("request", "unknown")
                )
                self._record_solve(
                    "rejected",
                    task_id=str(captcha_id),
                    error=str(res_result.get("request", "unknown")),
                )
                return None

            logger.error("2captcha solving timed out after %ss", self.timeout)
            self._record_solve(
                "timeout",
                task_id=str(captcha_id),
                error=f"timeout after {self.timeout}s",
            )
            return None

        except Exception as e:
            logger.error("2captcha API error: %s", e)
            self._record_solve("error", error=str(e))
            return None

    # ------------------------------------------------------------------
    # Anti-Captcha and CapMonster (very similar task APIs)
    # ------------------------------------------------------------------
    _ANTICAPTCHA_TASKS = {
        "hcaptcha": "HCaptchaTaskProxyless",
        "turnstile": "AntiTurnstileTaskProxyless",
        "recaptcha": "RecaptchaV3TaskProxyless",
    }
    _CAPMONSTER_TASKS = {
        "hcaptcha": "HCaptchaTaskProxyless",
        "turnstile": "AntiTurnstileTaskProxyless",
        "recaptcha": "RecaptchaV3TaskProxyless",
    }

    def _solve_anticaptcha(self, sitekey: str, page_url: str) -> Optional[str]:
        """Solve a CAPTCHA through the Anti-Captcha API."""
        return self._solve_task_api(
            service="anticaptcha",
            create_url="https://api.anti-captcha.com/createTask",
            result_url="https://api.anti-captcha.com/getTaskResult",
            task_name=self._ANTICAPTCHA_TASKS.get(self.resolve_task_type(sitekey)),
            sitekey=sitekey,
            page_url=page_url,
            proxy=self.proxy,
            user_agent=self.user_agent,
        )

    def _solve_capmonster(self, sitekey: str, page_url: str) -> Optional[str]:
        """Solve a CAPTCHA through the CapMonster API."""
        return self._solve_task_api(
            service="capmonster",
            create_url="https://api.capmonster.cloud/createTask",
            result_url="https://api.capmonster.cloud/getTaskResult",
            task_name=self._CAPMONSTER_TASKS.get(self.resolve_task_type(sitekey)),
            sitekey=sitekey,
            page_url=page_url,
            proxy=self.proxy,
            user_agent=self.user_agent,
        )

    def _solve_task_api(
        self,
        service: str,
        create_url: str,
        result_url: str,
        task_name: Optional[str],
        sitekey: str,
        page_url: str,
        proxy: str = "",
        user_agent: str = "",
    ) -> Optional[str]:
        """Shared implementation for createTask/getTaskResult style APIs."""
        task_type = self.resolve_task_type(sitekey)
        if not task_name:
            logger.error("%s does not support task type '%s'", service, task_type)
            return None

        task = dict(self.task_extra)
        task.update(
            {
                "type": task_name,
                "websiteURL": page_url,
                "websiteKey": sitekey,
            }
        )
        if proxy:
            task["proxy"] = proxy
        if user_agent:
            task["userAgent"] = user_agent
        if task_type == "recaptcha":
            task["pageAction"] = self.page_action

        report(f"Submitting one task to {service} (provider charges may apply).")
        result, _ = self._post_json(
            create_url,
            {"clientKey": self.api_key, "task": task},
            f"{service} createTask",
        )
        if result is None:
            self._record_solve(
                "error", task_type=task_type, error="createTask request failed"
            )
            return None

        if self._has_error(result):
            self._log_api_error(f"{service} createTask", result)
            self._record_solve(
                "rejected",
                task_type=task_type,
                error=f"{result.get('errorCode')}: {result.get('errorDescription')}",
            )
            return None

        task_id = result.get("taskId")
        if not task_id:
            logger.error("%s did not return a taskId", service)
            self._record_solve(
                "error", task_type=task_type, error="missing taskId"
            )
            return None

        logger.info("CAPTCHA submitted to %s (task %s)", service, task_id)
        self._record_solve("idle", task_type=task_type, task_id=str(task_id))

        return self._poll_task_result(
            service=service, result_url=result_url, task_id=str(task_id)
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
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


# ----------------------------------------------------------------------
# Factory helpers - build a solver from the environment / .env file
# ----------------------------------------------------------------------
_solver_cache: Dict[str, CaptchaSolver] = {}


def build_task_extra_from_env() -> Optional[Dict]:
    """Parse ``CAPTCHA_TASK_EXTRA`` (JSON object) for extra provider parameters."""
    raw = (os.getenv("CAPTCHA_TASK_EXTRA") or "").strip()
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError as e:
        logger.warning("Ignoring CAPTCHA_TASK_EXTRA (invalid JSON): %s", e)
        return None
    if not isinstance(value, dict):
        logger.warning("Ignoring CAPTCHA_TASK_EXTRA (expected a JSON object)")
        return None
    return value


def build_solver(platform_key: Optional[str] = None) -> CaptchaSolver:
    """Build a solver from the current environment configuration."""
    service = platforms.get_captcha_service(platform_key)
    # The platform key matters: CAPTCHA_API_KEY_<PLATFORM> has priority
    api_key = platforms.get_api_key(service, platform_key)
    sitekey = platforms.get_sitekey(platform_key)
    page_url = platforms.get_captcha_page_url(platform_key)

    try:
        timeout = int(os.getenv("CAPTCHA_SOLVE_TIMEOUT", "120"))
    except (TypeError, ValueError):
        timeout = 120
    try:
        poll_interval = int(os.getenv("CAPTCHA_SOLVE_INTERVAL", "2"))
    except (TypeError, ValueError):
        poll_interval = 2

    task_type = platforms.get_captcha_task_type(platform_key)
    page_action = platforms.get_captcha_page_action(platform_key)

    return CaptchaSolver(
        service=service,
        api_key=api_key,
        timeout=timeout,
        sitekey=sitekey,
        page_url=page_url,
        task_type=task_type,
        poll_interval=poll_interval,
        page_action=page_action,
        task_extra=build_task_extra_from_env(),
    )


def get_solver(platform_key: Optional[str] = None) -> CaptchaSolver:
    """Return a cached solver for a platform (created on first use)."""
    key = platform_key or "_global"
    solver = _solver_cache.get(key)
    if solver is None:
        solver = build_solver(platform_key)
        _solver_cache[key] = solver
    return solver


def reset_solver_cache() -> None:
    """Close and drop every cached solver (used by tests and on shutdown)."""
    for solver in list(_solver_cache.values()):
        try:
            solver.close()
        except Exception:
            pass
    _solver_cache.clear()


def get_captcha_status(platform_key: Optional[str] = None) -> Tuple[str, bool, bool]:
    """Return ``(service, api_key_set, sitekey_set)`` for a platform.

    API key resolution is platform-aware, so a per-platform key does not make
    another platform look configured.
    """
    service = platforms.get_captcha_service(platform_key)
    return (
        service or "(disabled)",
        bool(service and platforms.get_api_key(service, platform_key)),
        bool(platforms.get_sitekey(platform_key)),
    )


def describe_captcha_status(platform_key: Optional[str] = None) -> Dict:
    """Return a detailed, secret-free CAPTCHA configuration snapshot."""
    service = platforms.get_captcha_service(platform_key)
    api_key_set = bool(service and platforms.get_api_key(service, platform_key))
    sitekey_set = bool(platforms.get_sitekey(platform_key))
    supported = bool(service and service in platforms.SUPPORTED_CAPTCHA_SERVICES)
    return {
        "service": service or "(disabled)",
        "service_supported": supported,
        "api_key_set": api_key_set,
        "sitekey_set": sitekey_set,
        "ready": bool(supported and api_key_set and sitekey_set),
        "task_type": platforms.get_captcha_task_type(platform_key),
        "page_url": platforms.get_captcha_page_url(platform_key),
    }
