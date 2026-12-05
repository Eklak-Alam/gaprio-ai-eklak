"""Every app pack, looked up by any of its names. Add a new app: write its pack, add it to PACKS."""

from __future__ import annotations

from app.apps import asana, github, gmail, google_calendar, google_drive, jira, linear, meetings, slack
from app.apps.base import AppPack

PACKS: tuple[AppPack, ...] = (
    slack.PACK,
    gmail.PACK,
    github.PACK,
    asana.PACK,
    jira.PACK,
    linear.PACK,
    google_calendar.PACK,
    google_drive.PACK,
    meetings.ZOOM,
    meetings.FIREFLIES,
)


class AppRegistry:
    def __init__(self, packs: tuple[AppPack, ...] = PACKS) -> None:
        self.packs = packs
        self._by_name: dict[str, AppPack] = {}
        for pack in packs:
            for name in {pack.id, pack.app, pack.etl_source}:
                if name in self._by_name and self._by_name[name] is not pack:
                    raise ValueError(f"two app packs claim the name {name!r}")
                self._by_name[name] = pack

    def get(self, name: str) -> AppPack | None:
        """By gaprio-ai source, Corsair app id or ETL source ("google_drive" = "googledrive")."""
        return self._by_name.get(name)

    def for_tool(self, tool_name: str) -> AppPack | None:
        return next((p for p in self.packs if p.owns_tool(tool_name)), None)

    def ids(self) -> list[str]:
        return [p.id for p in self.packs]

    def etl_sources(self, sources: frozenset[str] | set[str]) -> list[str]:
        """gaprio-ai source names the member connected → the ETL source names to filter the index by."""
        return sorted({p.etl_source for s in sources if (p := self.get(s))})


registry = AppRegistry()
