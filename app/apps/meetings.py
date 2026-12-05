"""Zoom and Fireflies: meetings, transcripts and action items (meeting domain)."""

from __future__ import annotations

from typing import Any

from app.apps.base import AppPack, Rendered, facts, mapping, objects, sections, text
from app.contracts.events import AppEvent, Domain
from app.integrations.corsair import NativeRecord

MAX_TURNS = 400


def _turns(sentences: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Consecutive sentences by one speaker → one turn, so citations point at a whole thought."""
    out: list[tuple[str, str]] = []
    speaker, first, clock = "", "", ""
    parts: list[str] = []
    for s in sentences[: MAX_TURNS * 4]:
        who = text(s.get("speaker_name") or s.get("speaker") or "Speaker")
        body = text(s.get("text") or s.get("raw_text")).strip()
        if not body:
            continue
        if who != speaker and parts:
            out.append((first, f"{clock}{speaker}: {' '.join(parts)}"))
            parts = []
        if not parts:
            speaker, first = who, text(s.get("index") or s.get("id") or len(out))
            start = s.get("start_time")
            clock = f"[{int(float(start)) // 60:02d}:{int(float(start)) % 60:02d}] " if isinstance(start, int | float) else ""
        parts.append(body)
    if parts:
        out.append((first, f"{clock}{speaker}: {' '.join(parts)}"))
    return out[:MAX_TURNS]


class MeetingPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        return f"{self.id}:" + (f.get("where") or f.get("external_id", ""))

    def thread_read(self, event: AppEvent) -> tuple[str, dict[str, Any]] | None:
        if event.kind != "meeting" or not event.external_id:
            return None
        return (f"{self.id}_get_meeting", {"id": event.external_id})

    def index_external_id(self, entity_type: str, raw_id: str) -> str:
        return raw_id.split(":", 1)[0] if entity_type == "action_item" else raw_id

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        summary = mapping(raw.get("summary"))
        if record.resource_type == "event":
            head = facts(
                [
                    ("Meeting", text(raw.get("title") or raw.get("topic"))),
                    ("Starts", text(raw.get("start"))),
                    ("Join", text(raw.get("join_url"))),
                ]
            )
            return Rendered(
                title=text(raw.get("title")) or "Meeting",
                url=text(raw.get("join_url")),
                sections=sections([("event:" + external_id, head), ("description:" + external_id, text(raw.get("agenda")))]),
            )
        people = [
            text(a.get("displayName") or a.get("name") or a.get("email"))
            for a in objects(raw.get("meeting_attendees") or raw.get("participants"))
        ]
        head = facts(
            [
                ("Meeting", text(raw.get("title"))),
                ("Date", text(raw.get("date_iso"))),
                ("Host", text(raw.get("host_name") or raw.get("host_email") or raw.get("organizer_email"))),
                ("Attendees", ", ".join(p for p in people[:30] if p)),
            ]
        )
        steps = summary.get("next_steps")
        items = "\n".join(text(s) for s in steps) if isinstance(steps, list) else text(summary.get("action_items"))
        pairs = [
            ("meeting:" + external_id, head),
            ("summary:" + external_id, text(summary.get("overview") or summary.get("short_summary"))),
            ("action_items:" + external_id, items.replace("**", "")),
            ("notes:" + external_id, text(summary.get("outline") or summary.get("bullet_gist") or summary.get("notes")).replace("**", "")),
        ]
        pairs += [(f"turn:{external_id}:{first}", body) for first, body in _turns(objects(raw.get("sentences")))]
        return Rendered(
            title=text(raw.get("title")) or "Meeting",
            url=text(raw.get("transcript_url") or raw.get("recording_url") or raw.get("url")),
            sections=sections(pairs),
        )


ZOOM = MeetingPack(
    id="zoom",
    label="Zoom",
    app="zoom",
    etl_source="zoom",
    kinds={
        "meeting": (Domain.MEETING, "meeting"),
        "action_item": (Domain.MEETING, "action_item"),
        "event": (Domain.CALENDAR, "event"),
    },
    index_types={"meeting": "meeting", "action_item": "meeting", "event": "event"},
    tool_prefixes=("zoom_",),
    hints="Schedule follow-ups with zoom_create_meeting only when the member asked for a meeting.",
)

FIREFLIES = MeetingPack(
    id="fireflies",
    label="Fireflies",
    app="fireflies",
    etl_source="fireflies",
    kinds={"meeting": (Domain.MEETING, "meeting"), "action_item": (Domain.MEETING, "action_item")},
    index_types={"meeting": "meeting", "action_item": "meeting"},
    tool_prefixes=("fireflies_",),
    hints="Fireflies is read-only: turn its action items into tasks in the member's task app.",
)
