"""Central platform registry for SheerID verification targets.

This module is the single source of truth for:

* which platforms the bot supports (command, display name, module),
* the SheerID ``programId`` used by each platform,
* per-platform CAPTCHA settings (site key, page URL, solving service).

Program ID resolution order (first match wins):

1. Runtime override - stored in the database and applied with ``/setprogram``
   (takes effect immediately, no restart required).
2. Environment variable - ``SHEERID_PROGRAM_ID_<SUFFIX>`` (see ``env.example``).
3. Default value shipped in the platform module's ``config.py``.

Every platform can be configured independently, so a SheerID program rotation
only requires changing one environment variable (or one admin command).
"""
import importlib
import logging
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

try:  # pragma: no cover - dotenv is an optional convenience at import time
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

logger = logging.getLogger(__name__)

# SheerID program IDs are 24 character hexadecimal strings
PROGRAM_ID_PATTERN = re.compile(r"^[0-9a-f]{24}$", re.IGNORECASE)

# Canonical names for the CAPTCHA solving services (aliases point to the same
# service so CAPTCHA_SERVICE=capsolver.com behaves like CAPTCHA_SERVICE=capsolver)
SERVICE_ALIASES = {
    "capsolver": "capsolver",
    "capsolver.com": "capsolver",
    "2captcha": "2captcha",
    "2captcha.com": "2captcha",
    "rucaptcha": "2captcha",
    "anticaptcha": "anticaptcha",
    "anti-captcha": "anticaptcha",
    "anti_captcha": "anticaptcha",
    "capmonster": "capmonster",
    "capmonster.cloud": "capmonster",
}


def normalize_service(service: Optional[str]) -> str:
    """Return the canonical name of a CAPTCHA solving service."""
    value = (service or "").strip().lower()
    return SERVICE_ALIASES.get(value, value)


# Task types understood by the solver ("auto" detects from the site key).
VALID_TASK_TYPES = ("auto", "hcaptcha", "turnstile", "recaptcha")

# Canonical services that have an implementation in utils/captcha_solver.py.
SUPPORTED_CAPTCHA_SERVICES = frozenset(SERVICE_ALIASES.values())


# Service specific API key environment variables (they take precedence over the
# generic CAPTCHA_API_KEY). Kept next to the registry so every service is listed
# in exactly one place.
SERVICE_KEY_ENV_VARS = (
    ("CAPSOLVER_API_KEY", "capsolver"),
    ("TWOCAPTCHA_API_KEY", "2captcha"),
    ("ANTICAPTCHA_API_KEY", "anticaptcha"),
    ("CAPMONSTER_API_KEY", "capmonster"),
)


@dataclass(frozen=True)
class Platform:
    """Static description of a supported verification platform."""

    key: str
    command: str
    name: str
    module: str
    env_suffix: str
    # A closed offer cannot be verified any more. The command stays registered
    # so the user gets a clear answer instead of "unknown command".
    disabled: bool = False
    closed_note: str = ""

    @property
    def program_id_env(self) -> str:
        """Environment variable holding the program ID override."""
        return f"SHEERID_PROGRAM_ID_{self.env_suffix}"

    @property
    def sitekey_env(self) -> str:
        """Environment variable holding the CAPTCHA site key override."""
        return f"SHEERID_CAPTCHA_SITEKEY_{self.env_suffix}"

    @property
    def service_env(self) -> str:
        """Environment variable holding the CAPTCHA service override."""
        return f"CAPTCHA_SERVICE_{self.env_suffix}"

    @property
    def page_url_env(self) -> str:
        """Environment variable holding the CAPTCHA page URL override."""
        return f"SHEERID_CAPTCHA_PAGE_URL_{self.env_suffix}"


