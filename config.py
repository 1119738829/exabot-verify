"""Global Configuration - ExaBot-verify"""
import os
from dotenv import load_dotenv

# Load .env file
load_dotenv()


def _get_env_int(name: str, default: int) -> int:
    """Read an integer env var safely; fall back to default on invalid input."""
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _get_env_bool(name: str, default: bool = False) -> bool:
    """Read a boolean env var safely."""
    raw = os.getenv(name, str(default)).lower()
    return raw in ("true", "1", "yes", "on")


def _get_env_str(name: str, default: str = "") -> str:
    """Read a string env var safely."""
    return os.getenv(name, default)


# Telegram Bot configuration
BOT_TOKEN = _get_env_str("BOT_TOKEN", "")
CHANNEL_USERNAME = _get_env_str("CHANNEL_USERNAME", "pk_oa")
CHANNEL_URL = _get_env_str("CHANNEL_URL", "https://t.me/pk_oa")

# Admin configuration
ADMIN_USER_ID = _get_env_int("ADMIN_USER_ID", 123456789)

# Credits configuration
VERIFY_COST = _get_env_int("VERIFY_COST", 1)  # Credits deducted per verification
CHECKIN_REWARD = _get_env_int("CHECKIN_REWARD", 1)  # Daily check-in reward
INVITE_REWARD = _get_env_int("INVITE_REWARD", 2)  # Referral reward
REGISTER_REWARD = _get_env_int("REGISTER_REWARD", 1)  # Sign-up bonus

# Help link
HELP_NOTION_URL = _get_env_str(
    "HELP_NOTION_URL",
    "https://rhetorical-era-3f3.notion.site/dd78531dbac745af9bbac156b51da9cc",
)

# CAPTCHA solving service configuration (optional fallback)
# Supported services: "capsolver", "2captcha", "anticaptcha", "capmonster",
# or "" for disabled (users then have to pass a manual token).
CAPTCHA_SERVICE = _get_env_str("CAPTCHA_SERVICE", "")
CAPTCHA_API_KEY = _get_env_str("CAPTCHA_API_KEY", "")
# Service specific API keys (they take precedence over CAPTCHA_API_KEY).
# The runtime code reads these from the environment through utils/platforms.py;
# they are mirrored here so configuration is visible in one place.
CAPSOLVER_API_KEY = _get_env_str("CAPSOLVER_API_KEY", "")
ANTICAPTCHA_API_KEY = _get_env_str("ANTICAPTCHA_API_KEY", "")
CAPMONSTER_API_KEY = _get_env_str("CAPMONSTER_API_KEY", "")
TWOCAPTCHA_API_KEY = _get_env_str("TWOCAPTCHA_API_KEY", "")
# Maximum time to wait for CAPTCHA solving (seconds)
CAPTCHA_SOLVE_TIMEOUT = _get_env_int("CAPTCHA_SOLVE_TIMEOUT", 120)
# Delay between two solver polling requests (seconds)
CAPTCHA_SOLVE_INTERVAL = _get_env_int("CAPTCHA_SOLVE_INTERVAL", 2)
# CAPTCHA type: "auto" (detected from the site key), "hcaptcha", "turnstile" or "recaptcha"
# Per-platform overrides use CAPTCHA_TASK_TYPE_<PLATFORM> (see utils/platforms.py)
CAPTCHA_TASK_TYPE = _get_env_str("CAPTCHA_TASK_TYPE", "auto")
# reCAPTCHA v3 action name (required by CapSolver's ReCaptchaV3TaskProxyLess)
# Per-platform overrides use CAPTCHA_PAGE_ACTION_<PLATFORM>
CAPTCHA_PAGE_ACTION = _get_env_str("CAPTCHA_PAGE_ACTION", "verify")
# Optional CapSolver API base URL override (self-hosted proxy / tests)
CAPSOLVER_API_BASE = _get_env_str("CAPSOLVER_API_BASE", "https://api.capsolver.com")
# CAPTCHA site key for SheerID (hCaptcha/Turnstile) - update if SheerID changes this
SHEERID_CAPTCHA_SITEKEY = _get_env_str("SHEERID_CAPTCHA_SITEKEY", "")
# SheerID verification page URL for CAPTCHA solving
SHEERID_CAPTCHA_PAGE_URL = _get_env_str(
    "SHEERID_CAPTCHA_PAGE_URL", "https://services.sheerid.com/verify/"
)

