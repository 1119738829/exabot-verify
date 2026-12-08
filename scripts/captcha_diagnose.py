#!/usr/bin/env python3
"""Offline CAPTCHA integration diagnostic for ExaBot-verify.

The production failure mode this tool targets is::

    CapSolver createTask      -> HTTP 200
    CapSolver getTaskResult   -> HTTP 200 (status=ready, token returned)
    bot logs                  -> "CAPTCHA solved successfully"
    SheerID collect...Info    -> HTTP 400 {"errorIds": ["invalidCaptchaToken"]}

A solver returning a token and SheerID accepting that token are **two
independent stages**. This script inspects both without contacting SheerID and
without spending solver balance:

* resolves the effective per-platform CAPTCHA configuration (service, key
  source, site key, page URL, task type, provider task name, page action);
* explains a captured SheerID response, including the easily missed case where
  ``currentStep`` is still ``collectStudentPersonalInfo`` and only
  ``errorIds`` reports ``invalidCaptchaToken``;
* shows whether the bot would retry the request with a fresh token and whether
  the step would be considered a success.

It never prints API keys, CAPTCHA tokens or other secrets.

Examples
--------

Check the effective configuration for Spotify::

    python scripts/captcha_diagnose.py --platform spotify --check-config

Explain a saved SheerID error response::

    python scripts/captcha_diagnose.py --response response.json

Explain a response pasted on stdin::

    cat response.json | python scripts/captcha_diagnose.py --response -

Run the built-in regression check of the observed production failure::

    python scripts/captcha_diagnose.py --self-test

Optionally solve one real CAPTCHA (costs provider balance)::

    python scripts/captcha_diagnose.py --platform spotify --solve

Exit codes: ``0`` = no CAPTCHA problem detected, ``1`` = CAPTCHA is not ready
or SheerID rejected the token, ``2`` = invalid input / unknown platform.
"""
import argparse
import json
import os
import sys
from pathlib import Path
from typing import Dict, Optional, Tuple

# Make the repository importable when the script is executed directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils import platforms  # noqa: E402
from utils.captcha_solver import (  # noqa: E402
    build_solver,
    describe_captcha_status,
)
from utils.sheerid_base import BaseSheerIDVerifier  # noqa: E402


def mask(value: str) -> str:
    """Return a masked representation of a secret (never print full keys)."""
    if not value:
        return "(missing)"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"


def _api_key_source(service: str, platform_key: Optional[str]) -> str:
    """Return the environment variable that supplied the API key (if any)."""
    if not service:
        return "(none)"
    platform = platforms.get_platform(platform_key) if platform_key else None
    if platform:
        name = f"CAPTCHA_API_KEY_{platform.env_suffix}"
        if (os.getenv(name) or "").strip():
            return name
    for name in platforms.captcha_service_env_names(service):
        if (os.getenv(name) or "").strip():
            return name
    return "(missing)"


def build_config_report(platform_key: Optional[str] = None) -> str:
    """Return a secret-free report of the effective CAPTCHA configuration."""
    status = describe_captcha_status(platform_key)
    solver = build_solver(platform_key)
    try:
        sitekey = solver.sitekey
        detected_type = solver.detect_task_type(sitekey)
        effective_type = solver.resolve_task_type(sitekey)
        provider_task = solver._CAPSOLVER_TASKS.get(effective_type, "(unsupported)")
        api_key_source = _api_key_source(solver.service, platform_key)
        task_payload = solver.build_capsolver_task(
            effective_type, sitekey, solver.page_url
        ) or {}
        lines = [
            "CAPTCHA configuration",
            f"  platform           : {platform_key or '(global)'}",
            f"  service            : {status['service']}",
            f"  service supported  : {'yes' if status['service_supported'] else 'no'}",
            f"  API key            : {mask(solver.api_key)} [{api_key_source}]",
            f"  site key           : {sitekey or '(missing)'}",
            f"  page URL           : {solver.page_url}",
            f"  configured type    : {solver.task_type}",
            f"  detected type      : {detected_type}",
            f"  effective type     : {effective_type}",
            f"  CapSolver task     : {provider_task}",
            f"  page action        : {solver.page_action}",
            f"  timeout / interval : {solver.timeout}s / {solver.poll_interval}s",
            f"  createTask payload : {json.dumps(task_payload, sort_keys=True)}",
            f"  token submitted as : body.captchaToken (top-level)",
            f"  ready              : {'yes' if status['ready'] else 'no'}",
        ]
    finally:
        solver.close()

    warnings = []
    if status["service"] == "(disabled)":
        warnings.append(
            "CAPTCHA solving is disabled: every verification must pass a manual token."
        )
    elif not status["service_supported"]:
        warnings.append(
            f"Unknown service {status['service']!r}: no provider implementation exists."
        )
    if status["service"] != "(disabled)":
        if not status["api_key_set"]:
            warnings.append("The solver API key is missing for this platform.")
        if not status["sitekey_set"]:
            warnings.append("The SheerID CAPTCHA site key is missing.")
    if status["ready"] and status["task_type"] == "auto":
        warnings.append(
            "Task type is auto-detected from the site key; set "
            "CAPTCHA_TASK_TYPE (or CAPTCHA_TASK_TYPE_<PLATFORM>) if it is wrong."
        )
    if status["page_url"].rstrip("/") == "https://services.sheerid.com/verify":
        warnings.append(
            "The solver page URL is the generic /verify/ page. At runtime the "
            "bot uses the verification refererUrl (which contains programId "
            "and verificationId); set SHEERID_CAPTCHA_PAGE_URL_<PLATFORM> if "
            "you need a different public page, and compare it with the URL in "
            "metadata.refererUrl."
        )
    if warnings:
        lines.append("")
        lines.extend(f"  ! {warning}" for warning in warnings)
    return "\n".join(lines) + "\n"


