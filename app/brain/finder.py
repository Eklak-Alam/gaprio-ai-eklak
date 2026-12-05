"""Find records: index (Neo4j + Weaviate) and live app search, all at once, fused by rank.

"Index to find, live to read": the index knows titles, people and links across every app and is
fast; native search sees what the index has not caught up with yet. Both only return pointers.
Each finder runs under its own slice of the request budget, and a finder that fails or is slow
just contributes nothing (with a warning), so one app being down never blocks an answer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass, field
from typing import Any

from app.apps.registry import AppRegistry
from app.brain.fusion import rrf
from app.brain.understanding import Understanding
from app.contracts.actor import Actor
from app.contracts.records import Pointer
from app.core.budget import Budget
from app.core.errors import GaprioError
from app.core.logging import get_logger
from app.integrations.corsair import CorsairRetrieval
from app.integrations.index.graph import GraphIndex
from app.integrations.index.weaviate import WeaviateIndex

logger = get_logger("finder")
MAX_NATIVE_APPS = 5


@dataclass
class Found:
    pointers: list[Pointer] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)  # app ids searched (for coverage)


class Finder:
    def __init__(
        self,
        *,
        registry: AppRegistry,
        graph: GraphIndex | None,
        vectors: WeaviateIndex | None,
        corsair: CorsairRetrieval,
        index_timeout: float = 3.0,
    ) -> None:
        self.registry = registry
        self.graph = graph
        self.vectors = vectors
        self.corsair = corsair
        self.index_timeout = index_timeout

    def scope(self, actor: Actor, u: Understanding) -> list[str]:
        """App ids to look in: the ones asked about, limited to what the member connected."""
        connected = [s for s in self.registry.ids() if s in actor.sources]
        wanted = [a for a in u.apps if a in connected]
        return wanted or connected

    async def find(self, actor: Actor, u: Understanding, budget: Budget, *, limit: int = 12, native: bool = True) -> Found:
        apps = self.scope(actor, u)
        found = Found(searched=apps)
        if not apps:
            found.warnings.append("no_connected_apps")
            return found
        etl = self.registry.etl_sources(set(apps))
        timeout = min(self.index_timeout, budget.slice(0.3, floor=0.5))
        jobs: dict[str, Awaitable[Any]] = {}
        if self.graph and self.graph.enabled:
            if u.words:
                jobs["graph"] = self.graph.search(u.words, tenant_id=actor.tenant_id, user_id=actor.user_id, etl_sources=etl)
            if u.listing:
                jobs["listing"] = self.graph.listing(u.listing, tenant_id=actor.tenant_id, user_id=actor.user_id, etl_sources=etl)
        if self.vectors and self.vectors.enabled:
            jobs["vector"] = self.vectors.search(
                u.query, tenant_id=actor.tenant_id, user_id=actor.user_id, etl_sources=etl, timeout=timeout
            )
        if native:
            for app in [a for a in apps if (p := self.registry.get(a)) and p.live_search][:MAX_NATIVE_APPS]:
                jobs[f"native:{app}"] = self._native(app, actor, u, budget)

        names = list(jobs)
        results = await asyncio.gather(*(asyncio.wait_for(jobs[n], timeout=timeout + 1.0) for n in names), return_exceptions=True)
        lists: list[list[Pointer]] = []
        weights: list[float] = []
        exact: list[Pointer] = []
        for name, result in zip(names, results, strict=True):
            if isinstance(result, BaseException):
                found.warnings.append(f"{name}_unavailable")
                logger.info("finder %s failed: %s", name, type(result).__name__)
                continue
            if name.startswith("native:"):
                lists.append(result)
                weights.append(1.0)
                continue
            pointers = self._from_index(result, actor)
            if name == "listing":
                exact = pointers
            else:
                lists.append(pointers)
                weights.append(1.2 if name == "graph" else 1.0)
        fused = rrf(lists, weights=weights, limit=limit) if lists else []
        # An exact listing ("my meetings this week") leads; ranked hits fill the rest
        seen = {p.key for p in exact}
        found.pointers = (exact + [p for p in fused if p.key not in seen])[:limit]
        return found

    def _from_index(self, hits: list[dict[str, Any]], actor: Actor) -> list[Pointer]:
        out: list[Pointer] = []
        seen: set[str] = set()
        for hit in hits:
            pack = self.registry.get(str(hit.get("source") or ""))
            if pack is None or actor.grant(pack.id) is None:
                continue
            # Belt and braces: the index query already filters by visibility
            if not (
                hit.get("visibility") in (None, "", "enterprise", "shared", "public")
                or hit.get("visibility_scope") == "enterprise"
                or hit.get("owner_id") == actor.user_id
                or actor.user_id in (hit.get("viewer_ids") or [])
            ):
                continue
            pointer = pack.pointer_from_index(hit)
            if pointer and pointer.key not in seen:
                seen.add(pointer.key)
                out.append(pointer)
        return out

    async def _native(self, app: str, actor: Actor, u: Understanding, budget: Budget) -> list[Pointer]:
        pack = self.registry.get(app)
        if pack is None:
            return []
        query = " ".join(u.keywords[:4]) or u.query[:200]
        try:
            records, _ = await self.corsair.search(app, actor, query, budget)
        except GaprioError as exc:
            if exc.code == "unsupported":
                return []
            raise
        return [p for r in records[:8] if (p := pack.pointer_from_search(r))]
