"""Central payment process: credit packages, orders and payment providers.

This module is the single source of truth for:

* which credit packages can be bought (id, display name, credits, price),
* how the effective package list is resolved,
* which payment provider is active and how ready it is.

Three providers are supported:

``stars``
    Telegram Stars (currency ``XTR``). Invoices are sent with
    ``Message.reply_invoice`` using ``currency="XTR"`` and **no provider token** -
    Telegram handles the payment. This is the digitals-goods compliant way to
    sell credits inside a bot (see https://core.telegram.org/bots/payments-stars).
``telegram``
    Classic Telegram Payments with a provider token from @BotFather (fiat).
``manual``
    The bot only shows payment instructions; an admin settles the order with
    ``/confirmorder``.

Package resolution order (first match wins):

1. Runtime override - stored in the database and applied with ``/setpackages``
   (takes effect immediately, no restart required).
2. Environment variable - ``PAYMENT_PACKAGES`` (JSON list, see ``env.example``).
3. Built-in defaults - :data:`DEFAULT_PACKAGES`.

Fiat prices are integers in the minor unit of the configured currency (cents for
USD/EUR), exactly like the Telegram Payments API expects. Telegram Stars are a
separate, optional ``"stars"`` price per package: Stars are **not** minor units -
``50`` means 50 Stars - so ``format_price`` renders them as ``50 ⭐``.

Order rows and order state transitions live in ``database_mysql.py``; the result
codes returned by those helpers are defined here so both layers share one
vocabulary.
"""
import json
import logging
import os
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Order statuses stored in payment_orders.status
STATUS_PENDING = "pending"
STATUS_PAID = "paid"
STATUS_CANCELLED = "cancelled"
STATUS_REFUNDED = "refunded"

# Result codes returned by the order transition helpers in database_mysql.py
RESULT_GRANTED = "granted"
RESULT_ALREADY_PAID = "already_paid"
RESULT_NOT_PENDING = "not_pending"
RESULT_NOT_FOUND = "not_found"
RESULT_INSUFFICIENT = "insufficient"
RESULT_ERROR = "error"

# Payment providers
PROVIDER_STARS = "stars"
PROVIDER_TELEGRAM = "telegram"
PROVIDER_MANUAL = "manual"
PROVIDER_DISABLED = "disabled"

# Providers that use a Telegram invoice (and therefore the pre-checkout /
# successful-payment flow handled by the bot itself)
INVOICE_PROVIDERS = (PROVIDER_STARS, PROVIDER_TELEGRAM)

PROVIDER_ALIASES = {
    "stars": PROVIDER_STARS,
    "star": PROVIDER_STARS,
    "telegram_stars": PROVIDER_STARS,
    "tg_stars": PROVIDER_STARS,
    "xtr": PROVIDER_STARS,
    "telegram": PROVIDER_TELEGRAM,
    "telegram_payments": PROVIDER_TELEGRAM,
    "tg": PROVIDER_TELEGRAM,
    "manual": PROVIDER_MANUAL,
    "bank": PROVIDER_MANUAL,
    "crypto": PROVIDER_MANUAL,
    "offsite": PROVIDER_MANUAL,
    "": PROVIDER_DISABLED,
    "none": PROVIDER_DISABLED,
    "off": PROVIDER_DISABLED,
    "disabled": PROVIDER_DISABLED,
}

# Telegram Stars currency code and the user facing glyph
STARS_CURRENCY = "XTR"
STARS_SYMBOL = "⭐"

# Fallback conversion used when a package does not define an explicit "stars"
# price: 1 unit of PAYMENT_CURRENCY = N Stars. Telegram sells Stars at roughly
# $0.013-0.02 each, 50/USD is a conservative default - override it in .env or
# set the price per package with {"id": ..., "stars": 75}.
DEFAULT_STARS_PER_USD = 50

# Database settings key holding the runtime package override
PACKAGES_SETTING_KEY = "PAYMENT_PACKAGES"

# Constraints for user supplied packages
PACKAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")
MAX_PACKAGES = 20
MAX_CREDITS = 1_000_000
MAX_PRICE = 100_000_000  # minor units
MAX_STARS = 1_000_000  # Telegram Stars per order (sanity limit)

# Shown when an admin asks for the /setpackages format
PACKAGES_EXAMPLE = (
    '[{"id": "starter", "name": "Starter pack", "credits": 5, "price": 100, "stars": 50}]'
)

DEFAULT_PACKAGES: List[Dict[str, Any]] = [
    {"id": "starter", "name": "Starter pack", "credits": 5, "price": 100, "stars": 50},
    {"id": "basic", "name": "Basic pack", "credits": 15, "price": 250, "stars": 125},
    {"id": "pro", "name": "Pro pack", "credits": 40, "price": 500, "stars": 250},
]


