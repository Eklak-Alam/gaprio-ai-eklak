"""Weaviate hybrid search over the chunks gaprio-etl writes (gaprio-weaviate/gaprio/schema).

Returns pointers only (ids, titles, scores). Every query is tenant-scoped and filtered to what the
member may see: owned by them, synced by them (viewer_ids) or shared with the whole company.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from app.integrations.index.embeddings import Embeddings

# Collection → its main text field (kept in step with gaprio-weaviate schemas)
COLLECTIONS = ("Document", "SlackMessage", "Task", "MeetingTranscript")
FIELDS = "gaprio_id source source_id entity_type title owner_id viewer_ids visibility_scope"
PER_COLLECTION = 12


def _lit(value: str) -> str:
    return json.dumps(value)


class WeaviateIndex:
    def __init__(self, client: httpx.AsyncClient, url: str, embeddings: Embeddings) -> None:
        self.http = client
        self.url = url.rstrip("/")
        self.embeddings = embeddings

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    async def search(
        self,
        query: str,
        *,
        tenant_id: str,
        user_id: str,
        etl_sources: list[str],
        timeout: float = 3.0,
        vector: list[float] | None = None,
    ) -> list[dict[str, Any]]:
        if not self.url or not etl_sources:
            return []
        if vector is None and self.embeddings.enabled:
            try:
                vectors = await self.embeddings.embed([query], timeout=timeout)
                vector = vectors[0] if vectors else None
            except httpx.HTTPError:
                vector = None  # keyword-only search still works
        visible = (
            "{ operator: Or, operands: ["
            f'{{ path: ["owner_id"], operator: Equal, valueText: {_lit(user_id)} }},'
            f'{{ path: ["viewer_ids"], operator: ContainsAny, valueText: [{_lit(user_id)}] }},'
            '{ path: ["visibility_scope"], operator: Equal, valueText: "enterprise" } ] }'
        )
        sources = '{ path: ["source"], operator: ContainsAny, valueText: [' + ",".join(_lit(s) for s in etl_sources) + "] }"
        where = f"{{ operator: And, operands: [{visible}, {sources}] }}"
        hybrid = f"query: {_lit(query[:500])}, alpha: 0.6"
        if vector:
            hybrid += f", vector: {json.dumps(vector)}"

        async def one(collection: str) -> list[dict[str, Any]]:
            gql = (
                f"{{ Get {{ {collection}(tenant: {_lit(tenant_id)}, limit: {PER_COLLECTION}, "
                f"hybrid: {{ {hybrid} }}, where: {where}) {{ {FIELDS} _additional {{ score }} }} }} }}"
            )
            res = await self.http.post(f"{self.url}/v1/graphql", json={"query": gql}, timeout=timeout)
            res.raise_for_status()
            rows = ((res.json().get("data") or {}).get("Get") or {}).get(collection) or []
            return [
                {
                    **row,
                    "score": float((row.get("_additional") or {}).get("score") or 0),
                    "method": "vector",
                }
                for row in rows
                if isinstance(row, dict)
            ]

        results = await asyncio.gather(*(one(c) for c in COLLECTIONS), return_exceptions=True)
        rows = [r for res in results if not isinstance(res, BaseException) for r in res]
        rows.sort(key=lambda r: -r["score"])
        return rows
