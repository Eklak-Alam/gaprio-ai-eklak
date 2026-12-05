"""The proactive worker: read events, debounce chat, run the pipeline, learn from outcomes.

Runs as its own process (`python -m app.proactive`), so a burst of events never slows Ask.
Concurrency is bounded; a transient failure leaves the entry unacknowledged so it is retried
(XAUTOCLAIM after a few minutes); a permanent one is acknowledged and counted.
"""

from __future__ import annotations

import asyncio
import os
import socket
import time
from collections.abc import Coroutine
from typing import Any

from app.container import Container
from app.contracts.events import AppEvent
from app.core.errors import BackendError, NotReadyError
from app.core.logging import get_logger
from app.proactive.debounce import Debouncer
from app.proactive.limits import Limits
from app.proactive.sources import Delivery, StreamReader

logger = get_logger("worker")
TENANT_REFRESH_SECONDS = 60
RECLAIM_SECONDS = 60


class Worker:
    def __init__(self, c: Container) -> None:
        s = c.settings
        self.c = c
        self.consumer = f"{socket.gethostname()}-{os.getpid()}"
        self.reader = StreamReader(c.redis, c.registry, source=s.proactive_source, consumer=self.consumer)
        self.debouncer = Debouncer(c.redis, s.proactive_chat_debounce_seconds)
        self.limits = Limits(c.redis, cards_per_day=s.proactive_cards_per_member_day, cooldown_minutes=s.proactive_thread_cooldown_minutes)
        self.gate = asyncio.Semaphore(s.proactive_concurrency)
        self.tasks: set[asyncio.Task[None]] = set()
        self.tenants: list[str] = []

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task: asyncio.Task[None] = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def process(self, d: Delivery) -> None:
        async with self.gate:
            event = d.event
            if event is None:
                await self.reader.ack(d)
                return
            if not await self.limits.first_time(event.tenant_id, event.event_id):
                await self.reader.ack(d)  # already handled (redelivery)
                return
            try:
                if self.debouncer.waits(event):
                    await self.debouncer.hold(event)
                else:
                    await self.c.pipeline.handle(event)
            except (NotReadyError, BackendError) as exc:
                if getattr(exc, "retryable", False):
                    await self.limits.forget(event.tenant_id, event.event_id)
                    logger.info("event %s will be retried (%s)", event.event_id, exc.code)
                    return  # not acked → reclaimed later
                logger.warning("event %s failed: %s", event.event_id, exc.code)
            except Exception:
                logger.exception("event %s crashed the pipeline", event.event_id)
            await self.reader.ack(d)

    async def run_burst(self, event: AppEvent, earlier: list[AppEvent]) -> None:
        async with self.gate:
            try:
                await self.c.pipeline.handle(event, earlier)
            except Exception:
                logger.exception("burst %s failed", event.thread_id)

    async def learn_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if self.tenants:
                    await self.c.learning.consume(self.tenants, self.consumer, block_ms=2000)
                else:
                    await asyncio.sleep(2)
            except Exception:
                logger.warning("learning loop error; retrying")
                await asyncio.sleep(5)

    async def run(self, stop: asyncio.Event) -> None:
        s = self.c.settings
        logger.info("proactive worker %s starting (source %s)", self.consumer, s.proactive_source)
        learner = asyncio.create_task(self.learn_forever(stop))
        next_tenants = next_reclaim = 0.0
        while not stop.is_set():
            try:
                now = time.monotonic()
                if now >= next_tenants:
                    self.tenants = await self.reader.tenants(s.proactive_tenants)
                    next_tenants = now + TENANT_REFRESH_SECONDS
                if not self.tenants:
                    await asyncio.sleep(5)
                    continue
                deliveries: list[Delivery] = []
                if now >= next_reclaim:
                    deliveries += await self.reader.reclaim(self.tenants)
                    next_reclaim = now + RECLAIM_SECONDS
                # Read only as much as we can work on: back-pressure instead of a growing backlog
                room = max(1, s.proactive_concurrency * 2 - len(self.tasks))
                deliveries += await self.reader.read(self.tenants, count=room, block_ms=1000)
                for d in deliveries:
                    self._spawn(self.process(d))
                for event, earlier in await self.debouncer.due():
                    self._spawn(self.run_burst(event, earlier))
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("worker loop error; backing off")
                await asyncio.sleep(3)
        learner.cancel()
        if self.tasks:
            await asyncio.wait(self.tasks, timeout=30)
        logger.info("proactive worker stopped")