PLATFORMS: Dict[str, Platform] = {
    p.key: p
    for p in (
        Platform("one", "/verify", "Gemini One Pro", "one", "ONE"),
        Platform("k12", "/verify2", "ChatGPT Teacher K12", "k12", "K12"),
        Platform("spotify", "/verify3", "Spotify Student", "spotify", "SPOTIFY"),
        Platform(
            "bolt",
            "/verify4",
            "Bolt.new Teacher",
            "Boltnew",
            "BOLT",
            disabled=True,
            closed_note="Bolt.new closed this teacher offer, so its program ID no longer works.",
        ),
        Platform("youtube", "/verify5", "YouTube Student Premium", "youtube", "YOUTUBE"),
        Platform("military", "/verify6", "ChatGPT Military", "military", "MILITARY"),
    )
}

# Runtime overrides (populated from the database on startup and by /setprogram)
_overrides: Dict[str, str] = {}


def get_platform(key: str) -> Optional[Platform]:
    """Return the platform description for a key, or None.

    Accepts the platform key (``one``), the Telegram command (``/verify``)
    or the display name (``Gemini One Pro``).
    """
    if not key:
        return None
    needle = key.strip().lower().lstrip("/")
    platform = PLATFORMS.get(needle)
    if platform:
        return platform
    for candidate in PLATFORMS.values():
        if candidate.command.lstrip("/") == needle:
            return candidate
    for candidate in PLATFORMS.values():
        if candidate.name.lower() == needle:
            return candidate
    return None


def platform_keys() -> List[str]:
    """Return all known platform keys."""
    return list(PLATFORMS.keys())


def all_platforms() -> List[Platform]:
    """Return all known platforms."""
    return list(PLATFORMS.values())


def is_valid_program_id(program_id: Optional[str]) -> bool:
    """Return True when the given value looks like a SheerID program ID."""
    if not program_id or not isinstance(program_id, str):
        return False
    return bool(PROGRAM_ID_PATTERN.match(program_id.strip()))


def default_program_id(platform: Platform) -> str:
    """Return the program ID shipped in the platform module configuration."""
    try:
        module = importlib.import_module(f"{platform.module}.config")
    except Exception as e:  # pragma: no cover - defensive, module always exists
        logger.error("Failed to import %s.config: %s", platform.module, e)
        return ""
    value = getattr(module, "PROGRAM_ID", "") or ""
    return value.strip()


def set_program_override(key: str, program_id: str) -> bool:
    """Store a runtime program ID override for a platform.

    Returns True when the override was accepted.
    """
    platform = get_platform(key)
    if not platform:
        return False
    if not is_valid_program_id(program_id):
        logger.warning(
            "Rejected program ID override for %s: %r is not a 24 character hex string",
            platform.key,
            program_id,
        )
        return False
    _overrides[platform.key] = program_id.strip()
    logger.info("Program ID for %s updated to %s", platform.key, program_id.strip())
    return True


def clear_program_override(key: str) -> bool:
    """Remove a runtime program ID override."""
    platform = get_platform(key)
    if not platform:
        return False
    _overrides.pop(platform.key, None)
    return True


def get_program_override(key: str) -> Optional[str]:
    """Return the runtime program ID override for a platform (if any)."""
    platform = get_platform(key)
    if not platform:
        return None
    return _overrides.get(platform.key)


def resolve_program_id(key: str) -> Tuple[str, str]:
    """Resolve the effective program ID for a platform.

    Returns a ``(program_id, source)`` tuple where source is one of
    ``override``, ``env``, ``default`` or ``missing``.
    """
    platform = get_platform(key)
    if not platform:
        return "", "missing"

    override = _overrides.get(platform.key)
    if override:
        return override, "override"

    env_value = (os.getenv(platform.program_id_env) or "").strip()
    if env_value:
        if is_valid_program_id(env_value):
            return env_value, "env"
        logger.warning(
            "Ignoring invalid %s=%r (expected 24 hex characters); using default",
            platform.program_id_env,
            env_value,
        )

    default = default_program_id(platform)
    if default:
        return default, "default"
    return "", "missing"


