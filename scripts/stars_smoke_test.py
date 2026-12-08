#!/usr/bin/env python3
"""Pre-flight check for the Telegram Stars (XTR) payment configuration.

This script never talks to Telegram: it only resolves the payment
configuration from ``.env``/the environment, prints the effective provider,
the credit packages (fiat **and** Stars prices) and the exact
``reply_invoice`` payload the bot would send - including the fact that a Stars
invoice carries **no provider token**.

A real Stars payment cannot be simulated outside Telegram, so the actual
payment dialog, the ``pre_checkout_query`` / ``successful_payment`` round trip
and the ``refundStarPayment`` call still have to be verified by hand with a real
bot, a real Telegram account and a real Stars balance (see README,
"Payment tests: what is mocked and what needs real Telegram").

Examples
--------

Show the configuration and the invoice payloads::

    python scripts/stars_smoke_test.py

Check one package only::

    python scripts/stars_smoke_test.py --package starter

Exit codes: ``0`` = the Stars configuration looks usable, ``1`` = Stars is
selected but something is missing, ``2`` = Stars is not the active provider.
"""
import argparse
import os
import sys
from pathlib import Path

# Make the repository importable when the script is executed directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils import payments  # noqa: E402  (loads .env on import)


def build_report(package_id: str = "") -> str:
    """Return a human readable report of the Telegram Stars configuration."""
    provider = payments.get_provider()
    status = payments.describe_payment_status()
    packages = status["packages"]

    lines = ["Telegram Stars (XTR) configuration", ""]
    lines.append(f"  provider          : {provider}")
    lines.append(f"  charge currency   : {status['charge_currency']}")
    lines.append(f"  fiat currency     : {status['currency']}")
    lines.append(f"  stars per {status['currency']}     : {status['stars']['per_usd']}")
    lines.append("  provider token    : not used by Telegram Stars")
    lines.append(
        f"  telegram token    : {'set' if status['token_set'] else 'missing'} "
        "(only needed for PAYMENT_PROVIDER=telegram)"
    )
    lines.append(f"  packages          : {len(packages)} [{status['packages_source']}]")
    lines.append("")

    selected = packages
    if package_id:
        package = payments.get_package(package_id)
        if not package:
            lines.append(f"Unknown package {package_id!r}.")
            return "\n".join(lines)
        selected = [package]

    for package in selected:
        stars = int(package.get("stars") or payments.derive_stars_price(package["price"]))
        preview_package = dict(package, stars=stars)
        kwargs = payments.build_stars_invoice_kwargs(preview_package, "PAY-EXAMPLE")
        prices = ", ".join(
            f"{price.label} = {price.amount}" for price in kwargs["prices"]
        )
        lines.append(f"• {package['id']} ({package['name']})")
        lines.append(f"    credits        : {package['credits']}")
        lines.append(f"    fiat price     : {payments.format_price(package['price'])}")
        lines.append(f"    stars price    : {stars} ⭐")
        lines.append(f"    invoice title  : {kwargs['title']}")
        lines.append(f"    invoice currency: {kwargs['currency']}")
        lines.append(f"    invoice provider_token: {kwargs['provider_token']!r} (empty on purpose)")
        lines.append(f"    invoice prices : {prices}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Pre-flight check for Telegram Stars payments (no API calls)"
    )
    parser.add_argument(
        "--package",
        default="",
        help="Only inspect this package id (default: every package)",
    )
    args = parser.parse_args()

    sys.stdout.write(build_report(args.package))

    provider = payments.get_provider()
    if provider != payments.PROVIDER_STARS:
        print(
            f"Telegram Stars is not the active provider (PAYMENT_PROVIDER={provider!r}). "
            "Set PAYMENT_PROVIDER=stars in .env to sell credits for Stars.",
            file=sys.stderr,
        )
        return 2

    if not payments.is_payment_ready():
        print(
            "The Stars configuration is not usable - check the packages above.",
            file=sys.stderr,
        )
        return 1

    print(
        "Configuration OK. A real invoice can only be sent from the running bot; "
        "verify the payment and the refund by hand (see README)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
