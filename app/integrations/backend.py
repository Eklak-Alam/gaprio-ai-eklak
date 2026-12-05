"""gaprio-backend's internal APIs (header `x-service-token`).

  POST /api/v1/internal/retrieval/context   requester assertion → verified Actor + grants
  GET  /api/v1/internal/actions/tools       Corsair tools of the apps this member connected
  POST /api/v1/internal/actions/read        run a READ tool as the member
  POST /api/v1/internal/actions/propose     preview a change at Corsair → approval card
  GET  /api/v1/internal/actions/:id         what became of a card

gaprio-ai can never run a change itself: only the member's approval (a backend-signed grant) does.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from app.contracts.actor import Actor, ConnectorGrant, ProcessingPolicy
from app.core.errors import AuthError, BackendError, NotReadyError

CONTEXT_PATH = "/api/v1/internal/retrieval/context"
ACTIONS_PATH = "/api/v1/internal/actions"


class BackendClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        service_token: str,
        *,
        tools_cache_seconds: int = 300,
    ) -> None:
        self.http = client
        self.base = base_url.rstrip("/")
        self.headers = {"x-service-token": service_token}
        self.tools_cache_seconds = tools_cache_seconds
        self._tools: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}

    # ── Identity ─────────────────────────────────────────────────────────────────────────────
    async def resolve_actor(
        self,
        *,
        tenant_id: str,
        user_id: str,
        conversation_id: str | None,
        assertion: str | None,
        timezone: str | None = None,
    ) -> Actor:
        """Swap the backend-signed requester assertion for a verified Actor (≤120 s authority)."""
        if not assertion:
            raise AuthError("denied_or_missing", "no requester assertion")
        try:
            res = await self.http.post(
                self.base + CONTEXT_PATH,
                json={
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "conversation_id": conversation_id,
                    "assertion": assertion,
                },
                headers=self.headers,
            )
        except httpx.HTTPError as exc:
            raise NotReadyError("identity_unavailable", type(exc).__name__) from None
        if res.status_code in (401, 403):
            raise AuthError("denied_or_missing", f"backend answered {res.status_code}")
        if res.status_code != 200:
            raise NotReadyError("identity_unavailable", f"backend answered {res.status_code}")
        try:
            body = res.json()
            return Actor(
                tenant_id=body["tenant_id"],
                user_id=body["user_id"],
                request_id=body["request_id"],
                conversation_id=body.get("conversation_id"),
                authorization_ref=SecretStr(body["authorization_ref"]),
                grants=tuple(ConnectorGrant(**g) for g in body.get("grants") or [] if g.get("source_system")),
                processing=ProcessingPolicy(**(body.get("processing") or {})),
                timezone=timezone,
            )
        except (KeyError, TypeError, ValueError, ValidationError):
            raise NotReadyError("identity_unavailable", "unexpected context shape") from None

    # ── Actions ──────────────────────────────────────────────────────────────────────────────
    async def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            res = await self.http.request(method, self.base + ACTIONS_PATH + path, headers=self.headers, **kwargs)
        except httpx.TimeoutException:
            raise BackendError(504, "TIMEOUT", "backend timed out") from None
        except httpx.HTTPError as exc:
            raise BackendError(0, "UNREACHABLE", type(exc).__name__) from None
        try:
            body: dict[str, Any] = res.json()
        except ValueError:
            body = {}
        if res.status_code >= 400 or body.get("success") is False:
            raise BackendError(
                res.status_code,
                str(body.get("code") or f"HTTP_{res.status_code}"),
                str(body.get("message") or "")[:300],
            )
        return body

    async def tools(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        """Every tool (read and write) of the apps this member connected; cached per member."""
        key = (tenant_id, user_id)
        hit = self._tools.get(key)
        if hit and time.monotonic() - hit[0] < self.tools_cache_seconds:
            return hit[1]
        body = await self._call("GET", "/tools", params={"tenant_id": tenant_id, "user_id": user_id})
        tools = [t for t in (body.get("data") or {}).get("tools") or [] if isinstance(t, dict)]
        self._tools[key] = (time.monotonic(), tools)
        return tools

    def forget_tools(self, tenant_id: str, user_id: str) -> None:
        self._tools.pop((tenant_id, user_id), None)

    async def read(
        self,
        tenant_id: str,
        user_id: str,
        tool: str,
        parameters: dict[str, Any],
        *,
        run_id: str | None = None,
        step_id: str | None = None,
    ) -> Any:
        """Run a READ tool as the member. A write tool is refused with USE_PROPOSE."""
        body = await self._call(
            "POST",
            "/read",
            json=_compact(
                {
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "tool": tool,
                    "parameters": parameters,
                    "run_id": run_id,
                    "step_id": step_id,
                }
            ),
        )
        return body.get("data")

    async def propose(
        self,
        *,
        tenant_id: str,
        user_id: str,
        tool: str,
        parameters: dict[str, Any],
        reason: str,
        evidence: list[dict[str, str]],
        run_id: str,
        step_id: str,
        source_event_id: str | None = None,
        channel: str = "inbox",
    ) -> tuple[dict[str, Any], bool]:
        """Create the approval card (Corsair previews first; nothing changes). → (action, duplicate).

        `channel` tells the backend where the member approves it: "inbox" (notification + Actions
        page, proactive) or "chat" (inline in Ask, no notification). Older backends ignore it.
        """
        body = await self._call(
            "POST",
            "/propose",
            json=_compact(
                {
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "tool": tool,
                    "parameters": parameters,
                    "reason": reason[:2000],
                    "evidence": evidence[:10],
                    "run_id": run_id[:128],
                    "step_id": step_id[:128],
                    "source_event_id": (source_event_id or None) and source_event_id[:128],
                    "channel": channel,
                }
            ),
        )
        return dict(body.get("data") or {}), bool(body.get("duplicate"))

    async def action(self, tenant_id: str, user_id: str, action_id: str) -> dict[str, Any]:
        body = await self._call("GET", f"/{action_id}", params={"tenant_id": tenant_id, "user_id": user_id})
        return dict(body.get("data") or {})


def _compact(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}
