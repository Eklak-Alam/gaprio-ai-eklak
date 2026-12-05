"""Short conversation memory for follow-ups ("and who owns it?"), kept in Redis for a day.

Only the member's questions and short answer summaries are kept (no evidence text), per
tenant/member/conversation, so one member never sees another's history.
"""

from __future__ import annotations

import json
from typing import Any

from app.core.logging import get_logger

logger = get_logger("memory")
TTL_SECONDS = 24 * 3600


class ConversationMemory:
    def __init__(self, redis: Any, turns: int = 6) -> None:
        self.redis = redis
        self.turns = turns

    @staticmethod
    def _key(tenant_id: str, user_id: str, conversation_id: str) -> str:
        return f"ai:conv:{tenant_id}:{user_id}:{conversation_id}"

    async def history(self, tenant_id: str, user_id: str, conversation_id: str | None) -> list[dict[str, str]]:
        if not conversation_id or self.redis is None or self.turns == 0:
            return []
        try:
            raw = await self.redis.lrange(self._key(tenant_id, user_id, conversation_id), -2 * self.turns, -1)
        except Exception:  # memory is a nicety; never fail an answer for it
            logger.info("memory read failed")
            return []
        out = []
        for item in raw:
            try:
                turn = json.loads(item)
            except ValueError:
                continue
            if isinstance(turn, dict) and turn.get("role") in ("user", "assistant") and isinstance(turn.get("content"), str):
                out.append({"role": turn["role"], "content": turn["content"][:1500]})
        return out

    async def remember(self, tenant_id: str, user_id: str, conversation_id: str | None, question: str, answer: str) -> None:
        if not conversation_id or self.redis is None or self.turns == 0:
            return
        key = self._key(tenant_id, user_id, conversation_id)
        try:
            pipe = self.redis.pipeline()
            pipe.rpush(
                key, json.dumps({"role": "user", "content": question[:1500]}), json.dumps({"role": "assistant", "content": answer[:1500]})
            )
            pipe.ltrim(key, -2 * self.turns, -1)
            pipe.expire(key, TTL_SECONDS)
            await pipe.execute()
        except Exception:
            logger.info("memory write failed")
