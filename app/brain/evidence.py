"""Choose the few passages the model sees (architecture: keep 4–8 records' best parts).

Score every section against the question (embeddings when available, word overlap otherwise),
always keep each record's header (its facts: who, when, status), then take the best passages under
a character budget. Fewer, better passages make answers faster and citations more precise.
"""

from __future__ import annotations

import math
import re

import httpx

from app.contracts.records import Evidence, LiveRecord
from app.integrations.index.embeddings import Embeddings, cosine

MAX_PASSAGE = 2500
MAX_TOTAL = 16_000
_WORD = re.compile(r"[\w@.-]{2,}")


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def lexical(query: str, passages: list[str]) -> list[float]:
    """Light BM25-style overlap; good enough when there is no embedding service."""
    q = set(_words(query))
    if not q:
        return [0.0] * len(passages)
    docs = [_words(p) for p in passages]
    n = len(docs) or 1
    df = {w: sum(1 for d in docs if w in set(d)) for w in q}
    scores = []
    for d in docs:
        if not d:
            scores.append(0.0)
            continue
        tf = {w: d.count(w) for w in q}
        score = sum((tf[w] / (tf[w] + 1.2)) * math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5)) for w in q if tf[w])
        scores.append(score / (1 + len(d) / 400))
    return scores


async def select(
    query: str,
    records: list[LiveRecord],
    *,
    embeddings: Embeddings | None,
    max_items: int = 8,
    timeout: float = 2.0,
) -> list[Evidence]:
    if not records:
        return []
    items: list[tuple[int, int, Evidence]] = []  # (record rank, section index, evidence)
    for rank, record in enumerate(records):
        for i, section in enumerate(record.sections):
            text = section.text.strip()
            if not text:
                continue
            items.append(
                (
                    rank,
                    i,
                    Evidence.make(
                        source=record.pointer.source,
                        resource_type=record.pointer.resource_type,
                        external_id=record.pointer.external_id,
                        anchor=section.anchor,
                        text=text[:MAX_PASSAGE],
                        title=record.title,
                        url=record.url,
                        fetched_at=record.fetched_at,
                    ),
                )
            )
    texts = [e.text for _, _, e in items]
    scores: list[float] | None = None
    if embeddings is not None and embeddings.enabled and len(texts) > max_items:
        try:
            vectors = await embeddings.embed([query, *texts], timeout=timeout)
            if len(vectors) == len(texts) + 1:
                scores = [cosine(vectors[0], v) for v in vectors[1:]]
        except httpx.HTTPError:
            scores = None
    if scores is None:
        scores = lexical(query, texts)
    # Record rank from the finder matters too: a strong hit's passages get a small lift
    ranked = sorted(
        range(len(items)),
        key=lambda j: -(scores[j] + 0.15 / (1 + items[j][0]) + (0.1 if items[j][1] == 0 else 0)),
    )
    chosen: list[int] = []
    total = 0
    # Each of the first few records keeps its header so "who/when/status" is always answerable
    headers = [j for j in range(len(items)) if items[j][1] == 0 and items[j][0] < min(4, max_items)]
    for j in headers + ranked:
        if j in chosen or len(chosen) >= max_items:
            continue
        size = len(items[j][2].text)
        if total + size > MAX_TOTAL and chosen:
            continue
        chosen.append(j)
        total += size
    chosen.sort(key=lambda j: (items[j][0], items[j][1]))
    return [items[j][2] for j in chosen]