def normalize_provider(value: Optional[str]) -> str:
    """Return the canonical payment provider name for a value."""
    key = (value or "").strip().lower()
    provider = PROVIDER_ALIASES.get(key)
    if provider is None:
        logger.warning("Unknown payment provider %r; payments are disabled", value)
        return PROVIDER_DISABLED
    return provider


def get_provider() -> str:
    """Return the configured payment provider."""
    raw = os.getenv("PAYMENT_PROVIDER")
    if raw is None:
        return PROVIDER_MANUAL
    return normalize_provider(raw)


def is_stars_provider(provider: Optional[str] = None) -> bool:
    """Return True when *provider* (default: the configured one) uses Stars."""
    return (provider or get_provider()) == PROVIDER_STARS


def is_stars_order(order: Any) -> bool:
    """Return True when a payment order row was paid with Telegram Stars."""
    if not isinstance(order, dict):
        return False
    provider = str(order.get("provider") or "").strip().lower()
    currency = str(order.get("currency") or "").strip().upper()
    return provider == PROVIDER_STARS or currency == STARS_CURRENCY


def get_stars_per_usd() -> int:
    """Return how many Telegram Stars one unit of the currency is worth."""
    raw = os.getenv("PAYMENT_STARS_PER_USD")
    if raw is None or not str(raw).strip():
        return DEFAULT_STARS_PER_USD
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid PAYMENT_STARS_PER_USD=%r", raw)
        return DEFAULT_STARS_PER_USD
    if value <= 0 or value > MAX_STARS:
        logger.warning("Ignoring out of range PAYMENT_STARS_PER_USD=%r", raw)
        return DEFAULT_STARS_PER_USD
    return value


def derive_stars_price(price: Any) -> int:
    """Return the Stars price derived from a minor-unit fiat price.

    ``100`` (USD 1.00) with the default rate of 50 becomes ``50`` Stars.
    """
    try:
        minor = int(price)
    except (TypeError, ValueError):
        return 1
    if minor <= 0:
        return 1
    stars = round(minor / 100 * get_stars_per_usd())
    return max(1, min(int(stars), MAX_STARS))


def get_currency() -> str:
    """Return the configured payment currency (ISO 4217)."""
    value = (os.getenv("PAYMENT_CURRENCY") or "USD").strip().upper()
    if not CURRENCY_PATTERN.match(value):
        logger.warning("Ignoring invalid PAYMENT_CURRENCY=%r; using USD", value)
        return "USD"
    return value


def get_payment_token() -> str:
    """Return the Telegram Payments provider token (secret, never log it)."""
    return (os.getenv("TELEGRAM_PAYMENT_TOKEN") or "").strip()


def get_payment_instructions() -> str:
    """Return the payment instructions shown for the manual provider."""
    return (os.getenv("PAYMENT_INSTRUCTIONS") or "").strip()


def is_payment_ready(provider: Optional[str] = None) -> bool:
    """Return True when users can start a payment with the active provider."""
    provider = provider or get_provider()
    if provider == PROVIDER_STARS:
        # Telegram Stars needs no provider token: every bot can charge Stars.
        return True
    if provider == PROVIDER_TELEGRAM:
        return bool(get_payment_token())
    return provider == PROVIDER_MANUAL


def _normalize_package(entry: Any) -> Optional[Dict[str, Any]]:
    """Return a normalized package dict, or None when the entry is invalid."""
    if not isinstance(entry, dict):
        logger.warning("Ignoring package entry that is not an object: %r", type(entry).__name__)
        return None

    package_id = str(entry.get("id") or "").strip()
    if not PACKAGE_ID_PATTERN.match(package_id):
        logger.warning("Ignoring package with invalid id %r", entry.get("id"))
        return None

    try:
        credits = int(entry.get("credits"))
        price = int(entry.get("price"))
    except (TypeError, ValueError):
        logger.warning("Ignoring package %s with non numeric credits/price", package_id)
        return None

    if not 0 < credits <= MAX_CREDITS:
        logger.warning("Ignoring package %s with invalid credits %s", package_id, credits)
        return None
    if not 0 < price <= MAX_PRICE:
        logger.warning("Ignoring package %s with invalid price %s", package_id, price)
        return None

    # Optional explicit Telegram Stars price; derived from the fiat price when
    # it is missing so every package can be sold both ways.
    raw_stars = entry.get("stars")
    if raw_stars is None or (isinstance(raw_stars, str) and not raw_stars.strip()):
        stars = derive_stars_price(price)
    else:
        try:
            stars = int(raw_stars)
        except (TypeError, ValueError):
            logger.warning(
                "Ignoring the Stars price of package %s (%r); deriving it instead",
                package_id,
                raw_stars,
            )
            stars = derive_stars_price(price)
        else:
            if not 0 < stars <= MAX_STARS:
                logger.warning(
                    "Ignoring the Stars price of package %s (%s); deriving it instead",
                    package_id,
                    stars,
                )
                stars = derive_stars_price(price)

    name = str(entry.get("name") or package_id).strip()[:64] or package_id
    return {
        "id": package_id,
        "name": name,
        "credits": credits,
        "price": price,
        "stars": stars,
    }


