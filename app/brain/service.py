"""The brain: one retrieval used by Ask and by proactive context. find → read live → select."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.brain.evidence import select
from app.brain.finder import Finder
from app.brain.reader import LiveReader
from app.brain.understanding import Understanding
from app.contracts.actor import Actor
from app.contracts.records import Evidence, LiveRecord, Pointer
from app.core.budget import Budget
from app.integrations.index.embeddings import Embeddings

Coverage = Literal["complete", "partial", "none"]


@dataclass
class Retrieved:
    evidence: list[Evidence] = field(default_factory=list)
    records: list[LiveRecord] = field(default_factory=list)
    pointers: list[Pointer] = field(default_factory=list)
    coverage: Coverage = "none"
    warnings: list[str] = field(default_factory=list)


class Brain:
    def __init__(self, *, finder: Finder, reader: LiveReader, embeddings: Embeddings | None, max_records: int = 8) -> None:
        self.finder = finder
        self.reader = reader
        self.embeddings = embeddings
        self.max_records = max_records

    async def retrieve(
        self,
        actor: Actor,
        u: Understanding,
        budget: Budget,
        *,
        read_limit: int | None = None,
        native: bool = True,
        exclude: set[str] | None = None,
    ) -> Retrieved:
        found = await self.finder.find(actor, u, budget, native=native)
        pointers = [p for p in found.pointers if not exclude or p.key not in exclude]
        out = Retrieved(pointers=pointers, warnings=list(found.warnings))
        if not pointers:
            out.coverage = "none"
            return out
        limit = read_limit or (10 if u.listing else 6)
        read = await self.reader.read(actor, pointers[:limit], budget)
        out.records = read.records
        out.warnings += read.warnings
        out.evidence = await select(
            u.query,
            read.records,
            embeddings=self.embeddings,
            max_items=self.max_records + (4 if u.listing else 0),
            timeout=budget.slice(0.2, floor=0.5),
        )
        unavailable = any(w.endswith("_unavailable") for w in found.warnings)
        out.coverage = "none" if not out.evidence else "partial" if (read.partial or unavailable) else "complete"
        out.warnings = list(dict.fromkeys(out.warnings))
        return out
