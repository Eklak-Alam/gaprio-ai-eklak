"""HTTP routes (all under /api/v1). Thin: validate, call a service, shape the answer."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from app.api.deps import container, require_service
from app.container import Container
from app.contracts.api import ID_PATTERN, AgentRunRequest, AgentRunResponse

router = APIRouter(prefix="/api/v1")
Service = Depends(require_service)
C = Annotated[Container, Depends(container)]
TenantId = Annotated[str, Query(pattern=ID_PATTERN)]
UserId = Annotated[str, Query(pattern=ID_PATTERN)]


@router.get("/health")
async def health(c: C) -> dict[str, object]:
    """Liveness (the backend polls this). Cheap: no dependency calls."""
    s = c.settings
    return {"status": "ok", "service": s.service_name, "version": s.version, "ask": s.ask_enabled, "proactive": s.proactive_enabled}


@router.get("/health/ready", dependencies=[Service])
async def ready(c: C) -> dict[str, object]:
    """Readiness: can we reach what Ask needs? (Redis, model key, graph.)"""
    checks: dict[str, str] = {}
    try:
        await c.redis.ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "down"
    checks["model"] = "ok" if c.llm.configured("large") else "not_configured"
    checks["graph"] = "configured" if c.graph.enabled else "off"
    checks["vectors"] = "configured" if c.settings.weaviate_url else "off"
    status = "ok" if checks["redis"] == "ok" and checks["model"] == "ok" else "degraded"
    return {"status": status, "checks": checks}


@router.post("/agent/run", response_model=AgentRunResponse, dependencies=[Service])
async def agent_run(
    body: AgentRunRequest,
    c: C,
    x_requester_assertion: Annotated[str | None, Header()] = None,
    x_tenant_id: Annotated[str | None, Header()] = None,
) -> AgentRunResponse:
    if x_tenant_id and x_tenant_id != body.tenant_id:
        raise HTTPException(status_code=403, detail="tenant_mismatch")
    return await c.ask.run(body, x_requester_assertion)


@router.get("/apps", dependencies=[Service])
async def apps(c: C) -> dict[str, object]:
    """The app packs this build supports (ids, Corsair app ids, domains)."""
    return {
        "apps": [
            {"id": p.id, "label": p.label, "app": p.app, "domains": sorted(d.value for d in p.domains), "live_search": p.live_search}
            for p in c.registry.packs
        ]
    }


@router.get("/proactive/stats", dependencies=[Service])
async def proactive_stats(
    c: C, tenant_id: TenantId, day: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
) -> dict[str, object]:
    return {"tenant_id": tenant_id, "counts": await c.stats.day(tenant_id, day)}


@router.get("/proactive/digest", dependencies=[Service])
async def proactive_digest(c: C, tenant_id: TenantId, user_id: UserId, limit: int = Query(default=20, ge=1, le=50)) -> dict[str, object]:
    """'Worth knowing' items (no card was made). The backend shows them as a quiet summary."""
    return {"items": await c.digest.list(tenant_id, user_id, limit)}
