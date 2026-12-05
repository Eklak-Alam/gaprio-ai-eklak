"""The "notify" outcome: worth knowing, nothing to draft. No card, no push — a digest entry.

  ai:digest:{tenant}:{member}   list (newest first, ≤ 50, 3-day TTL) of
      {event_id, app, title, why, category, urgency, url, at}
Served by GET /api/v1/proactive/digest for the frontend to show as a quiet daily summary.
"""

from __future__ import annotations

import json
from typing import Any

from app.contracts.events import AppEvent
from app.core.clock import utcnow

MAX_ITEMS = 50
TTL = 3 * 86400


class Digest:
    def __init__(self, redis: Any) -> None:
        self.redis = redis

    async def add(self, event: AppEvent, *, why: str, category: str, urgency: str) -> None:
        key = f"ai:digest:{event.tenant_id}:{event.member_id}"
        item = {
            "event_id": event.event_id,
            "app": event.app,
            "title": event.title or event.where or event.kind,
            "why": why,
            "category": category,
            "urgency": urgency,
            "url": event.url,
            "at": utcnow().isoformat(),
        }
        pipe = self.redis.pipeline()
        pipe.lpush(key, json.dumps(item))
        pipe.ltrim(key, 0, MAX_ITEMS - 1)
        pipe.expire(key, TTL)
        await pipe.execute()

    async def list(self, tenant_id: str, member_id: str, limit: int = 20) -> list[dict[str, Any]]:
        raw = await self.redis.lrange(f"ai:digest:{tenant_id}:{member_id}", 0, max(0, limit - 1))
        out = []
        for value in raw:
            try:
                out.append(json.loads(value))
            except ValueError:
                continue
        return out
