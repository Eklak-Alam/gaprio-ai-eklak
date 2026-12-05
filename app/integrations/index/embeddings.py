"""TEI embeddings (BAAI/bge-m3, :8081) for hybrid search and the reranker. Local: no data leaves."""

from __future__ import annotations

import math
from typing import Any

import httpx


class Embeddings:
    def __init__(self, client: httpx.AsyncClient, url: str) -> None:
        self.http = client
        self.url = url.rstrip("/")

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    async def embed(self, texts: list[str], timeout: float = 3.0) -> list[list[float]]:
        if not self.url or not texts:
            return []
        res = await self.http.post(
            f"{self.url}/embed",
            json={"inputs": [t[:2000] for t in texts], "truncate": True},
            timeout=timeout,
        )
        res.raise_for_status()
        vectors: Any = res.json()
        if not isinstance(vectors, list) or not all(isinstance(v, list) for v in vectors):
            return []
        return vectors


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