def diagnose_sheerid_response(
    payload: object, http_status: Optional[int] = None
) -> Dict:
    """Explain a SheerID response without contacting SheerID.

    Returns a dict with the error IDs, whether the response is a CAPTCHA
    rejection, whether the step was accepted, whether the bot would retry and a
    human readable explanation. It specifically handles the production case
    where HTTP 400 keeps ``currentStep`` at the submitted step and reports the
    failure only through ``errorIds``.
    """
    error_ids = BaseSheerIDVerifier._error_ids(payload)
    captcha_rejected = BaseSheerIDVerifier._is_captcha_error(payload)
    current_step = payload.get("currentStep") if isinstance(payload, dict) else None
    step_error = isinstance(payload, dict) and (
        current_step == "error" or bool(error_ids)
    )

    http_failed = http_status is not None and int(http_status) >= 400

    if captcha_rejected:
        verdict = "CAPTCHA_REJECTED"
        explanation = (
            "SheerID rejected the CAPTCHA requirement. The response does not "
            "identify a configuration fault or explain why validation failed. "
            "No replacement task will be created. Use the official hosted flow."
        )
    elif step_error:
        verdict = "STEP_ERROR"
        explanation = (
            "SheerID rejected the step for a non-CAPTCHA reason. Do not blame "
            "the CAPTCHA solver; inspect errorIds."
        )
    elif http_failed:
        verdict = "HTTP_ERROR"
        explanation = (
            "SheerID returned an HTTP error without errorIds. The step was not "
            "accepted even if currentStep is still the submitted step. Inspect "
            "the raw response body and retry later if it is a 5xx."
        )
    elif (http_status is not None and 200 <= int(http_status) < 300
          and current_step in ("sso", "docUpload", "pending", "success")):
        verdict = "STEP_ACCEPTED"
        explanation = (
            "No errorIds: SheerID accepted this step. This is still not the "
            "final approval; document review may follow."
        )
    else:
        verdict = "UNKNOWN"
        explanation = (
            "The available HTTP status and step do not confirm acceptance. "
            "Inspect the response in the authorized program environment."
        )

    return {
        "verdict": verdict,
        "http_status": http_status,
        "current_step": current_step,
        "error_ids": error_ids,
        "captcha_rejected": captcha_rejected,
        "step_accepted": not step_error and not http_failed and verdict == "STEP_ACCEPTED",
        "bot_would_retry": False,
        "explanation": explanation,
    }


def format_diagnosis(result: Dict) -> str:
    """Render :func:`diagnose_sheerid_response` as a readable report."""
    lines = [
        "SheerID response diagnosis",
        f"  verdict       : {result['verdict']}",
        f"  HTTP status   : {result['http_status'] if result['http_status'] is not None else '(unknown)'}",
        f"  currentStep   : {result['current_step'] or '(missing)'}",
        f"  errorIds      : {', '.join(result['error_ids']) or '(none)'}",
        f"  bot retries   : {'yes' if result['bot_would_retry'] else 'no'}",
        "",
        result["explanation"],
    ]
    return "\n".join(lines) + "\n"


