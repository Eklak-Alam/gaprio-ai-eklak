"""Request guards. Only gaprio-backend may call us: it proves itself with X-Service-Token."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, Request

from app.container import Container
from app.core.config import Settings


def container(request: Request) -> Container:
    c: Container | None = getattr(request.app.state, "container", None)
    if c is None:
        raise HTTPException(status_code=503, detail="unavailable")
    return c


def require_service(request: Request, x_service_token: str | None = Header(default=None)) -> None:
    settings: Settings = request.app.state.settings
    expected = settings.service_token
    if not expected:
        # No token configured: refuse in production, allow locally so development works out of the box
        if settings.is_production:
            raise HTTPException(status_code=503, detail="service_token_not_configured")
        return
    if not x_service_token or not hmac.compare_digest(x_service_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="invalid_service_token")
