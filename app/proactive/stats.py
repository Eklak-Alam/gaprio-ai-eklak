"""Daily counters per tenant (what proactive did and why), for dashboards and tuning.

ai:stats:{tenant}:{day}   hash outcome → count (35-day TTL)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

TTL = 35 * 86400


class Stats:
    def __init__(self, redis: Any) -> None:
        self.redis = redis

    async def count(self, tenant_id: str, outcome: str) -> None:
        key = f"ai:stats:{tenant_id}:{datetime.now(UTC):%Y-%m-%d}"
        try:
            pipe = self.redis.pipeline()
            pipe.hincrby(key, outcome, 1)
            pipe.hincrby(key, "total", 1)
            pipe.expire(key, TTL)
            await pipe.execute()
        except Exception:
            pass  # stats never break processing

    async def day(self, tenant_id: str, day: str | None = None) -> dict[str, int]:
        raw = await self.redis.hgetall(f"ai:stats:{tenant_id}:{day or datetime.now(UTC).strftime('%Y-%m-%d')}")
        return {k: int(v) for k, v in raw.items()}