def get_program_id(key: str) -> str:
    """Return the effective program ID for a platform (empty when unknown)."""
    return resolve_program_id(key)[0]


def get_captcha_service(key: Optional[str] = None) -> str:
    """Return the CAPTCHA solving service for a platform.

    Per-platform environment variables take precedence over the global
    ``CAPTCHA_SERVICE`` value.
    """
    platform = get_platform(key) if key else None
    if platform:
        value = (os.getenv(platform.service_env) or "").strip()
        if value:
            return normalize_service(value)
    return normalize_service(os.getenv("CAPTCHA_SERVICE"))


def normalize_task_type(value: Optional[str]) -> str:
    """Return a valid CAPTCHA task type (``auto`` when unset/invalid)."""
    task_type = (value or "auto").strip().lower()
    return task_type if task_type in VALID_TASK_TYPES else "auto"


def get_sitekey(key: Optional[str] = None) -> str:
    """Return the CAPTCHA site key for a platform."""
    platform = get_platform(key) if key else None
    if platform:
        value = (os.getenv(platform.sitekey_env) or "").strip()
        if value:
            return value
    return (os.getenv("SHEERID_CAPTCHA_SITEKEY") or "").strip()


def get_captcha_page_url(key: Optional[str] = None) -> str:
    """Return the CAPTCHA page URL for a platform."""
    platform = get_platform(key) if key else None
    if platform:
        value = (os.getenv(platform.page_url_env) or "").strip()
        if value:
            return value
    return (
        os.getenv("SHEERID_CAPTCHA_PAGE_URL")
        or "https://services.sheerid.com/verify/"
    ).strip()


def get_captcha_task_type(key: Optional[str] = None) -> str:
    """Return the configured CAPTCHA task type for a platform.

    Per-platform ``CAPTCHA_TASK_TYPE_<SUFFIX>`` wins over the global
    ``CAPTCHA_TASK_TYPE``. The value is normalised so a typo falls back to
    ``auto`` instead of sending an unsupported task type to the provider.
    """
    platform = get_platform(key) if key else None
    if platform:
        value = (os.getenv(f"CAPTCHA_TASK_TYPE_{platform.env_suffix}") or "").strip()
        if value:
            return normalize_task_type(value)
    return normalize_task_type(os.getenv("CAPTCHA_TASK_TYPE"))


def get_captcha_page_action(key: Optional[str] = None) -> str:
    """Return the reCAPTCHA v3 action for a platform.

    Per-platform ``CAPTCHA_PAGE_ACTION_<SUFFIX>`` wins over
    ``CAPTCHA_PAGE_ACTION`` and the historical ``verify`` default.
    """
    platform = get_platform(key) if key else None
    if platform:
        value = (
            os.getenv(f"CAPTCHA_PAGE_ACTION_{platform.env_suffix}") or ""
        ).strip()
        if value:
            return value
    return (os.getenv("CAPTCHA_PAGE_ACTION") or "verify").strip()


def captcha_service_env_names(service: str) -> Tuple[str, ...]:
    """Return the environment variables that can supply a service API key."""
    service = normalize_service(service)
    names = []
    if service:
        names.append(f"CAPTCHA_API_KEY_{service.upper().replace('-', '_')}")
        for env_name, env_service in SERVICE_KEY_ENV_VARS:
            if env_service == service:
                names.append(env_name)
    names.append("CAPTCHA_API_KEY")
    return tuple(names)


