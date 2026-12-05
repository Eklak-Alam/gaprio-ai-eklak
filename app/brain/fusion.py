"""Reciprocal-rank fusion: merge ranked pointer lists from different finders without tuning scores."""

from __future__ import annotations

from app.contracts.records import Pointer

K = 60


def rrf(lists: list[list[Pointer]], *, weights: list[float] | None = None, limit: int = 12) -> list[Pointer]:
    """Each list votes 1/(K + rank) for its pointers; the same record found twice ranks higher."""
    weights = weights or [1.0] * len(lists)
    scores: dict[str, float] = {}
    best: dict[str, Pointer] = {}
    for ranked, weight in zip(lists, weights, strict=True):
        for rank, pointer in enumerate(ranked):
            key = pointer.key
            scores[key] = scores.get(key, 0.0) + weight / (K + rank + 1)
            keep = best.get(key)
            # Keep the copy that knows a title (Drive search hits have none; the index does)
            if keep is None or (not keep.title and pointer.title):
                best[key] = pointer
    order = sorted(scores, key=lambda k: -scores[k])
    return [best[k].model_copy(update={"score": round(scores[k], 6)}) for k in order[:limit]]
