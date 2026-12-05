"""The app pack: everything app-specific lives here, so adding an app is one file + one registry line.

An app pack knows four things about its app and nothing else:
  1. names   — its id in each system (gaprio-ai source, Corsair app/tool prefix, ETL source)
  2. events  — how a Corsair `events.v1` entry becomes the shared AppEvent (domain, kind, thread)
  3. reading — how a record Corsair read live becomes citable sections, and search hits pointers
  4. hints   — short notes for the planner ("reply in the thread", "Jira moves via transitions")

Logic about *what to do* (classify, plan, policy) lives in the domain handlers and the pipeline, the
same for every app. See docs/ADDING_AN_APP.md.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.contracts.events import Actor, AppEvent, Domain, Origin
from app.contracts.records import Pointer, Section
from app.integrations.corsair import NativeRecord

MAX_SECTION = 4000


# ── Small, defensive readers for app JSON (apps send odd shapes; never raise on them) ─────────
def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, int | float | bool):
        return str(value)
    return ""


def mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def objects(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def name_of(person: Any) -> str:
    p = mapping(person)
    return text(p.get("displayName") or p.get("name") or p.get("real_name") or p.get("email") or p.get("emailAddress") or p.get("login"))


def facts(pairs: list[tuple[str, str]]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in pairs if v and v.strip())


def clip(body: str, limit: int = MAX_SECTION) -> str:
    body = body.strip()
    return body if len(body) <= limit else body[: limit - 1] + "…"


def bool_field(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class Rendered:
    """A live record turned into text the model can cite."""

    title: str
    url: str
    sections: list[Section]


@dataclass(frozen=True, eq=False)  # identity equality: packs are singletons, usable in sets
class AppPack:
    id: str  # gaprio-ai source name (backend grants, Corsair retrieval :source)
    label: str  # what members see: "Slack", "Google Calendar"
    app: str  # Corsair app id (events.v1 `app`, tool `app`): slack, googlecalendar …
    etl_source: str  # `source` value in Neo4j / Weaviate
    # Corsair event entity → (domain, kind)
    kinds: dict[str, tuple[Domain, str]] = field(default_factory=dict)
    # ETL entity_type → retrieval resource_type (how an index hit is read live)
    index_types: dict[str, str] = field(default_factory=dict)
    live_search: bool = True  # Corsair can search this app natively
    tool_prefixes: tuple[str, ...] = ()  # Corsair tool name prefixes: ("slack_",)
    hints: str = ""  # planner notes, one or two sentences

    # ── Names ────────────────────────────────────────────────────────────────────────────────
    @property
    def domains(self) -> frozenset[Domain]:
        return frozenset(d for d, _ in self.kinds.values())

    def owns_tool(self, tool_name: str) -> bool:
        return any(tool_name.startswith(p) for p in self.tool_prefixes)

    # ── Events ───────────────────────────────────────────────────────────────────────────────
    def thread_of(self, f: dict[str, str]) -> str:
        """What groups events for debounce and cooldown. Override when the app has threads."""
        return f.get("external_id", "")

    def is_direct(self, f: dict[str, str]) -> bool:
        """Addressed to the member (a DM, mail to them, assigned to them). Override per app."""
        return False

    def from_event(self, f: dict[str, str]) -> AppEvent | None:
        """events.v1 stream fields → AppEvent; None when this pack doesn't handle the entity."""
        entity = f.get("entity", "")
        if entity not in self.kinds:
            return None
        domain, kind = self.kinds[entity]
        try:
            signals = {k: bool(v) for k, v in json.loads(f.get("signals") or "{}").items()}
        except (ValueError, AttributeError):
            signals = {}
        made = bool_field(f.get("made_by_gaprio"))
        return AppEvent(
            event_id=f.get("event_id", ""),
            tenant_id=f.get("tenant_id", ""),
            member_id=f.get("user_id", ""),
            app=self.id,
            domain=domain,
            kind=kind,
            op=f.get("op") or "created",
            external_id=f.get("external_id", ""),
            thread_id=self.thread_of(f),
            actor=Actor(
                person_id=f.get("actor_id", ""),
                name=f.get("actor_name", ""),
                email=f.get("actor_email", ""),
                is_bot=bool_field(f.get("actor_is_bot")),
            ),
            origin=Origin.GAPRIO if made else Origin.HUMAN,
            from_member=bool_field(f.get("from_self")),
            where=f.get("where", ""),
            title=f.get("title", ""),
            preview=f.get("text", "")[:1500],
            url=f.get("url", ""),
            occurred_at=f.get("occurred_at", ""),
            published_at=f.get("published_at", ""),
            priority=f.get("priority") or "normal",
            signals=signals,
            mentions_member=signals.get("mention", False),
            direct=self.is_direct(f),
        )

    def thread_read(self, event: AppEvent) -> tuple[str, dict[str, Any]] | None:
        """The Corsair READ tool + parameters that fetch the event's whole thread/item (proactive
        context, which has no live-read authority of its own). None when the app has none."""
        return None

    # ── Reading ──────────────────────────────────────────────────────────────────────────────
    def pointer_from_index(self, hit: dict[str, Any]) -> Pointer | None:
        resource_type = self.index_types.get(str(hit.get("entity_type") or ""))
        raw_id = str(hit.get("source_id") or "")
        if not resource_type or not raw_id:
            return None
        return Pointer(
            source=self.id,
            resource_type=resource_type,
            external_id=self.index_external_id(str(hit.get("entity_type") or ""), raw_id),
            title=str(hit["title"]) if hit.get("title") else None,
            method=hit.get("method") or "graph",
            score=float(hit.get("score") or 0),
        )

    def index_external_id(self, entity_type: str, raw_id: str) -> str:
        """Child records (action items, comments) are read through their parent."""
        return raw_id

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        """A Corsair native-search record → pointer. Override when the id field differs."""
        data = record.data
        external_id = text(data.get("id") or data.get("gid") or data.get("key"))
        if not external_id:
            return None
        return Pointer(source=self.id, resource_type=record.resource_type, external_id=external_id, method="native")

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        """A record read live → title, link and citable sections. Every pack overrides this."""
        body = clip(json.dumps(record.data, ensure_ascii=False, default=str)[:MAX_SECTION])
        return Rendered(title=self.label, url="", sections=[Section(anchor=f"{record.resource_type}:{external_id}", text=body)])


def sections(pairs: list[tuple[str, str]]) -> list[Section]:
    return [Section(anchor=a, text=clip(t)) for a, t in pairs if t and t.strip()]


def iso_from_epoch(value: Any) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return text(value)
    if n > 1e12:
        n /= 1000
    return datetime.fromtimestamp(n, UTC).strftime("%Y-%m-%d %H:%M UTC")
