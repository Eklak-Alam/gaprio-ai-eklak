"""Guards that keep proactive helpful instead of noisy. All state in Redis, all keys expire.

ai:seen:{tenant}:{event_id}                 an event is processed once (idempotent redelivery)
ai:cool:{tenant}:{member}:{thread}          ≤ 1 Gaprio card per thread per cooldown window
ai:cards:{tenant}:{member}:{day}            ≤ N cards per member per day
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def _day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class Limits:
    def __init__(self, redis: Any, *, cards_per_day: int, cooldown_minutes: int) -> None:
        self.redis = redis
        self.cards_per_day = cards_per_day
        self.cooldown_seconds = cooldown_minutes * 60

    async def first_time(self, tenant_id: str, event_id: str) -> bool:
        return bool(await self.redis.set(f"ai:seen:{tenant_id}:{event_id}", "1", nx=True, ex=3 * 86400))

    async def forget(self, tenant_id: str, event_id: str) -> None:
        """Let a redelivery try again (the first attempt failed for a transient reason)."""
        await self.redis.delete(f"ai:seen:{tenant_id}:{event_id}")

    async def cooling(self, tenant_id: str, member_id: str, thread_id: str) -> bool:
        if not self.cooldown_seconds or not thread_id:
            return False
        return bool(await self.redis.exists(f"ai:cool:{tenant_id}:{member_id}:{thread_id}"))

    async def cards_left(self, tenant_id: str, member_id: str) -> int:
        used = int(await self.redis.get(f"ai:cards:{tenant_id}:{member_id}:{_day()}") or 0)
        return max(0, self.cards_per_day - used)

    async def record_card(self, tenant_id: str, member_id: str, thread_id: str, count: int = 1) -> None:
        key = f"ai:cards:{tenant_id}:{member_id}:{_day()}"
        pipe = self.redis.pipeline()
        pipe.incrby(key, count)
        pipe.expire(key, 2 * 86400)
        if self.cooldown_seconds and thread_id:
            pipe.set(f"ai:cool:{tenant_id}:{member_id}:{thread_id}", "1", ex=self.cooldown_seconds)
        await pipe.execute()
