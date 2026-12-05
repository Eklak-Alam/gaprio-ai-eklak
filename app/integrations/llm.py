"""The only place that calls a model. Every call returns a JSON object.

Two tiers: `small` (classifier, intent, tool picking) and `large` (planner, answers, deep Ask). Model
names are LiteLLM names, so switching provider is a setting, not a code change. Each call is bounded
in time and output, retried once on a transient failure, and can be charged to a per-tenant daily
budget (proactive work). Prompts and outputs are never logged.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.errors import ModelBudgetError, ModelError, NotReadyError
from app.core.logging import get_logger

logger = get_logger("llm")

Tier = Literal["small", "large"]
Completion = Callable[..., Awaitable[Any]]
_JSON_FENCE = ("```json", "```")


def _default_completion() -> Completion:
    import litellm

    litellm.drop_params = True  # providers that lack an option ignore it instead of failing
    litellm.suppress_debug_info = True
    completion: Completion = litellm.acompletion
    return completion


def parse_json_object(content: str | None) -> dict[str, Any]:
    text = (content or "").strip()
    for fence in _JSON_FENCE:
        if text.startswith(fence):
            text = text[len(fence) :]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ModelError("invalid_response", "no JSON object")
        text = text[start : end + 1]
    try:
        data = json.loads(text)
    except ValueError:
        raise ModelError("invalid_response", "malformed JSON") from None
    if not isinstance(data, dict):
        raise ModelError("invalid_response", "not an object")
    return data


class LLM:
    def __init__(
        self,
        *,
        small: str,
        large: str,
        api_keys: dict[str, str],
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        redis: Any = None,
        completion: Completion | None = None,
    ) -> None:
        self.models: dict[Tier, str] = {"small": small, "large": large}
        self.api_keys = {k: v for k, v in api_keys.items() if v}
        self.timeout = timeout_seconds
        self.max_retries = max_retries
        self.redis = redis
        self._completion = completion

    @property
    def completion(self) -> Completion:
        if self._completion is None:
            self._completion = _default_completion()
        return self._completion

    def configured(self, tier: Tier = "small") -> bool:
        return bool(self._key_for(self.models[tier])) or self._completion is not None

    def _key_for(self, model: str) -> str:
        provider = model.split("/", 1)[0] if "/" in model else "openai"
        return self.api_keys.get(provider, "")

    async def charge(self, tenant_id: str, daily_limit: int) -> None:
        """Count one call against the tenant's daily budget (Redis). Raises when it is spent."""
        if self.redis is None:
            return
        key = f"ai:calls:{tenant_id}:{datetime.now(UTC):%Y-%m-%d}"
        used = int(await self.redis.incr(key))
        if used == 1:
            await self.redis.expire(key, 2 * 86400)
        if used > daily_limit:
            raise ModelBudgetError("model_budget_exceeded", f"{used - 1} calls today")

    async def json(
        self,
        tier: Tier,
        system: str,
        user: str | dict[str, Any],
        *,
        max_tokens: int = 800,
        temperature: float = 0.0,
        timeout: float | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        model = self.models[tier]
        key = self._key_for(model)
        if not key and self._completion is None:
            raise NotReadyError("model_not_configured", f"no API key for {model}")
        content = user if isinstance(user, str) else json.dumps(user, ensure_ascii=False, default=str)
        messages = [{"role": "system", "content": system}, *(history or []), {"role": "user", "content": content}]
        kwargs: dict[str, Any] = {}
        if key:
            kwargs["api_key"] = key
        if model.startswith("deepseek/"):
            kwargs["api_base"] = "https://api.deepseek.com"
        budget = timeout or self.timeout
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            started = time.monotonic()
            try:
                response = await asyncio.wait_for(
                    self.completion(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        response_format={"type": "json_object"},
                        **kwargs,
                    ),
                    timeout=budget,
                )
                text = response["choices"][0]["message"]["content"] if isinstance(response, dict) else response.choices[0].message.content
                data = parse_json_object(text)
                logger.debug("model %s tier=%s ok in %dms", model, tier, (time.monotonic() - started) * 1000)
                return data
            except ModelError as exc:
                last = exc  # malformed output: one more try usually fixes it
            except TimeoutError:
                last = ModelError("model_timeout", f"{model} timed out")
            except Exception as exc:  # provider errors (rate limit, 5xx, network)
                last = ModelError("model_unavailable", type(exc).__name__)
            if attempt < self.max_retries:
                await asyncio.sleep(0.4 * (attempt + 1))
        logger.warning("model %s tier=%s failed: %s", model, tier, getattr(last, "code", last))
        assert last is not None
        raise last
