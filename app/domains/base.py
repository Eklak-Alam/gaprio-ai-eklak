"""Domain handlers: what to do about a kind of work, the same for every app of that kind.

Seven domains (conversation, email, task, meeting, document, calendar, code). A handler gives the
proactive pipeline:
  * `rule(event)`     a cheap verdict before any model call (or None to let the classifier decide)
  * `guide`           what "needs action" means here, for the classifier prompt
  * `plays`           the usual helpful actions, for the planner prompt
  * `tool_words`      words that find the right tools in the member's catalogue
  * `context`         which context the builder gathers (thread, open work, people, free time)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.contracts.events import AppEvent, Domain

Outcome = Literal["ignore", "notify", "act"]


@dataclass(frozen=True)
class RuleVerdict:
    outcome: Outcome
    reason: str
    category: str = ""
    urgency: str = ""


@dataclass(frozen=True)
class ContextNeeds:
    thread: bool = True  # read the record/thread live
    related: bool = True  # index search around the event's words
    people: bool = True  # resolve the people involved
    open_work: bool = False  # existing open tasks/issues that may already cover it
    calendar: bool = False  # the member's upcoming events (for scheduling)


@dataclass(frozen=True)
class DomainHandler:
    domain: Domain
    guide: str
    plays: str
    tool_words: tuple[str, ...] = ()
    context: ContextNeeds = field(default_factory=ContextNeeds)

    def rule(self, event: AppEvent) -> RuleVerdict | None:
        """Shared rules; subclasses add their own and fall back to these."""
        if event.op == "deleted":
            return RuleVerdict("ignore", "deleted")
        return None
