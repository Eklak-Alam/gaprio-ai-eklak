"""Hand a checked proposal to the backend: one approval card per step (Corsair previews each first).

`channel` says where the member decides:
  "chat"   Ask: the card is shown inline in the conversation ("Should I do this?" Approve / Reject)
  "inbox"  proactive: notification + Actions page
The backend de-duplicates by (run_id, step_id), so retrying a submit never makes two cards.
"""

from __future__ import annotations

from app.contracts.proposals import Proposal, SubmittedProposal, SubmittedStep
from app.core.errors import BackendError
from app.core.logging import get_logger
from app.integrations.backend import BackendClient

logger = get_logger("submit")


async def submit(backend: BackendClient, proposal: Proposal, *, run_id: str, channel: str) -> SubmittedProposal:
    out = SubmittedProposal(proposal_id=proposal.proposal_id)
    for step in proposal.steps:
        try:
            action, duplicate = await backend.propose(
                tenant_id=proposal.tenant_id,
                user_id=proposal.member_id,
                tool=step.tool,
                parameters=step.parameters,
                reason=step.reason,
                evidence=proposal.evidence,
                run_id=run_id,
                step_id=step.step_id,
                source_event_id=proposal.source_event_id,
                channel=channel,
            )
            out.steps.append(
                SubmittedStep(
                    step_id=step.step_id,
                    tool=step.tool,
                    action_id=str(action.get("id") or "") or None,
                    status=str(action.get("status") or "PROPOSED"),
                    summary=str(action.get("summary") or step.reason)[:500],
                    targets=action.get("targets"),
                    duplicate=duplicate,
                )
            )
        except BackendError as exc:
            # A preview can refuse (missing permission, bad parameters): keep the reason, go on
            logger.info("propose %s refused: %s", step.tool, exc.code)
            out.steps.append(
                SubmittedStep(step_id=step.step_id, tool=step.tool, status="REFUSED", error_code=exc.code, error_message=exc.message[:300])
            )
            if exc.retryable and exc.http_status in (0, 502, 503, 504):
                break  # the backend or Corsair is down: don't hammer it with the remaining steps
    return out
