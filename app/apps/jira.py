"""Jira Cloud: issues and comments (task domain). Status moves only through transitions."""

from __future__ import annotations

from typing import Any

from app.apps.base import AppPack, Rendered, facts, mapping, name_of, objects, sections, text
from app.contracts.events import AppEvent, Domain
from app.contracts.records import Pointer
from app.integrations.corsair import NativeRecord


class JiraPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        # comments carry their issue key in `where`; issues are their own thread
        key = f.get("where", "") if f.get("entity") == "comment" else f.get("external_id", "")
        return "jira:" + key

    def index_external_id(self, entity_type: str, raw_id: str) -> str:
        return raw_id.split(":", 1)[0] if entity_type == "comment" else raw_id

    def thread_read(self, event: AppEvent) -> tuple[str, dict[str, Any]] | None:
        key = event.where if event.kind == "comment" else event.external_id
        return ("jira_get_issue", {"key": key}) if key else None

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        key = text(record.data.get("key"))
        return Pointer(source=self.id, resource_type="task", external_id=key, method="native") if key else None

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        f = mapping(raw.get("fields"))
        key = text(raw.get("key")) or external_id
        head = facts(
            [
                ("Issue", f"{key} {text(f.get('summary'))}"),
                ("Type", text(mapping(f.get("issuetype")).get("name"))),
                ("Status", text(mapping(f.get("status")).get("name"))),
                ("Priority", text(mapping(f.get("priority")).get("name"))),
                ("Assignee", name_of(f.get("assignee")) or "Unassigned"),
                ("Reporter", name_of(f.get("reporter"))),
                ("Project", text(mapping(f.get("project")).get("name"))),
                (
                    "Parent",
                    f"{text(mapping(f.get('parent')).get('key'))} {text(mapping(mapping(f.get('parent')).get('fields')).get('summary'))}".strip(),
                ),
                ("Sprint", ", ".join(f"{text(s.get('name'))} ({text(s.get('state'))})" for s in objects(raw.get("sprints")))),
                ("Labels", ", ".join(x for x in f.get("labels") or [] if isinstance(x, str))),
                ("Due", text(f.get("duedate"))),
                ("Updated", text(f.get("updated"))[:16]),
            ]
        )
        pairs = [("task:" + key, head)]
        if text(raw.get("description_text")).strip():
            pairs.append(("description:" + key, text(raw.get("description_text"))))
        for c in objects(raw.get("comments"))[-30:]:
            body = text(c.get("body_text")).strip()
            if body:
                pairs.append(
                    ("comment:" + text(c.get("id")), f"{text(c.get('author')) or 'Someone'} ({text(c.get('created'))[:10]}): {body}")
                )
        history = [
            f"{text(h.get('created'))[:16]} {name_of(h.get('author')) or 'Someone'}: "
            + "; ".join(
                f"{text(i.get('field'))} {text(i.get('from')) or '-'} -> {text(i.get('to')) or '-'}" for i in objects(h.get("items"))
            )
            for h in objects(raw.get("history"))[-15:]
        ]
        if history:
            pairs.append(("history:" + key, "\n".join(history)))
        return Rendered(title=f"{key}: {text(f.get('summary'))}", url=text(raw.get("url")), sections=sections(pairs))


PACK = JiraPack(
    id="jira",
    label="Jira",
    app="jira",
    etl_source="jira",
    kinds={"issue": (Domain.TASK, "issue"), "comment": (Domain.TASK, "comment")},
    index_types={"task": "task", "comment": "task"},
    tool_prefixes=("jira_",),
    hints=(
        "Status changes go through jira_get_transitions then jira_transition_issue with a listed "
        "transition id. Assignees are account ids (jira_find_user). Comment before reassigning."
    ),
)
