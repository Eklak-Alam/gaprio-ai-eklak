"""Plans and proposals (architecture contracts 2–5): what the planner hands to the approval step.

A Proposal is one or more steps; every step is one Corsair tool call that the backend previews, the
member approves, and Corsair runs once with a signed grant. Nothing here can run anything by itself.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.events import AppEvent

Risk = Literal["low", "medium", "high"]
ProposalSource = Literal["ask", "proactive"]


class ContextBundle(BaseModel):
    """Everything the planner may use (contract 2). Every text item carries an evidence id."""

    event: AppEvent | None = None
    member: dict[str, Any] = Field(default_factory=dict)  # user_id, timezone, now …
    request: str = ""  # Ask: the member's own words
    thread: list[dict[str, Any]] = Field(default_factory=list)
    related: list[dict[str, Any]] = Field(default_factory=list)
    people: list[dict[str, Any]] = Field(default_factory=list)
    recent_gaprio_actions: list[dict[str, Any]] = Field(default_factory=list)
    recent_declines: list[dict[str, Any]] = Field(default_factory=list)


class ProposalStep(BaseModel):
    model_config = ConfigDict(frozen=True)
    step_id: str
    tool: str
    parameters: dict[str, Any]
    reason: str  # one sentence the member reads on the card
    evidence_ids: tuple[str, ...] = ()
    risk: Risk = "medium"
    reversible: bool = True
    depends_on: tuple[str, ...] = ()  # step ids whose results this step uses


class Proposal(BaseModel):
    proposal_id: str
    source: ProposalSource
    tenant_id: str
    member_id: str
    summary: str = ""
    steps: list[ProposalStep] = Field(default_factory=list)
    evidence: list[dict[str, str]] = Field(default_factory=list)  # card links
    source_event_id: str | None = None
    needs_confirmation: list[str] = Field(default_factory=list)  # bulk / external / irreversible


class SubmittedStep(BaseModel):
    """What the backend made of one step: its approval card (ProposedAction)."""

    step_id: str
    tool: str
    action_id: str | None = None  # backend ProposedAction id
    status: str = "PROPOSED"
    summary: str = ""
    targets: Any = None
    duplicate: bool = False
    error_code: str | None = None
    error_message: str | None = None


class SubmittedProposal(BaseModel):
    proposal_id: str
    steps: list[SubmittedStep] = Field(default_factory=list)

    @property
    def ok(self) -> list[SubmittedStep]:
        return [s for s in self.steps if s.action_id and not s.error_code]


class ActionOutcome(BaseModel):
    """One state change of a backend action (stream:{tenant}:actions.v1, contract 5)."""

    type: str  # proposed | approved | succeeded | unknown | failed | rejected
    action_id: str
    tenant_id: str
    member_id: str
    tool: str
    app: str = ""
    status: str = ""
    summary: str = ""
    source: str = "ai"
    run_id: str = ""
    source_event_id: str = ""
    external_url: str = ""
    error_code: str = ""
    at: str = ""
