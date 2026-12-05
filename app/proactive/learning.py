"""Stage 10 — learn from what members do with cards (backend stream:{tenant}:actions.v1).

  rejected  → counts as a decline of that tool for that member; recent declines feed prompts
  approved / succeeded → resets the decline count (the tool is wanted after all)
A tool declined `MUTE_AFTER` times in a row (by one member, within 14 days) is muted for them:
proactive stops proposing it. Ask is never muted — the member asked.

  ai:declines:{tenant}:{member}          hash tool → consecutive declines (14-day TTL)
  ai:declined:{tenant}:{member}          list of recent declines (summary, tool) for prompts
  ai:done:{tenant}:{member}              list of recent Gaprio actions for prompts
"""

from __future__ import annotations

import json
from typing import Any

from app.contracts.proposals import ActionOutcome
from app.core.logging import get_logger

logger = get_logger("learning")
MUTE_AFTER = 3
TTL = 14 * 86400
GROUP = "gaprio-ai-learning"


class Learning:
    def __init__(self, redis: Any) -> None:
        self.redis = redis
        self._groups: set[str] = set()

    async def muted(self, tenant_id: str, member_id: str) -> frozenset[str]:
        raw = await self.redis.hgetall(f"ai:declines:{tenant_id}:{member_id}")
        return frozenset(tool for tool, n in raw.items() if int(n or 0) >= MUTE_AFTER)

    async def recent(self, tenant_id: str, member_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """→ (recent Gaprio actions, recent declines), newest first."""
        done = await self.redis.lrange(f"ai:done:{tenant_id}:{member_id}", 0, 9)
        declined = await self.redis.lrange(f"ai:declined:{tenant_id}:{member_id}", 0, 9)
        return [_load(x) for x in done if _load(x)], [_load(x) for x in declined if _load(x)]

    async def record(self, o: ActionOutcome) -> None:
        key = f"ai:declines:{o.tenant_id}:{o.member_id}"
        item = json.dumps(
            {"tool": o.tool, "summary": o.summary[:200], "at": o.at, "source": "ask" if o.run_id.startswith("ask:") else "proactive"}
        )
        pipe = self.redis.pipeline()
        if o.type == "rejected":
            if not o.run_id.startswith("ask:"):  # declining an Ask draft says nothing about proactive taste
                pipe.hincrby(key, o.tool, 1)
            pipe.lpush(f"ai:declined:{o.tenant_id}:{o.member_id}", item)
            pipe.ltrim(f"ai:declined:{o.tenant_id}:{o.member_id}", 0, 19)
            pipe.expire(f"ai:declined:{o.tenant_id}:{o.member_id}", TTL)
        elif o.type in ("approved", "succeeded"):
            pipe.hdel(key, o.tool)
            if o.type == "succeeded":
                pipe.lpush(f"ai:done:{o.tenant_id}:{o.member_id}", item)
                pipe.ltrim(f"ai:done:{o.tenant_id}:{o.member_id}", 0, 19)
                pipe.expire(f"ai:done:{o.tenant_id}:{o.member_id}", TTL)
        else:
            return
        pipe.expire(key, TTL)
        await pipe.execute()

    async def consume(self, tenants: list[str], consumer: str, *, block_ms: int = 1000) -> int:
        """Read new action outcomes for these tenants; returns how many were handled."""
        streams = [f"stream:{t}:actions.v1" for t in tenants]
        for s in streams:
            if s not in self._groups:
                try:
                    await self.redis.xgroup_create(s, GROUP, id="$", mkstream=True)
                except Exception as exc:
                    if "BUSYGROUP" not in str(exc):
                        raise
                self._groups.add(s)
        if not streams:
            return 0
        res = await self.redis.xreadgroup(GROUP, consumer, {s: ">" for s in streams}, count=50, block=block_ms)
        handled = 0
        for stream, entries in res or []:
            for entry_id, f in entries:
                try:
                    await self.record(
                        ActionOutcome(
                            type=f.get("type", ""),
                            action_id=f.get("id", ""),
                            tenant_id=f.get("tenant_id", ""),
                            member_id=f.get("user_id", ""),
                            tool=f.get("tool", ""),
                            app=f.get("app", ""),
                            status=f.get("status", ""),
                            summary=f.get("summary", ""),
                            run_id=f.get("run_id", ""),
                            source_event_id=f.get("source_event_id", ""),
                            external_url=f.get("external_url", ""),
                            error_code=f.get("error_code", ""),
                            at=f.get("at", ""),
                        )
                    )
                    handled += 1
                except Exception:
                    logger.info("could not record an action outcome")
                await self.redis.xack(stream, GROUP, entry_id)
        return handled


def _load(value: str) -> dict[str, Any]:
    try:
        data = json.loads(value)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