def normalize_packages(raw: Any) -> List[Dict[str, Any]]:
    """Return the valid packages found in *raw* (a JSON string or a list).

    Invalid entries are dropped (with a warning) so one bad entry can never
    break the whole payment flow.
    """
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return []
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("Package list is not valid JSON")
            return []

    if not isinstance(raw, list):
        logger.warning("Package list must be a JSON list of package objects")
        return []

    packages: List[Dict[str, Any]] = []
    seen = set()
    for entry in raw:
        package = _normalize_package(entry)
        if not package or package["id"] in seen:
            continue
        seen.add(package["id"])
        packages.append(package)
        if len(packages) >= MAX_PACKAGES:
            break
    return packages


def parse_packages(text: str) -> List[Dict[str, Any]]:
    """Parse an admin supplied package list (used by /setpackages).

    Raises ``ValueError`` with a readable reason when the input is unusable.
    """
    try:
        raw = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError(
            f"not valid JSON. Example: /setpackages {PACKAGES_EXAMPLE}"
        )
    if not isinstance(raw, list):
        raise ValueError("must be a JSON list of packages")
    packages = normalize_packages(raw)
    if not packages:
        raise ValueError(
            "contains no valid package. Each package needs an id, credits and price. "
            f"Example: /setpackages {PACKAGES_EXAMPLE}"
        )
    return packages


def _resolve_packages(db: Any = None) -> Tuple[List[Dict[str, Any]], str]:
    """Resolve the effective package list and its source.

    Returns ``(packages, source)`` where source is one of ``override``,
    ``env`` or ``default``.
    """
    if db is not None:
        raw = None
        try:
            raw = db.get_setting(PACKAGES_SETTING_KEY)
        except Exception as e:
            logger.warning("Failed to read the stored package list: %s", e)
        if raw:
            packages = normalize_packages(raw)
            if packages:
                return packages, "override"
            logger.warning("Ignoring invalid stored package list; using fallback")

    env_raw = (os.getenv("PAYMENT_PACKAGES") or "").strip()
    if env_raw:
        packages = normalize_packages(env_raw)
        if packages:
            return packages, "env"
        logger.warning("Ignoring invalid PAYMENT_PACKAGES; using defaults")

    return normalize_packages(DEFAULT_PACKAGES), "default"


def get_packages(db: Any = None) -> List[Dict[str, Any]]:
    """Return the effective credit packages."""
    return _resolve_packages(db)[0]


def get_packages_source(db: Any = None) -> str:
    """Return where the effective package list comes from."""
    return _resolve_packages(db)[1]


def get_package(package_id: str, db: Any = None) -> Optional[Dict[str, Any]]:
    """Return a single package by id (case insensitive), or None."""
    needle = (package_id or "").strip().lower()
    if not needle:
        return None
    for package in get_packages(db=db):
        if package["id"].lower() == needle:
            return package
    return None


def generate_order_id() -> str:
    """Return a new unique payment order id."""
    return "PAY-" + secrets.token_hex(5).upper()


def format_price(amount: Any, currency: str = "") -> str:
    """Format an integer amount, e.g. 250 USD -> ``USD 2.50``.

    Telegram Stars (``XTR``) amounts are not minor units - 250 is 250 Stars - so
    they are rendered as ``250 ⭐`` instead of ``XTR 2.50``.
    """
    currency = (currency or get_currency() or "").upper()
    try:
        value = int(amount)
    except (TypeError, ValueError):
        return f"{currency} ?".strip()
    if currency == STARS_CURRENCY:
        return f"{value} {STARS_SYMBOL}"
    return f"{currency} {value / 100:.2f}"


def get_order_amount(
    package: Dict[str, Any], provider: Optional[str] = None
) -> Tuple[int, str]:
    """Return ``(amount, currency)`` to charge for *package* with *provider*."""
    provider = provider or get_provider()
    if provider == PROVIDER_STARS:
        return int(package.get("stars") or derive_stars_price(package["price"])), STARS_CURRENCY
    return int(package["price"]), get_currency()


def get_package_price_text(
    package: Dict[str, Any], provider: Optional[str] = None
) -> str:
    """Return the price of *package* formatted for *provider*."""
    amount, currency = get_order_amount(package, provider)
    return format_price(amount, currency)


