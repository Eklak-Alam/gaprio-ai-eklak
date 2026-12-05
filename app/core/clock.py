"""One clock per member time zone, used for understanding, prompts and tool parameters.

"Today", "tomorrow" and "3pm" mean the member's local time. Unknown zone names fall back to the
service default, then UTC, so a bad value never breaks a request.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def zone(name: str | None, fallback: str = "UTC") -> tzinfo:
    for candidate in (name, fallback):
        if candidate:
            try:
                return ZoneInfo(candidate)
            except (ZoneInfoNotFoundError, ValueError, OSError):
                continue
    return UTC


@dataclass(frozen=True)
class Clock:
    timezone: str
    now: datetime  # aware, in the member's zone

    @classmethod
    def for_member(cls, timezone: str | None, fallback: str = "UTC") -> Clock:
        tz = zone(timezone, fallback)
        name = getattr(tz, "key", None) or "UTC"
        return cls(timezone=name, now=datetime.now(tz))

    def describe(self) -> dict[str, str]:
        """What prompts get: the local date, weekday, time and zone."""
        return {
            "today": self.now.strftime("%Y-%m-%d"),
            "weekday": self.now.strftime("%A"),
            "local_time": self.now.strftime("%H:%M"),
            "timezone": self.timezone,
            "utc_now": self.now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }


def parse_time(value: str | None) -> datetime | None:
    """ISO-8601 (with Z) → aware datetime; None for anything unparseable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def utcnow() -> datetime:
    return datetime.now(UTC)
