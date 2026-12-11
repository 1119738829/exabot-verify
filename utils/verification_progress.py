"""Attempt-local, best-effort progress for synchronous verification workers."""
import asyncio
import logging
import time
from contextvars import ContextVar

_sink = ContextVar("verification_progress_sink", default=None)
logger = logging.getLogger(__name__)

# A status message is edited in place. Telegram limits how often one message can
# be edited, so the heartbeat speaks only when the screen has been quiet.
HEARTBEAT_SECONDS = 20.0
# The chat keeps the "typing…" mark while a run works, so the bot never looks
# idle during a slow SheerID call.
TYPING_SECONDS = 4.0


def report(stage: str) -> None:
    """Publish only fixed stage descriptions, never request or response data."""
    sink = _sink.get()
    if sink is not None:
        sink(stage)


async def run_with_progress(
    work,
    edit,
    heartbeat_seconds: float = HEARTBEAT_SECONDS,
    keep_typing=None,
):
    """Run a blocking operation; serialize message edits on the owning event loop.

    Stages published by the worker are shown as they happen, each one once. When
    SheerID is slow, a heartbeat keeps the status message honest about the
    elapsed time instead of leaving the last stage on screen indefinitely.
    """
    loop = asyncio.get_running_loop()
    stages = asyncio.Queue()
    started = time.monotonic()
    last_shown_at = [started]
    edit_failures = [0]

    async def display():
        last_text = None
        while (stage := await stages.get()) is not None:
            if stage == last_text:
                continue
            try:
                await edit(stage)
                last_text = stage
            except Exception as exc:
                # One warning is enough: a deleted message must not fill the log.
                edit_failures[0] += 1
                if edit_failures[0] == 1:
                    logger.warning(
                        "Verification progress edit failed (%s); later edits are silent",
                        exc,
                    )
            finally:
                last_shown_at[0] = time.monotonic()

    async def heartbeat():
        while True:
            await asyncio.sleep(heartbeat_seconds)
            if time.monotonic() - last_shown_at[0] < heartbeat_seconds:
                continue
            elapsed = int(time.monotonic() - started)
            stages.put_nowait(
                f"Still working — {elapsed}s elapsed; SheerID has not sent the next result yet."
            )

    async def typing():
        while True:
            try:
                await keep_typing()
            except Exception:
                # A chat that refuses the action must not stop the run.
                return
            await asyncio.sleep(TYPING_SECONDS)

    display_task = asyncio.create_task(display())
    heartbeat_task = asyncio.create_task(heartbeat())
    typing_task = asyncio.create_task(typing()) if keep_typing else None
    # to_thread copies the caller's context. Cached solver clients can report
    # to this invocation without retaining a Telegram message or event loop.
    token = _sink.set(lambda stage: loop.call_soon_threadsafe(stages.put_nowait, stage))
    try:
        return await asyncio.to_thread(work)
    finally:
        _sink.reset(token)
        heartbeat_task.cancel()
        if typing_task is not None:
            typing_task.cancel()
        stages.put_nowait(None)
        await display_task  # never let a late progress edit overwrite the result
