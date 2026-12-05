"""Who is asking, and through which app connections they may read (resolved by the backend).

Field names match the backend's `POST /api/v1/internal/retrieval/context` response
(gaprio-backend/src/modules/retrieval/retrieval.service.js) and Corsair's grant check
(gaprio-corsair/src/services/retrieval/auth.ts). Do not rename them.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ConnectorGrant(BaseModel):
    """One connected app of one member. Corsair re-checks it against the live connection."""

    model_config = ConfigDict(frozen=True)
    tenant_id: str
    user_id: str
    connector_id: str
    grant_id: str
    source_system: str  # gaprio-ai source name: slack, gmail, google_drive …
    source_principal_id: str
    generation: str


class ProcessingPolicy(BaseModel):
    input_limits: dict[str, int] = Field(default_factory=dict)
    max_output_tokens: int = 1500


class Actor(BaseModel):
    """A verified member for one request. `authorization_ref` is opaque: only Corsair can verify it."""

    model_config = ConfigDict(frozen=True)
    tenant_id: str
    user_id: str
    request_id: str
    conversation_id: str | None = None
    authorization_ref: SecretStr
    grants: tuple[ConnectorGrant, ...] = ()
    processing: ProcessingPolicy = Field(default_factory=ProcessingPolicy)
    timezone: str | None = None

    def grant(self, source: str) -> ConnectorGrant | None:
        return next((g for g in self.grants if g.source_system == source), None)

    @property
    def sources(self) -> frozenset[str]:
        return frozenset(g.source_system for g in self.grants)


class Member(BaseModel):
    """A member as the proactive side knows them (from an event): no read authority by itself."""

    model_config = ConfigDict(frozen=True)
    tenant_id: str
    user_id: str
    timezone: str | None = None
