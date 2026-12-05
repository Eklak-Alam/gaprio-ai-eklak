"""Stage 6 — build the context the planner needs, the same way for every app.

Proactive has no requester assertion, so it can't read through Corsair's live retrieval. It uses:
  * the event itself (+ the earlier messages of a debounced burst)
  * the app's thread/item through a Corsair READ tool, run as the member by the backend
  * the index: linked records, people, open work that may already cover it
  * what Gaprio did recently for this member, and what they declined
Every text item becomes Evidence with an id the planner must cite.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.apps.registry import AppRegistry
from app.ask.tool_reads import run_read
from app.brain.understanding import keywords
from app.contracts.events import AppEvent
from app.contracts.proposals import ContextBundle
from app.contracts.records import Evidence
from app.core.clock import Clock, utcnow
from app.core.logging import get_logger
from app.domains.handlers import handler_for
from app.integrations.backend import BackendClient
from app.integrations.index.graph import GraphIndex
from app.proactive.learning import Learning
from app.tools.catalogue import ToolSpec

logger = get_logger("context")


def event_evidence(event: AppEvent, earlier: list[AppEvent], registry: AppRegistry) -> list[Evidence]:
    pack = registry.get(event.app)
    out = []
    for e in [*earlier[-8:], event]:
        who = e.actor.name or e.actor.email or "someone"
        out.append(
            Evidence.make(
                source=e.app,
                resource_type=e.kind,
                external_id=e.external_id,
                anchor=f"event:{e.event_id}",
                text=f"{who} ({e.where or e.kind}, {e.occurred_at[:16]}): {e.title + ' — ' if e.title else ''}{e.preview}",
                title=e.title or (f"{pack.label} {e.where}" if pack else e.where),
                url=e.url,
                fetched_at=utcnow(),
            )
        )
    return out


async def _safe(coro: Any, default: Any) -> Any:
    try:
        return await coro
    except Exception as exc:
        logger.info("context part failed: %s", type(exc).__name__)
        return default


class ContextBuilder:
    def __init__(self, *, registry: AppRegistry, backend: BackendClient, graph: GraphIndex | None, learning: Learning) -> None:
        self.registry = registry
        self.backend = backend
        self.graph = graph
        self.learning = learning

    async def build(
        self, event: AppEvent, earlier: list[AppEvent], tools: list[ToolSpec], clock: Clock
    ) -> tuple[ContextBundle, list[Evidence]]:
        needs = handler_for(event.domain).context
        pack = self.registry.get(event.app)
        evidence = event_evidence(event, earlier, self.registry)
        reads = {t.name: t for t in tools if not t.is_write}
        t, m = event.tenant_id, event.member_id
        words = keywords(f"{event.title} {event.preview}")[:6]
        graph = self.graph if self.graph and self.graph.enabled else None

        async def thread() -> list[Evidence]:
            ask = pack.thread_read(event) if pack and needs.thread else None
            if not ask or ask[0] not in reads:
                return []
            got = await run_read(
                self.backend,
                self.registry,
                tenant_id=t,
                user_id=m,
                tool=reads[ask[0]],
                parameters=ask[1],
                run_id=f"pro:{event.event_id}",
                step_id="ctx-thread",
            )
            return [got] if isinstance(got, Evidence) else []

        async def calendar() -> list[Evidence]:
            if not needs.calendar or "calendar_list_events" not in reads:
                return []
            got = await run_read(
                self.backend,
                self.registry,
                tenant_id=t,
                user_id=m,
                tool=reads["calendar_list_events"],
                parameters={"limit": 25},
                run_id=f"pro:{event.event_id}",
                step_id="ctx-calendar",
            )
            return [got] if isinstance(got, Evidence) else []

        async def related() -> list[dict[str, Any]]:
            if not graph or not needs.related or not pack:
                return []
            rows = await graph.neighbourhood(tenant_id=t, user_id=m, etl_source=pack.etl_source, source_id=event.external_id)
            return [{"app": r.get("source"), "title": r.get("title"), "relation": r.get("relation"), "at": r.get("at")} for r in rows]

        async def open_work() -> list[dict[str, Any]]:
            if not graph or not needs.open_work or not words:
                return []
            etl = self.registry.etl_sources({p.id for p in self.registry.packs})
            rows = await graph.open_work(tenant_id=t, user_id=m, words=words, etl_sources=etl)
            return [{"app": r.get("source"), "title": r.get("title"), "id": r.get("source_id"), "open": True} for r in rows]

        async def people() -> list[dict[str, Any]]:
            names = [n for n in {event.actor.name, *(e.actor.name for e in earlier)} if n]
            if not graph or not needs.people or not names:
                return []
            return await graph.people(names[:4], tenant_id=t)

        parts = await asyncio.gather(
            _safe(thread(), []),
            _safe(calendar(), []),
            _safe(related(), []),
            _safe(open_work(), []),
            _safe(people(), []),
            _safe(self.learning.recent(t, m), ([], [])),
        )
        thread_ev, cal_ev, rel, work, ppl, (done, declined) = parts
        evidence += thread_ev + cal_ev
        bundle = ContextBundle(
            event=event,
            member={"user_id": m, "timezone": clock.timezone, "is_the_reader": True},
            thread=[{"from": e.actor.name, "text": e.preview[:400]} for e in earlier[-8:]],
            related=rel + work,
            people=ppl,
            recent_gaprio_actions=done,
            recent_declines=declined,
        )
        return bundle, evidence
