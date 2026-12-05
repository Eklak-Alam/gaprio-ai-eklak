"""Asana: tasks and their stories (task domain)."""

from __future__ import annotations

from app.apps.base import AppPack, Rendered, facts, mapping, name_of, objects, sections, text
from app.contracts.events import Domain
from app.integrations.corsair import NativeRecord


class AsanaPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        url = f.get("url", "")
        return "asana:" + (url.rstrip("/").rsplit("/", 1)[-1] if url else f.get("external_id", ""))

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        if record.resource_type == "attachment":
            return Rendered(title=text(raw.get("name")) or "Asana attachment", url=text(raw.get("view_url")), sections=[])
        projects = ", ".join(text(mapping(m.get("project")).get("name")) for m in objects(raw.get("memberships")))
        head = facts(
            [
                ("Task", text(raw.get("name"))),
                ("Done", "yes" if raw.get("completed") else "no"),
                ("Assignee", name_of(raw.get("assignee")) or "nobody"),
                ("Due", text(raw.get("due_on") or raw.get("due_at"))),
                ("Projects", projects),
                ("Section", ", ".join(text(mapping(m.get("section")).get("name")) for m in objects(raw.get("memberships")))),
                ("Updated", text(raw.get("modified_at"))[:16]),
            ]
        )
        pairs = [("task:" + external_id, head + ("\n\n" + text(raw.get("notes")) if raw.get("notes") else ""))]
        for story in objects(raw.get("stories"))[-30:]:
            if story.get("resource_subtype") == "comment_added" and text(story.get("text")).strip():
                pairs.append(
                    (
                        "story:" + text(story.get("gid")),
                        f"{name_of(story.get('created_by'))} ({text(story.get('created_at'))[:10]}): {text(story.get('text'))}",
                    )
                )
        for sub in objects(raw.get("subtasks"))[:20]:
            pairs.append(
                ("subtask:" + text(sub.get("gid")), f"Subtask: {text(sub.get('name'))} ({'done' if sub.get('completed') else 'open'})")
            )
        return Rendered(title=text(raw.get("name")) or "Asana task", url=text(raw.get("permalink_url")), sections=sections(pairs))


PACK = AsanaPack(
    id="asana",
    label="Asana",
    app="asana",
    etl_source="asana",
    kinds={"task": (Domain.TASK, "task"), "story": (Domain.TASK, "comment")},
    index_types={"task": "task"},
    tool_prefixes=("asana_",),
    hints=(
        "Check for an existing task before creating one; prefer a comment or an update. Use the "
        "project and workspace ids from the evidence or a read tool, never invented gids."
    ),
)
