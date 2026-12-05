"""Stage 4 — the AI filter: does this need the member to act? One small-model call.

Three outcomes:
  ignore  nothing to do (most events)
  notify  worth knowing, nothing to draft → goes to the daily digest, no card
  act     needs action → context, plan, approval card
When unsure, the answer is "no": a missed nudge is cheaper than a wrong card.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.contracts.events import AppEvent
from app.core.clock import Clock
from app.core.coerce import one_of
from app.core.untrusted import RULE, wrap
from app.domains.base import Outcome
from app.domains.handlers import handler_for
from app.integrations.llm import LLM

CATEGORIES = ("request", "question", "commitment", "assignment", "deadline", "meeting follow-up", "risk", "fyi")
URGENCY = ("now", "today", "this week", "later")

SYSTEM = """You decide whether something that just happened in a member's work apps needs them to act.

{rule}

The member is the person Gaprio works for. Return JSON only:
{{"needs_action": true|false, "outcome": "ignore|notify|act", "category": one of {categories},
 "urgency": one of {urgency}, "confidence": 0..1, "why": "<one short sentence>"}}

- "act": the member should do something and a draft (reply, task, comment, event) would help.
- "notify": the member should know (a decision, a cancellation, a risk) but there's nothing to draft.
- "ignore": no action for the member — chatter, FYI, already handled, addressed to someone else.
If you are unsure, choose "ignore" with low confidence.

For this kind of work ({domain}): {guide}
Today is {today} ({weekday}), {local_time} {timezone}."""


@dataclass(frozen=True)
class Verdict:
    outcome: Outcome
    category: str
    urgency: str
    confidence: float
    why: str


async def classify(
    llm: LLM, event: AppEvent, earlier: list[AppEvent], clock: Clock, *, min_confidence: float, timeout: float = 12.0
) -> Verdict:
    h = handler_for(event.domain)
    system = SYSTEM.format(
        rule=RULE, categories=list(CATEGORIES), urgency=list(URGENCY), domain=event.domain.value, guide=h.guide, **clock.describe()
    )
    user = {
        "event": event.for_model(),
        "text": wrap(event.preview, 1500),
        "earlier_in_thread": [{"from": e.actor.name, "text": wrap(e.preview, 400)} for e in earlier[-8:]],
    }
    data = await llm.json("small", system, user, max_tokens=250, timeout=timeout)
    outcome: Outcome = one_of(data.get("outcome"), ("ignore", "notify", "act"), "ignore")
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        confidence = 0.0
    if not data.get("needs_action") and outcome == "act":
        outcome = "notify"
    if outcome != "ignore" and confidence < min_confidence:
        outcome = "ignore"  # unsure → no
    return Verdict(
        outcome=outcome,
        category=one_of(data.get("category"), CATEGORIES, "fyi"),
        urgency=one_of(data.get("urgency"), URGENCY, "later"),
        confidence=confidence,
        why=str(data.get("why") or "")[:200],
    )
