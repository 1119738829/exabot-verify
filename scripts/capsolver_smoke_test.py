#!/usr/bin/env python3
"""Manual smoke test for the CAPTCHA solving integration.

Unlike the unit tests and ``tests/test_captcha_integration.py`` (which run
against a local fake service), this script talks to the **real** API of the
configured solving service. It costs balance on the provider account and
requires outbound network access, so it is never part of the test suite.

Examples
--------

Show the resolved configuration without calling the API::

    python scripts/capsolver_smoke_test.py --dry-run

Solve one real CAPTCHA for the Spotify platform (uses ``.env``)::

    python scripts/capsolver_smoke_test.py --platform spotify

Override the site key / page URL on the command line::

    python scripts/capsolver_smoke_test.py --platform one \
        --sitekey 0x4AAAAAAA... --url https://services.sheerid.com/verify/

Exit codes: ``0`` = token obtained, ``1`` = solving failed, ``2`` = not configured.
"""
import argparse
import os
import sys
from pathlib import Path

# Make the repository importable when the script is executed directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils import platforms  # noqa: E402  (imports load .env)
from utils.captcha_solver import build_solver  # noqa: E402


def mask(value: str) -> str:
    """Return a masked representation of a secret (never print full keys)."""
    if not value:
        return "(empty)"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Real CAPTCHA solving smoke test")
    parser.add_argument(
        "--platform",
        default="",
        help="Platform key (one, k12, spotify, bolt, youtube, military) or empty for global",
    )
    parser.add_argument("--sitekey", default="", help="Override the CAPTCHA site key")
    parser.add_argument("--url", default="", help="Override the CAPTCHA page URL")
    parser.add_argument(
        "--task-type",
        default="",
        choices=["", "auto", "hcaptcha", "turnstile", "recaptcha"],
        help="Override the CAPTCHA type",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only print the resolved configuration (no API call, no cost)",
    )
    args = parser.parse_args()

    if args.platform and not platforms.get_platform(args.platform):
        parser.error(
            f"unknown platform {args.platform!r} "
            f"(valid: {', '.join(platforms.platform_keys())})"
        )

    solver = build_solver(args.platform or None)
    if args.sitekey:
        solver.sitekey = args.sitekey
    if args.url:
        solver.page_url = args.url
    if args.task_type:
        solver.task_type = args.task_type

    task_type = solver.resolve_task_type(solver.sitekey)

    print("CAPTCHA configuration")
    print(f"  platform      : {args.platform or '(global)'}")
    print(f"  service       : {solver.service or '(disabled)'}")
    print(f"  api key       : {mask(solver.api_key)}")
    print(f"  site key      : {solver.sitekey or '(missing)'}")
    print(f"  page url      : {solver.page_url}")
    print(f"  task type     : {task_type}")
    print(f"  api base      : {solver.capsolver_api_base} (CapSolver only)")
    print(f"  timeout       : {solver.timeout}s (poll every {solver.poll_interval}s)")
    print(
        "\nNote: solving here only proves that the provider returns a token. "
        "SheerID validates the token separately and may still reject it "
        "(invalidCaptchaToken)."
    )

    if not solver.is_enabled():
        print(
            "\nSolver is NOT enabled. Set CAPTCHA_SERVICE, the matching API key "
            "(e.g. CAPSOLVER_API_KEY) and SHEERID_CAPTCHA_SITEKEY in .env.",
            file=sys.stderr,
        )
        return 2

    if args.dry_run:
        print("\nDry run: no API call was made.")
        return 0

    print(f"\nCalling the {solver.service} API (this may take up to {solver.timeout}s)...")
    token = solver.solve_hcaptcha()
    solver.close()

    if not token:
        print("FAILED: the service did not return a token (see the log above).", file=sys.stderr)
        return 1

    print(f"OK: received a token of {len(token)} characters: {token[:12]}...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
