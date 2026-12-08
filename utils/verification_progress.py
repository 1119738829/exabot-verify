"""Attempt-local, best-effort progress for synchronous verification workers."""
import asyncio
import logging
import time
from contextvars import ContextVar

_sink = ContextVar("verification_progress_sink", default=None)
logger = logging.getLogger(__name__)


def report(stage: str) -> None:
    """Publish only fixed stage descriptions, never request or response data."""
    sink = _sink.get()
    if sink is not None:
        sink(stage)


async def run_with_progress(work, edit, heartbeat_seconds: float = 20.0):
    """Run a blocking operation; serialize message edits on the owning event loop.

    Stages published by the worker are shown as they happen. When SheerID is
    slow, a heartbeat keeps the status message honest about the elapsed time
    instead of leaving the last stage on screen indefinitely.
    """
    loop = asyncio.get_running_loop()
    stages = asyncio.Queue()
    started = time.monotonic()

    async def display():
        while (stage := await stages.get()) is not None:
            try:
                await edit(stage)
            except Exception:
                logger.warning("Verification progress edit failed")

    async def heartbeat():
        while True:
            await asyncio.sleep(heartbeat_seconds)
            elapsed = int(time.monotonic() - started)
            stages.put_nowait(
                f"Still working — {elapsed}s elapsed; SheerID has not sent the next result yet."
            )

    display_task = asyncio.create_task(display())
    heartbeat_task = asyncio.create_task(heartbeat())
    # to_thread copies the caller's context. Cached solver clients can report
    # to this invocation without retaining a Telegram message or event loop.
    token = _sink.set(lambda stage: loop.call_soon_threadsafe(stages.put_nowait, stage))
    try:
        return await asyncio.to_thread(work)
    finally:
        _sink.reset(token)
        heartbeat_task.cancel()
        stages.put_nowait(None)
        await display_task  # never let a late progress edit overwrite the result