# Telegram's limits for invoice fields (Bot API: sendInvoice)
MAX_TITLE_LEN = 32
MAX_DESCRIPTION_LEN = 255
MAX_LABEL_LEN = 32
MAX_PAYLOAD_LEN = 128


def _truncate(text: Any, limit: int) -> str:
    """Shorten *text* to *limit* characters (Telegram rejects longer values)."""
    value = str(text)
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)] + "…"


def _invoice_title(package: Dict[str, Any]) -> str:
    """Return an invoice title that respects Telegram's 32 character limit."""
    return _truncate(f"ExaBot credits - {package['name']}", MAX_TITLE_LEN)


def _invoice_description(package: Dict[str, Any]) -> str:
    """Return an invoice description that respects Telegram's 255 character limit."""
    return _truncate(
        f"{package['credits']} credit(s) for SheerID verifications",
        MAX_DESCRIPTION_LEN,
    )


def _price_label(package: Dict[str, Any]) -> str:
    """Return the price label (Telegram allows at most 32 characters)."""
    return _truncate(f"{package['credits']} credit(s)", MAX_LABEL_LEN)


def build_stars_invoice_kwargs(
    package: Dict[str, Any], order_id: str
) -> Dict[str, Any]:
    """Return the ``reply_invoice`` kwargs for a Telegram Stars invoice.

    Telegram Stars invoices need no ``provider_token`` (Bot API 7.4+): the
    currency is ``XTR`` and the amounts are plain Stars. ``provider_token`` is
    sent as an empty string - the documented value for Stars - so this also
    works with python-telegram-bot versions that still declare the argument.
    """
    from telegram import LabeledPrice  # local import keeps helpers dependency free

    stars = int(package["stars"])
    return {
        "title": _invoice_title(package),
        "description": _invoice_description(package),
        "payload": _truncate(order_id, MAX_PAYLOAD_LEN),
        "provider_token": "",  # Stars need no provider token
        "currency": STARS_CURRENCY,
        "prices": [LabeledPrice(label=_price_label(package), amount=stars)],
    }


def build_invoice_kwargs(
    package: Dict[str, Any],
    order_id: str,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Return the keyword arguments for ``Message.reply_invoice``."""
    provider = provider or get_provider()
    if provider == PROVIDER_STARS:
        return build_stars_invoice_kwargs(package, order_id)

    from telegram import LabeledPrice  # local import keeps helpers dependency free

    currency = get_currency()
    return {
        "title": _invoice_title(package),
        "description": _invoice_description(package),
        "payload": _truncate(order_id, MAX_PAYLOAD_LEN),
        "provider_token": get_payment_token(),
        "currency": currency,
        "prices": [
            LabeledPrice(label=_price_label(package), amount=int(package["price"]))
        ],
    }


def describe_packages(
    packages: Optional[List[Dict[str, Any]]] = None,
    db: Any = None,
    provider: Optional[str] = None,
) -> str:
    """Build the user facing package listing."""
    provider = provider or get_provider()
    if packages is None:
        packages = get_packages(db=db)

    lines = ["🛒 Credit packages", ""]
    if not packages:
        lines.append("No credit package is configured. Please contact the administrator.")
        return "\n".join(lines)

    for package in packages:
        lines.append(
            f"• {package['name']} - /buy {package['id']}\n"
            f"   {package['credits']} credit(s) - "
            f"{get_package_price_text(package, provider)}"
        )
    lines.append("")
    if provider == PROVIDER_STARS:
        lines.append("Payment method: Telegram Stars ⭐ (charged by Telegram).")
        lines.append("Buy a package with /buy <id> - the invoice opens in Telegram.")
    else:
        lines.append("Buy a package with /buy <id> and follow the payment instructions.")
    lines.append("Track your payments with /orders.")
    return "\n".join(lines)


def describe_payment_status(db: Any = None) -> Dict[str, Any]:
    """Return a status description of the payment process (used by /health)."""
    packages, source = _resolve_packages(db)
    provider = get_provider()
    return {
        "provider": provider,
        "currency": get_currency(),
        # Currency actually used by the active provider (XTR for Telegram Stars)
        "charge_currency": STARS_CURRENCY if provider == PROVIDER_STARS else get_currency(),
        "ready": is_payment_ready(provider),
        # Only flags - provider tokens are secrets and must never be shown
        "token_set": bool(get_payment_token()),
        "token_required": provider == PROVIDER_TELEGRAM,
        "instructions_set": bool(get_payment_instructions()),
        "packages": packages,
        "packages_source": source,
        # Telegram Stars configuration (never contains anything secret)
        "stars": {
            "enabled": provider == PROVIDER_STARS,
            "currency": STARS_CURRENCY,
            "per_usd": get_stars_per_usd(),
            "requires_token": False,
        },
    }
