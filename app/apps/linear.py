"""Linear: issues and comments (task domain)."""

from __future__ import annotations

from typing import Any

from app.apps.base import AppPack, Rendered, facts, mapping, name_of, objects, sections, text
from app.contracts.events import AppEvent, Domain
from app.contracts.records import Pointer
from app.integrations.corsair import NativeRecord


class LinearPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        key = f.get("where", "") if f.get("entity") == "comment" else f.get("external_id", "")
        return "linear:" + key

    def thread_read(self, event: AppEvent) -> tuple[str, dict[str, Any]] | None:
        key = event.where if event.kind == "comment" else event.external_id
        return ("linear_get_issue", {"key": key}) if key else None

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        key = text(record.data.get("identifier"))
        return Pointer(source=self.id, resource_type="task", external_id=key, method="native") if key else None

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        key = text(raw.get("identifier")) or external_id
        head = facts(
            [
                ("Issue", f"{key} {text(raw.get('title'))}"),
                ("Status", text(mapping(raw.get("state")).get("name"))),
                ("Priority", text(raw.get("priorityLabel"))),
                ("Assignee", name_of(raw.get("assignee")) or "nobody"),
                ("Team", text(mapping(raw.get("team")).get("name"))),
                ("Project", text(mapping(raw.get("project")).get("name"))),
                ("Cycle", text(mapping(raw.get("cycle")).get("name"))),
                ("Due", text(raw.get("dueDate"))),
                ("Labels", ", ".join(text(x.get("name")) for x in objects(raw.get("labels")))),
                ("Updated", text(raw.get("updatedAt"))[:16]),
            ]
        )
        pairs = [("task:" + key, head)]
        if text(raw.get("description")).strip():
            pairs.append(("description:" + key, text(raw.get("description"))))
        for c in objects(raw.get("comments"))[-30:]:
            body = text(c.get("body")).strip()
            if body:
                pairs.append(
                    ("comment:" + text(c.get("id")), f"{name_of(c.get('user')) or 'Someone'} ({text(c.get('createdAt'))[:10]}): {body}")
                )
        return Rendered(title=f"{key}: {text(raw.get('title'))}", url=text(raw.get("url")), sections=sections(pairs))


PACK = LinearPack(
    id="linear",
    label="Linear",
    app="linear",
    etl_source="linear",
    kinds={"issue": (Domain.TASK, "issue"), "comment": (Domain.TASK, "comment")},
    index_types={"task": "task"},
    tool_prefixes=("linear_",),
    hints="Use team ids from linear_list_teams. Comment on the existing issue before creating a new one.",
)
