"""The shared event shape every app pack normalizes into (architecture contract 1).

Two wire formats map onto it:
  * `knowledge.changed.v1` (ETL, published after the graph write; the target design)
  * `events.v1` (Corsair's rule-filtered stream; what runs today)
See app/proactive/sources.py for the readers.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.core.clock import parse_time


class Domain(StrEnum):
    """What kind of work an event is about. Logic lives per domain, not per app."""

    CONVERSATION = "conversation"
    EMAIL = "email"
    TASK = "task"
    MEETING = "meeting"
    DOCUMENT = "document"
    CALENDAR = "calendar"
    CODE = "code"


class Origin(StrEnum):
    HUMAN = "human"
    BOT = "bot"
    GAPRIO = "gaprio"


class Actor(BaseModel):
    model_config = ConfigDict(frozen=True)
    person_id: str = ""
    name: str = ""
    email: str = ""
    is_bot: bool = False


class AppEvent(BaseModel):
    """One change in one app, relevant to one member (`member_id`)."""

    model_config = ConfigDict(frozen=True)
    event_id: str
    tenant_id: str
    member_id: str  # the Gaprio user this event is judged for
    app: str  # app pack id: slack, gmail, github …
    domain: Domain
    kind: str  # message, thread, issue, task, comment, meeting, event …
    op: str = "created"  # created | updated | deleted
    external_id: str = ""
    gaprio_id: str = ""
    version: str = ""
    thread_id: str = ""  # groups events for debounce (a Slack thread, an email thread, an issue)
    actor: Actor = Field(default_factory=Actor)
    origin: Origin = Origin.HUMAN
    from_member: bool = False  # the member wrote it themselves
    where: str = ""  # "#eng", "ENG-12", "Q3 deck.docx" …
    title: str = ""
    preview: str = ""  # short; full text is read live when needed
    url: str = ""
    occurred_at: str = ""
    published_at: str = ""
    priority: str = "normal"  # low | normal | high
    signals: dict[str, bool] = Field(default_factory=dict)
    mentions_member: bool = False
    direct: bool = False  # a DM / email addressed to the member / assigned to them

    def age_minutes(self, now: datetime | None = None) -> float:
        when = parse_time(self.published_at) or parse_time(self.occurred_at)
        if when is None:
            return 0.0
        return ((now or datetime.now(UTC)) - when).total_seconds() / 60

    def for_model(self) -> dict[str, object]:
        """What a prompt sees. `text` is wrapped as untrusted by the caller."""
        return {
            "app": self.app,
            "kind": self.kind,
            "change": self.op,
            "from": self.actor.name or self.actor.email or "unknown",
            "from_a_bot": self.actor.is_bot,
            "written_by_the_member": self.from_member,
            "where": self.where,
            "title": self.title,
            "when": self.occurred_at,
            "addressed_to_member": self.direct,
            "mentions_member": self.mentions_member,
            "hints": sorted(k for k, v in self.signals.items() if v),
        }

    def evidence(self) -> list[dict[str, str]]:
        """Evidence links for an approval card (backend: up to 10 {title,url,app,quote})."""
        title = self.title or (f"{self.app} · {self.where}" if self.where else self.app)
        item: dict[str, str] = {"title": title[:300], "app": self.app}
        if self.url.startswith(("http://", "https://")):
            item["url"] = self.url[:2000]
        if self.preview.strip():
            item["quote"] = self.preview.strip()[:400]
        return [item]
