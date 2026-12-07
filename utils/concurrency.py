"""Concurrency Control Utilities"""
import asyncio
import logging
import os
from typing import Dict

import psutil

logger = logging.getLogger(__name__)


def _env_int(name: str) -> int:
    """Read a positive integer from the environment (0 when unset/invalid)."""
    raw = os.getenv(name)
    if not raw:
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid %s=%r", name, raw)
        return 0
    return value if value > 0 else 0


def _calculate_max_concurrency() -> int:
    """Calculate maximum total concurrency from CPU count and RAM."""
    override = _env_int("VERIFY_MAX_CONCURRENCY")
    if override:
        logger.info("Using VERIFY_MAX_CONCURRENCY=%s", override)
        return override
    try:
        cpu_count = psutil.cpu_count() or 4
        memory_gb = psutil.virtual_memory().total / (1024 ** 3)

        cpu_based = cpu_count * 4
        memory_based = int(memory_gb * 2)

        max_concurrent = min(cpu_based, memory_based)
        max_concurrent = max(10, min(max_concurrent, 100))

        logger.info(
            "System resources: CPU=%s, Memory=%.1fGB, max_concurrency=%s",
            cpu_count,
            memory_gb,
            max_concurrent,
        )
        return max_concurrent
    except Exception as e:
        logger.warning("Failed to inspect system resources: %s; using default", e)
        return 20


_base_concurrency = _calculate_max_concurrency()

_KNOWN_VERIFICATION_TYPES = (
    "gemini_one_pro",
    "chatgpt_teacher_k12",
    "spotify_student",
    "youtube_student",
    "bolt_teacher",
    "chatgpt_military",
)

# Lazily create semaphores so they bind to the active event loop
_verification_semaphores: Dict[str, asyncio.Semaphore] = {}
_per_type_limits: Dict[str, int] = {}


def _default_limit_for(verification_type: str) -> int:
    """Return the concurrency limit for a verification type.

    The limit can be pinned per type with ``VERIFY_CONCURRENCY_<TYPE>``
    (for example ``VERIFY_CONCURRENCY_SPOTIFY_STUDENT=4``).
    """
    override = _env_int(f"VERIFY_CONCURRENCY_{verification_type.upper()}")
    if override:
        return override
    divisor = 5 if verification_type in _KNOWN_VERIFICATION_TYPES else 3
    return max(1, _base_concurrency // divisor)


def get_verification_semaphore(verification_type: str) -> asyncio.Semaphore:
    """Return the semaphore for a given verification type."""
    semaphore = _verification_semaphores.get(verification_type)

    if semaphore is None:
        limit = _per_type_limits.get(verification_type) or _default_limit_for(verification_type)
        semaphore = asyncio.Semaphore(limit)
        _verification_semaphores[verification_type] = semaphore
        _per_type_limits[verification_type] = limit
        logger.info(
            "Created semaphore for %s: limit=%s",
            verification_type,
            limit,
        )

    return semaphore


def get_concurrency_stats() -> Dict[str, Dict[str, int]]:
    """Return current concurrency limit and usage per verification type."""
    stats = {}
    for vtype, semaphore in _verification_semaphores.items():
        limit = _per_type_limits.get(vtype, _default_limit_for(vtype))
        try:
            available = semaphore._value if hasattr(semaphore, "_value") else limit
            in_use = max(0, limit - available)
        except Exception:
            available = 0
            in_use = 0

        stats[vtype] = {
            "limit": limit,
            "in_use": in_use,
            "available": available,
        }

    return stats


async def monitor_system_load() -> Dict[str, float]:
    """Sample current CPU and memory usage."""
    try:
        cpu_percent = psutil.cpu_percent(interval=0.1)
        memory_percent = psutil.virtual_memory().percent

        return {
            "cpu_percent": cpu_percent,
            "memory_percent": memory_percent,
            "concurrency_limit": _base_concurrency,
        }
    except Exception as e:
        logger.error("Failed to sample system load: %s", e)
        return {
            "cpu_percent": 0.0,
            "memory_percent": 0.0,
            "concurrency_limit": _base_concurrency,
        }


def adjust_concurrency_limits(multiplier: float = 1.0):
    """Adjust per-type concurrency limits by a clamped multiplier (0.5-2.0)."""
    global _verification_semaphores, _per_type_limits, _base_concurrency

    multiplier = max(0.5, min(multiplier, 2.0))

    new_base = max(10, min(int(_base_concurrency * multiplier), 100))
    _base_concurrency = new_base
    new_limit = max(5, min(new_base // 3, 50))

    logger.info(
        "Adjusting concurrency limits: multiplier=%s, new_base=%s, per_type=%s",
        multiplier,
        new_base,
        new_limit,
    )

    for vtype in list(_verification_semaphores.keys()):
        _per_type_limits[vtype] = new_limit
        _verification_semaphores[vtype] = asyncio.Semaphore(new_limit)


_monitor_task = None


async def start_load_monitoring(interval: float = 60.0):
    """Start background load monitoring task."""
    global _monitor_task

    if _monitor_task is not None:
        return

    async def monitor_loop():
        while True:
            try:
                await asyncio.sleep(interval)

                load_info = await monitor_system_load()
                cpu = load_info["cpu_percent"]
                memory = load_info["memory_percent"]

                logger.info("System load: CPU=%.1f%%, Memory=%.1f%%", cpu, memory)

                if cpu > 80 or memory > 85:
                    adjust_concurrency_limits(0.7)
                    logger.warning("High system load detected; reducing concurrency limits")
                elif cpu < 40 and memory < 60:
                    adjust_concurrency_limits(1.2)
                    logger.info("Low system load; increasing concurrency limits")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Load monitoring error: %s", e)

    _monitor_task = asyncio.create_task(monitor_loop())
    logger.info("Load monitoring started: interval=%ss", interval)


async def stop_load_monitoring():
    """Stop background load monitoring task."""
    global _monitor_task

    if _monitor_task is not None:
        _monitor_task.cancel()
        try:
            await _monitor_task
        except asyncio.CancelledError:
            pass
        _monitor_task = None
        logger.info("Load monitoring stopped")
