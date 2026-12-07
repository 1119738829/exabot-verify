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
# Supported services: "2captcha", "anticaptcha", "capmonster", or "" for disabled
CAPTCHA_SERVICE = _get_env_str("CAPTCHA_SERVICE", "")
CAPTCHA_API_KEY = _get_env_str("CAPTCHA_API_KEY", "")
# Maximum time to wait for CAPTCHA solving (seconds)
CAPTCHA_SOLVE_TIMEOUT = _get_env_int("CAPTCHA_SOLVE_TIMEOUT", 120)
# CAPTCHA site key for SheerID (hCaptcha/Turnstile) - update if SheerID changes this
SHEERID_CAPTCHA_SITEKEY = _get_env_str("SHEERID_CAPTCHA_SITEKEY", "")
# SheerID verification page URL for CAPTCHA solving
SHEERID_CAPTCHA_PAGE_URL = _get_env_str(
    "SHEERID_CAPTCHA_PAGE_URL", "https://services.sheerid.com/verify/"
)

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
