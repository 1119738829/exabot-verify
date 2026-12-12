"""Run blocking Playwright sync code while an asyncio loop is running.

The Playwright sync API refuses to start when an event loop runs in the same
thread: "It looks like you are using Playwright Sync API inside the asyncio
loop." A fresh worker thread has no loop, so the sync API works there.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, TypeVar

T = TypeVar("T")


def _clear_loop() -> None:
    """Drop the thread's event loop so Playwright's sync API can start."""
    try:
        asyncio.set_event_loop(None)
    except Exception:
        pass


def run_blocking(func: Callable[[], T]) -> T:
    """Call ``func`` here, or in one worker thread when a loop is running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        _clear_loop()
        return func()

    def _worker():
        _clear_loop()
        return func()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_worker).result()
