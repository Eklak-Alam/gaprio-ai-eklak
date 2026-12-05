"""Read records live through Corsair, as the member, and render them with their app pack."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from app.apps.registry import AppRegistry
from app.brain.files import extract
from app.contracts.actor import Actor
from app.contracts.records import LiveRecord, Pointer, Section
from app.core.budget import Budget
from app.core.clock import utcnow
from app.core.errors import GaprioError
from app.core.logging import get_logger
from app.integrations.corsair import CorsairRetrieval

logger = get_logger("reader")


@dataclass
class Read:
    records: list[LiveRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    partial: bool = False


class LiveReader:
    def __init__(self, *, registry: AppRegistry, corsair: CorsairRetrieval, concurrency: int = 4) -> None:
        self.registry = registry
        self.corsair = corsair
        self.concurrency = max(1, concurrency)

    async def read(self, actor: Actor, pointers: list[Pointer], budget: Budget) -> Read:
        out = Read()
        gate = asyncio.Semaphore(self.concurrency)

        async def one(p: Pointer) -> LiveRecord | None:
            async with gate:
                if budget.left_or_zero() < 0.5:
                    out.partial = True
                    return None
                try:
                    return await asyncio.wait_for(self.read_one(actor, p, budget), timeout=budget.slice(0.6, floor=1.0))
                except TimeoutError:
                    out.partial = True
                    out.warnings.append(f"{p.source}_slow")
                except GaprioError as exc:
                    # Removed or no longer shared: skip quietly (the member can't see it anyway)
                    if exc.code != "denied_or_missing":
                        out.partial = True
                        out.warnings.append(f"{p.source}_{exc.code}")
                return None

        results = await asyncio.gather(*(one(p) for p in pointers))
        out.records = [r for r in results if r is not None and r.sections]
        out.warnings = list(dict.fromkeys(out.warnings))
        return out

    async def read_one(self, actor: Actor, pointer: Pointer, budget: Budget) -> LiveRecord:
        pack = self.registry.get(pointer.source)
        if pack is None:
            raise GaprioError("unsupported", pointer.source)
        result = await self.corsair.content(pointer.source, actor, pointer.resource_type, pointer.external_id, budget)
        title, url, sections = pointer.title or pack.label, "", []
        if result.record is not None:
            rendered = pack.render(result.record, pointer.external_id)
            title, url, sections = rendered.title or title, rendered.url, rendered.sections
        if result.binary:
            file_sections = await asyncio.to_thread(extract, result.binary, result.mime_type)
            sections += [Section(anchor=a, text=t) for a, t in file_sections]
            if pointer.source == "google_drive":
                url = url or f"https://drive.google.com/open?id={pointer.external_id}"
        return LiveRecord(
            pointer=pointer,
            title=title,
            url=url,
            version=result.version,
            sections=sections,
            fetched_at=utcnow(),
            partial=result.partial,
        )
