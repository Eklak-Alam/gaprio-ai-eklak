"""GitHub: issues, pull requests, comments and reviews (code domain)."""

from __future__ import annotations

import re
from typing import Any

from app.apps.base import AppPack, Rendered, facts, mapping, name_of, objects, sections, text
from app.contracts.events import AppEvent, Domain
from app.contracts.records import Pointer
from app.integrations.corsair import NativeRecord

_ISSUE_URL = re.compile(r"github\.com/([^/]+/[^/]+)/(?:issues|pull)/(\d+)")


class GitHubPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        m = _ISSUE_URL.search(f.get("url") or f.get("external_id") or "")
        return f"github:{m.group(1)}#{m.group(2)}" if m else "github:" + f.get("external_id", "")

    def thread_read(self, event: AppEvent) -> tuple[str, dict[str, Any]] | None:
        m = _ISSUE_URL.search(event.url or event.external_id)
        return ("github_get_issue", {"repo": m.group(1), "number": int(m.group(2))}) if m else None

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        data = record.data
        ext = text(data.get("locator") or data.get("html_url") or data.get("id"))
        return Pointer(source=self.id, resource_type=record.resource_type, external_id=ext, method="native") if ext else None

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        number = text(raw.get("number"))
        labels = ", ".join(text(x.get("name")) for x in objects(raw.get("labels")))
        head = facts(
            [
                ("Pull request" if record.resource_type == "pull_request" else "Issue", f"#{number} {text(raw.get('title'))}"),
                ("Repository", text(raw.get("repo_full_name") or mapping(raw.get("repository")).get("full_name"))),
                ("State", text(raw.get("state")) + (" (merged)" if raw.get("merged") else "")),
                ("Author", name_of(raw.get("user"))),
                ("Assignees", ", ".join(name_of(a) for a in objects(raw.get("assignees")))),
                ("Labels", labels),
                ("Updated", text(raw.get("updated_at"))[:16]),
            ]
        )
        pairs = [(f"{record.resource_type}:{external_id}", head + "\n\n" + text(raw.get("body")))]
        for key in ("issue_comments", "comments", "review_comments", "reviews"):
            for c in objects(raw.get(key))[-30:]:
                body = text(c.get("body"))
                if body.strip():
                    pairs.append(
                        (
                            f"comment:{text(c.get('id'))}",
                            f"{name_of(c.get('user'))} ({text(c.get('created_at') or c.get('submitted_at'))[:10]}): {body}",
                        )
                    )
        return Rendered(title=text(raw.get("title")) or "GitHub item", url=text(raw.get("html_url")), sections=sections(pairs))


PACK = GitHubPack(
    id="github",
    label="GitHub",
    app="github",
    etl_source="github",
    kinds={
        "issue": (Domain.CODE, "issue"),
        "pull_request": (Domain.CODE, "pull_request"),
        "comment": (Domain.CODE, "comment"),
        "review": (Domain.CODE, "review"),
        "discussion": (Domain.CODE, "discussion"),
    },
    index_types={"issue": "issue", "pull_request": "pull_request"},
    tool_prefixes=("github_",),
    hints=(
        "Comment on the existing issue or PR instead of opening a new one. Never close, merge or "
        "change labels unless asked. Use owner/repo and the number from the evidence."
    ),
)
