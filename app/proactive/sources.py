"""Where proactive events come from: Redis streams, read with consumer groups.

  stream:{tenant}:events.v1             Corsair, rule-filtered (runs today)
  stream:{tenant}:knowledge.changed.v1  ETL, after the graph write (target design; same reader)

Consumer groups give at-least-once delivery across several workers; entries a dead worker left
pending are taken over with XAUTOCLAIM. Processing is idempotent by event_id (see pipeline), so a
redelivered event never makes a second card.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.apps.registry import AppRegistry
from app.contracts.events import AppEvent, Domain
from app.core.logging import get_logger

logger = get_logger("sources")
GROUP = "gaprio-ai-proactive"


@dataclass(frozen=True)
class Delivery:
    stream: str
    entry_id: str
    event: AppEvent | None  # None: unreadable or not for us → acknowledge and skip
    raw: dict[str, str]


def stream_key(tenant_id: str, source: str) -> str:
    return f"stream:{tenant_id}:{source}"


def parse(fields: dict[str, str], registry: AppRegistry, source: str = "events.v1") -> AppEvent | None:
    """Stream fields → AppEvent through the app pack (None when no pack handles it)."""
    if source == "knowledge.changed.v1":
        fields = adapt_knowledge(fields)
    pack = registry.get(fields.get("app", ""))
    if pack is None or not fields.get("event_id") or not fields.get("tenant_id") or not fields.get("user_id"):
        return None
    try:
        event = pack.from_event(fields)
    except (ValueError, TypeError):
        return None
    if event and fields.get("domain") in Domain.__members__.values():
        event = event.model_copy(update={"domain": Domain(fields["domain"])})
    return event


def adapt_knowledge(f: dict[str, str]) -> dict[str, str]:
    """knowledge.changed.v1 → the events.v1 field names (one place to adjust when ETL ships it)."""
    return {
        **f,
        "app": f.get("app") or f.get("source", ""),
        "entity": f.get("entity") or f.get("entity_type", ""),
        "external_id": f.get("external_id") or f.get("source_id", ""),
        "user_id": f.get("user_id") or f.get("member_id", ""),
        "text": f.get("text") or f.get("preview", ""),
    }


class StreamReader:
    def __init__(self, redis: Any, registry: AppRegistry, *, source: str = "events.v1", consumer: str = "worker-1") -> None:
        self.redis = redis
        self.registry = registry
        self.source = source
        self.consumer = consumer
        self._groups: set[str] = set()

    async def tenants(self, allow: tuple[str, ...]) -> list[str]:
        """Configured tenants, or every tenant that has a stream."""
        if allow:
            return list(allow)
        found: set[str] = set()
        async for key in self.redis.scan_iter(match=f"stream:*:{self.source}", count=200):
            parts = str(key).split(":")
            if len(parts) >= 3:
                found.add(parts[1])
        return sorted(found)

    async def _ensure_group(self, stream: str) -> None:
        if stream in self._groups:
            return
        try:
            # "$": start with new events; history is not news
            await self.redis.xgroup_create(stream, GROUP, id="$", mkstream=True)
        except Exception as exc:  # BUSYGROUP: already there
            if "BUSYGROUP" not in str(exc):
                raise
        self._groups.add(stream)

    def _deliveries(self, stream: str, entries: list[Any]) -> list[Delivery]:
        out = []
        for entry_id, fields in entries or []:
            if fields is None:  # trimmed away while pending
                out.append(Delivery(stream, entry_id, None, {}))
                continue
            data = {str(k): str(v) for k, v in fields.items()}
            out.append(Delivery(stream, entry_id, parse(data, self.registry, self.source), data))
        return out

    async def read(self, tenants: list[str], *, count: int = 20, block_ms: int = 2000) -> list[Delivery]:
        streams = [stream_key(t, self.source) for t in tenants]
        for s in streams:
            await self._ensure_group(s)
        if not streams:
            return []
        res = await self.redis.xreadgroup(GROUP, self.consumer, {s: ">" for s in streams}, count=count, block=block_ms)
        out: list[Delivery] = []
        for stream, entries in res or []:
            out += self._deliveries(str(stream), entries)
        return out

    async def reclaim(self, tenants: list[str], *, idle_ms: int = 5 * 60_000, count: int = 20) -> list[Delivery]:
        """Take over entries another worker read but never acknowledged (it crashed)."""
        out: list[Delivery] = []
        for t in tenants:
            stream = stream_key(t, self.source)
            await self._ensure_group(stream)
            try:
                res = await self.redis.xautoclaim(stream, GROUP, self.consumer, min_idle_time=idle_ms, start_id="0-0", count=count)
            except Exception:
                continue
            entries = res[1] if isinstance(res, list | tuple) and len(res) > 1 else []
            out += self._deliveries(stream, entries)
        return out

    async def ack(self, d: Delivery) -> None:
        await self.redis.xack(d.stream, GROUP, d.entry_id)