# Optional HTTP proxy for every SheerID request (and the temporary mailboxes).
# A residential (non-datacenter) proxy reduces SheerID's fraudRulesReject rate,
# because datacenter IPs are distrusted. Format: http://user:pass@host:port or
# socks5://host:port. Leave empty to connect directly.
SHEERID_PROXY = _get_env_str("SHEERID_PROXY", "")
# Free, open-source proxy pool (utils/proxy_pool.py). Used only when
# SHEERID_PROXY is empty and the flag is on. Public proxies are datacenter
# IPs, so they are unstable and less trusted than a paid residential proxy.
SHEERID_PROXY_POOL = _get_env_bool("SHEERID_PROXY_POOL", False)

# Per-platform program IDs (override the defaults shipped in <platform>/config.py).
# Every platform can be rotated independently, e.g.:
#   SHEERID_PROGRAM_ID_ONE=67c8c14f5f17a83b745e3f82
#   SHEERID_PROGRAM_ID_K12=68d47554aa292d20b9bec8f7
#   SHEERID_PROGRAM_ID_SPOTIFY=63fd266996552d469aea40e1
#   SHEERID_PROGRAM_ID_BOLT=68cc6a2e64f55220de204448
#   SHEERID_PROGRAM_ID_YOUTUBE=633f45d7295c0551ab43b87a
#   SHEERID_PROGRAM_ID_MILITARY=68d47554aa292d20b9bec8f7
# Per-platform CAPTCHA overrides use the same suffix, e.g.
#   SHEERID_CAPTCHA_SITEKEY_SPOTIFY=..., CAPTCHA_SERVICE_SPOTIFY=capsolver

# Payment process configuration (buying credit packages).
# Provider: "stars" (Telegram Stars, currency XTR - no provider token needed),
# "telegram" (Telegram Payments with a provider token, fiat), "manual"
# (bank/crypto transfer that the admin confirms with /confirmorder) or "disabled".
# Telegram requires digital goods and services to be sold for Telegram Stars, so
# "stars" is the recommended value for this bot.
PAYMENT_PROVIDER = _get_env_str("PAYMENT_PROVIDER", "manual")
# Provider token from @BotFather (Telegram Payments) - only required for
# provider=telegram. Telegram Stars never uses it.
# It is a secret: it is never logged and never shown in bot replies.
TELEGRAM_PAYMENT_TOKEN = _get_env_str("TELEGRAM_PAYMENT_TOKEN", "")
# Currency for credit packages (ISO 4217, e.g. USD, EUR) - ignored by Telegram
# Stars, which always charges in XTR.
PAYMENT_CURRENCY = _get_env_str("PAYMENT_CURRENCY", "USD")
# How many Telegram Stars one unit of PAYMENT_CURRENCY is worth. It is used for
# packages that do not define an explicit "stars" price (see PAYMENT_PACKAGES).
PAYMENT_STARS_PER_USD = _get_env_int("PAYMENT_STARS_PER_USD", 50)
# Optional JSON list of credit packages (see env.example). Can also be changed at
# runtime with /setpackages - that override takes precedence.
PAYMENT_PACKAGES = _get_env_str("PAYMENT_PACKAGES", "")
# Payment details shown for the manual provider (bank account / crypto wallet)
PAYMENT_INSTRUCTIONS = _get_env_str("PAYMENT_INSTRUCTIONS", "")

# Database configuration
MYSQL_HOST = _get_env_str("MYSQL_HOST", "localhost")
MYSQL_PORT = _get_env_int("MYSQL_PORT", 3306)
MYSQL_USER = _get_env_str("MYSQL_USER", "exabot_user")
MYSQL_PASSWORD = _get_env_str("MYSQL_PASSWORD", "")
MYSQL_DATABASE = _get_env_str("MYSQL_DATABASE", "exabot_verify")

# Security: Mask sensitive values in logs
LOG_SENSITIVE_DATA = _get_env_bool("LOG_SENSITIVE_DATA", False)

# Validation
if not BOT_TOKEN:
    import logging

    logging.getLogger(__name__).warning(
        "BOT_TOKEN is not set. Set it in .env before starting the bot "
        "(only required at startup, not for imports/CLI tools/tests)."
    )

if ADMIN_USER_ID == 123456789:
    import logging

    logging.getLogger(__name__).warning(
        "ADMIN_USER_ID is using default value. Please set a real admin ID in .env"
    )
