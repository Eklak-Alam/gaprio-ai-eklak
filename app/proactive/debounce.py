"""Stage 3 — debounce and group: chat comes in bursts, so wait for a quiet moment, then judge once.

Chat (conversation domain) waits `chat_seconds` after the last message in the same thread; the
newest event then stands for the burst, with the earlier messages attached as context. Email,
tasks and everything else go straight through (0 s).

State lives in Redis so several workers agree:
  ai:burst:{tenant}:{member}:{thread}   hash  event_id → JSON event (the burst so far)
  ai:burst:due                          zset  burst key → time it becomes due
"""

from __future__ import annotations

import json
import time
from typing import Any

from app.contracts.events import AppEvent, Domain

DUE = "ai:burst:due"
MAX_BURST = 20


def burst_key(e: AppEvent) -> str:
    return f"ai:burst:{e.tenant_id}:{e.member_id}:{e.thread_id or e.external_id}"


class Debouncer:
    def __init__(self, redis: Any, chat_seconds: int = 60) -> None:
        self.redis = redis
        self.chat_seconds = chat_seconds

    def waits(self, event: AppEvent) -> bool:
        return self.chat_seconds > 0 and event.domain == Domain.CONVERSATION and not event.signals.get("urgent")

    async def hold(self, event: AppEvent) -> None:
        key = burst_key(event)
        pipe = self.redis.pipeline()
        pipe.hset(key, event.event_id, event.model_dump_json())
        pipe.expire(key, self.chat_seconds * 10 + 600)
        pipe.zadd(DUE, {key: time.time() + self.chat_seconds})  # every new message restarts the wait
        await pipe.execute()

    async def due(self, limit: int = 20) -> list[tuple[AppEvent, list[AppEvent]]]:
        """Bursts whose quiet period ended → (newest event, earlier events). Claimed atomically."""
        keys = await self.redis.zrangebyscore(DUE, 0, time.time(), start=0, num=limit)
        out = []
        for key in keys:
            if not await self.redis.zrem(DUE, key):  # another worker took it
                continue
            raw = await self.redis.hgetall(key)
            await self.redis.delete(key)
            events = []
            for value in raw.values():
                try:
                    events.append(AppEvent.model_validate(json.loads(value)))
                except ValueError:
                    continue
            if not events:
                continue
            events.sort(key=lambda e: (e.occurred_at or e.published_at, e.event_id))
            events = events[-MAX_BURST:]
            out.append((events[-1], events[:-1]))
        return out
