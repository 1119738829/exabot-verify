"""Run blocking Playwright sync code while an asyncio loop is running.

The Playwright sync API refuses to start when an event loop runs in the same
thread: "It looks like you are using Playwright Sync API inside the asyncio
loop." A fresh worker thread has no loop, so the sync API works there.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, TypeVar

T = TypeVar("T")


def run_blocking(func: Callable[[], T]) -> T:
    """Call ``func`` here, or in one worker thread when a loop is running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return func()
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(func).result()
