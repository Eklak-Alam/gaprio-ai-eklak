"""The HTTP contract with gaprio-backend for Ask (`POST /api/v1/agent/run`).

The backend (src/modules/assistant/gaprioAi.client.js) reads `message`, `citations`, `coverage`,
`warnings`, `ui` and `execution_time_ms`. `actions`, `intent` and `path` are new and additive: the
backend ignores fields it does not know, so they are safe to send before it relays them.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

Intent = Literal["answer", "act", "answer_then_act", "chat"]
AskPath = Literal["fast", "lookup", "deep", "act", "chat", "none"]


class AgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    tenant_id: str = Field(pattern=ID_PATTERN)
    user_id: str = Field(pattern=ID_PATTERN)
    conversation_id: str | None = Field(default=None, pattern=ID_PATTERN)
    query: str = Field(min_length=1, max_length=8000)
    timezone: str | None = Field(default=None, max_length=64)


class Citation(BaseModel):
    """One source of the answer, in the order of its [n] markers. Shape kept from the previous service."""

    evidence_id: str
    resource_id: str
    source_system: str
    source_url: str | None = None
    anchor: str
    content_snippet: str
    fetched_at: str | None = None
    title: str | None = None


class ActionCard(BaseModel):
    """A drafted change waiting for the member's Approve / Reject in the chat."""

    action_id: str | None  # backend ProposedAction id (None if the backend refused it)
    step_id: str
    tool: str
    app: str
    summary: str
    reason: str
    parameters: dict[str, Any]
    targets: Any = None
    risk: str = "medium"
    reversible: bool = True
    status: str = "PROPOSED"
    channel: str = "chat"
    error: dict[str, str] | None = None


class AgentRunResponse(BaseModel):
    message: str
    citations: list[Citation] = Field(default_factory=list)
    coverage: Literal["complete", "partial", "none"] = "complete"
    warnings: list[str] = Field(default_factory=list)
    ui: str | None = None
    execution_time_ms: int = 0
    intent: Intent = "answer"
    path: AskPath = "fast"
    actions: list[ActionCard] = Field(default_factory=list)
    needs_confirmation: list[str] = Field(default_factory=list)
    question: str | None = None  # a clarifying question instead of guessing
