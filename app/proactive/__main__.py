"""Run the proactive worker: `python -m app.proactive`. Stops cleanly on Ctrl+C / SIGTERM."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sys

from app.container import build
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.proactive.worker import Worker


async def main() -> int:
    settings = get_settings()
    setup_logging(settings.log_level)
    logger = get_logger("proactive")
    if not settings.proactive_enabled:
        logger.warning("PROACTIVE_ENABLED is false; nothing to do")
        return 0
    container = build(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows: Ctrl+C raises KeyboardInterrupt instead
            loop.add_signal_handler(sig, stop.set)
    try:
        await Worker(container).run(stop)
    finally:
        await container.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(0)