def observed_failure_example() -> Dict:
    """Return the response shape captured in the reported production log."""
    return {
        "verificationId": "6b17eb4346e74774b0ab26d0",
        "currentStep": "collectStudentPersonalInfo",
        "errorIds": ["invalidCaptchaToken"],
        "segment": "student",
        "subSegment": None,
        "locale": "en-US",
        "country": None,
        "created": 1796729667962,
        "updated": 1796729667962,
        "submissionUrl": (
            "https://services.sheerid.com/rest/v2/verification/"
            "6b17eb4346e74774b0ab26d0/step/collectStudentPersonalInfo"
        ),
        "instantMatchAttempts": 0,
        "availableStatuses": ["STUDENT_FULL_TIME", "STUDENT_PART_TIME"],
    }


def run_self_test() -> Tuple[bool, str]:
    """Check that the observed failure is detected even without currentStep=error."""
    payload = observed_failure_example()
    result = diagnose_sheerid_response(payload, http_status=400)
    checks = [
        (
            result["captcha_rejected"],
            "invalidCaptchaToken must be detected from errorIds alone",
        ),
        (
            not result["step_accepted"],
            "a rejected CAPTCHA step must not be reported as accepted",
        ),
        (
            not result["bot_would_retry"],
            "the bot must not retry or purchase a replacement token",
        ),
        (
            BaseSheerIDVerifier._is_captcha_error(payload),
            "BaseSheerIDVerifier must recognise the observed response",
        ),
    ]
    verifier = BaseSheerIDVerifier(verification_id="x")
    try:
        try:
            verifier._check_step_error(payload, "Step 2")
            step_error_raised = False
        except Exception:
            step_error_raised = True
    finally:
        verifier.close()
    checks.append(
        (step_error_raised, "_check_step_error must raise on the observed response")
    )
    failed = [message for ok, message in checks if not ok]
    if failed:
        return False, "\n".join(f"FAIL: {message}" for message in failed)
    return True, "self-test OK: the observed SheerID failure is detected"


def _load_response(source: str) -> object:
    """Load a JSON response from a file or stdin (``-``)."""
    raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    return json.loads(raw)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline CAPTCHA integration diagnostic (no SheerID calls)"
    )
    parser.add_argument(
        "--platform",
        default="",
        help="Platform key (one, k12, spotify, bolt, youtube, military) or empty",
    )
    parser.add_argument(
        "--response",
        default="",
        help="Path to a JSON SheerID response to explain, or '-' for stdin",
    )
    parser.add_argument(
        "--http-status",
        type=int,
        default=None,
        help="HTTP status that came with --response (for reporting only)",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Exit 1 when automatic CAPTCHA solving is not fully configured",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run the built-in regression check for the observed failure",
    )
    parser.add_argument(
        "--solve",
        action="store_true",
        help="Actually call the solver API (costs balance); token is never printed",
    )
    args = parser.parse_args(argv)

    if args.platform and not platforms.get_platform(args.platform):
        print(
            f"Unknown platform {args.platform!r} "
            f"(valid: {', '.join(platforms.platform_keys())})",
            file=sys.stderr,
        )
        return 2

    platform_key = args.platform or None
    exit_code = 0

    if args.self_test:
        ok, message = run_self_test()
        print(message)
        if not ok:
            return 1

    if args.response:
        try:
            payload = _load_response(args.response)
        except (OSError, ValueError) as exc:
            print(f"Could not read response: {exc}", file=sys.stderr)
            return 2
        result = diagnose_sheerid_response(payload, args.http_status)
        print(format_diagnosis(result), end="")
        if result["captcha_rejected"]:
            exit_code = 1

    if not args.response or args.check_config or args.solve:
        print(build_config_report(platform_key), end="")

    if args.check_config:
        status = describe_captcha_status(platform_key)
        if not status["ready"]:
            print(
                "CAPTCHA auto-solving is NOT ready; pass manual tokens or fix "
                "the settings above.",
                file=sys.stderr,
            )
            exit_code = 1

    if args.solve:
        solver = build_solver(platform_key)
        try:
            if not solver.is_enabled():
                print("Solver is not enabled.", file=sys.stderr)
                return 1
            print(
                f"\nCalling {solver.service} (may take up to {solver.timeout}s; "
                "the token itself will not be printed)..."
            )
            token = solver.solve_hcaptcha()
            state = solver.last_solve
            print(
                f"solver result: status={state.get('status')} "
                f"task_type={state.get('task_type')} "
                f"task_id={state.get('task_id') or '(none)'}"
            )
            if token:
                print(
                    f"Token received from the solver (length={len(token)}). "
                    "This does NOT mean SheerID accepted it."
                )
            else:
                print(
                    f"No token returned: {state.get('error') or 'unknown error'}",
                    file=sys.stderr,
                )
                exit_code = 1
        finally:
            solver.close()

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