def get_api_key(service: str, platform_key: Optional[str] = None) -> str:
    """Return the API key for a CAPTCHA solving service.

    Resolution order:

    1. ``CAPTCHA_API_KEY_<PLATFORM>`` - per platform key (e.g. ``CAPTCHA_API_KEY_SPOTIFY``)
    2. service specific key - ``CAPSOLVER_API_KEY``, ``ANTICAPTCHA_API_KEY``,
       ``CAPMONSTER_API_KEY``, ``TWOCAPTCHA_API_KEY`` (or ``CAPTCHA_API_KEY_<SERVICE>``)
    3. ``CAPTCHA_API_KEY`` - generic key used as a last resort
    """
    service = normalize_service(service)

    platform = get_platform(platform_key) if platform_key else None
    if platform:
        platform_key_value = (
            os.getenv(f"CAPTCHA_API_KEY_{platform.env_suffix}") or ""
        ).strip()
        if platform_key_value:
            return platform_key_value

    if service:
        specific = os.getenv(f"CAPTCHA_API_KEY_{service.upper().replace('-', '_')}") or ""
        if specific.strip():
            return specific.strip()
        for env_name, env_service in SERVICE_KEY_ENV_VARS:
            if env_service == service:
                value = (os.getenv(env_name) or "").strip()
                if value:
                    return value
    return (os.getenv("CAPTCHA_API_KEY") or "").strip()


# Mapping between the verification type stored in the database and the platform
VERIFICATION_TYPE_TO_PLATFORM = {
    "gemini_one_pro": "one",
    "chatgpt_teacher_k12": "k12",
    "spotify_student": "spotify",
    "bolt_teacher": "bolt",
    "youtube_student": "youtube",
    "chatgpt_military": "military",
}


def platform_for_verification_type(verification_type: str) -> Optional[Platform]:
    """Return the platform matching a verification type."""
    key = VERIFICATION_TYPE_TO_PLATFORM.get((verification_type or "").strip().lower())
    return get_platform(key) if key else None


def is_captcha_ready(platform_key: Optional[str] = None) -> bool:
    """Return True when automatic CAPTCHA solving is fully configured.

    A configured service alone is not enough: the service must have an
    implementation and an API key and site key must resolve, otherwise every
    verification would silently fall back to a request without a token.
    """
    service = get_captcha_service(platform_key)
    return bool(
        service
        and service in SUPPORTED_CAPTCHA_SERVICES
        and get_api_key(service, platform_key)
        and get_sitekey(platform_key)
    )


def program_setting_key(platform: Platform) -> str:
    """Return the database settings key used for a platform program ID."""
    return platform.program_id_env


def sync_overrides_from_settings(settings: Dict[str, str]) -> int:
    """Load program ID overrides from database settings.

    Returns the number of valid overrides that were applied.
    """
    applied = 0
    for platform in all_platforms():
        value = (settings or {}).get(program_setting_key(platform))
        if value and is_valid_program_id(value):
            _overrides[platform.key] = value.strip()
            applied += 1
        elif value:
            logger.warning(
                "Ignoring invalid stored program ID for %s: %r", platform.key, value
            )
    return applied


def describe_platforms() -> List[Dict]:
    """Return a status description of every platform (used by /programs)."""
    descriptions: List[Dict] = []
    for platform in all_platforms():
        program_id, source = resolve_program_id(platform.key)
        service = get_captcha_service(platform.key)
        sitekey = get_sitekey(platform.key)
        descriptions.append(
            {
                "key": platform.key,
                "command": platform.command,
                "name": platform.name,
                "disabled": platform.disabled,
                "closed_note": platform.closed_note,
                "program_id": program_id,
                "program_id_source": source,
                "program_id_env": platform.program_id_env,
                "valid_program_id": is_valid_program_id(program_id),
                "captcha_service": service or "(disabled)",
                "captcha_service_supported": bool(
                    service and service in SUPPORTED_CAPTCHA_SERVICES
                ),
                "captcha_api_key_set": bool(
                    service and get_api_key(service, platform.key)
                ),
                "captcha_sitekey_set": bool(sitekey),
                "captcha_task_type": get_captcha_task_type(platform.key),
                "captcha_page_url": get_captcha_page_url(platform.key),
                "captcha_ready": is_captcha_ready(platform.key),
            }
        )
    return descriptions
