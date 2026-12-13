"""Fire-and-forget work that must not hold up a request (sending email, for example)."""
import asyncio
import logging

_background: set = set()


def in_background(coro) -> None:
    """Run a coroutine without making the request wait; a failure is logged, never raised."""
    async def _run():
        try:
            await coro
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).warning("Background task failed: %s", e)
    task = asyncio.ensure_future(_run())
    _background.add(task)
    task.add_done_callback(_background.discard)
