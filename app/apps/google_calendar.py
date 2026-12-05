"""Google Calendar: events (calendar domain). Times are the member's local time."""

from __future__ import annotations

from app.apps.base import AppPack, Rendered, facts, mapping, name_of, objects, sections, text
from app.contracts.events import Domain
from app.integrations.corsair import NativeRecord

REPLIES = {"accepted": "accepted", "declined": "declined", "tentative": "maybe", "needsAction": "no reply yet"}


def when(start: object, end: object) -> str:
    s, e = mapping(start), mapping(end)
    a = text(s.get("dateTime") or s.get("date"))
    b = text(e.get("dateTime") or e.get("date"))
    zone = text(s.get("timeZone"))
    return f"{a} → {b}" + (f" ({zone})" if zone else "") if a else ""


class CalendarPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        return "calendar:" + f.get("external_id", "")

    def is_direct(self, f: dict[str, str]) -> bool:
        return True  # it is on the member's own calendar

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        guests = [a for a in objects(raw.get("attendees")) if a.get("resource") is not True]
        mine = next((a for a in guests if a.get("self") is True), None)
        video = text(raw.get("hangoutLink")) or next(
            (
                text(e.get("uri"))
                for e in objects(mapping(raw.get("conferenceData")).get("entryPoints"))
                if e.get("entryPointType") == "video"
            ),
            "",
        )
        head = facts(
            [
                ("Event", text(raw.get("summary")) or "(No title)"),
                ("When", when(raw.get("start"), raw.get("end"))),
                ("Where", text(raw.get("location"))),
                ("Video call", video),
                ("Organizer", name_of(raw.get("organizer"))),
                ("Your reply", REPLIES.get(text(mine.get("responseStatus")), "") if mine else ""),
                ("Status", text(raw.get("status"))),
            ]
        )
        pairs = [("event:" + external_id, head)]
        if guests:
            lines = [f"{name_of(g) or 'Guest'} ({REPLIES.get(text(g.get('responseStatus')), 'no reply yet')})" for g in guests[:40]]
            pairs.append(("guests:" + external_id, "Guests:\n" + "\n".join(lines)))
        if text(raw.get("description")).strip():
            pairs.append(("description:" + external_id, text(raw.get("description"))))
        return Rendered(title=text(raw.get("summary")) or "Calendar event", url=text(raw.get("htmlLink")), sections=sections(pairs))


PACK = CalendarPack(
    id="google_calendar",
    label="Google Calendar",
    app="googlecalendar",
    etl_source="googlecalendar",
    kinds={"event": (Domain.CALENDAR, "event")},
    index_types={"event": "event"},
    tool_prefixes=("calendar_",),
    hints=(
        "Find a free slot with calendar_find_free_time before proposing a time. Use the member's "
        "time zone and ISO times with offsets. Invite only people named in the evidence."
    ),
)
