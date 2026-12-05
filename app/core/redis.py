"""One shared async Redis client per process (decoded strings)."""

from __future__ import annotations

from typing import Any

from redis import asyncio as aioredis

_client: Any = None


def get_redis(url: str) -> Any:
    global _client
    if _client is None:
        _client = aioredis.from_url(url, decode_responses=True, socket_timeout=10, socket_connect_timeout=5)
    return _client


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
