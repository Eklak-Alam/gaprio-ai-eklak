"""Stage 1 — the free gate: rules only, before any model call or I/O.

Corsair already dropped casual talk, bots and Gaprio's own changes; this repeats the critical
checks (defence in depth — the source may change) and adds the per-domain rules.
"""

from __future__ import annotations

from app.contracts.events import AppEvent, Origin
from app.domains.base import RuleVerdict
from app.domains.handlers import handler_for


def gate(event: AppEvent, *, max_age_minutes: int) -> RuleVerdict | None:
    """→ a final verdict (ignore/notify) or None to continue to the classifier."""
    if event.origin == Origin.GAPRIO:
        return RuleVerdict("ignore", "made_by_gaprio")  # loop guard: never react to our own changes
    if event.actor.is_bot or event.origin == Origin.BOT:
        return RuleVerdict("ignore", "bot")
    if event.age_minutes() > max_age_minutes:
        return RuleVerdict("ignore", "too_old")
    if not (event.preview.strip() or event.title.strip()):
        return RuleVerdict("ignore", "empty")
    return handler_for(event.domain).rule(event)
