"""Slack: messages and threads (conversation domain)."""

from __future__ import annotations

from typing import Any

from app.apps.base import AppPack, Rendered, iso_from_epoch, mapping, objects, sections, text
from app.contracts.events import AppEvent, Domain
from app.contracts.records import Pointer
from app.integrations.corsair import NativeRecord


class SlackPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        # "<channel>:<ts>" → the channel: a burst of chat in one channel is one conversation
        return "slack:" + f.get("external_id", "").split(":", 1)[0]

    def is_direct(self, f: dict[str, str]) -> bool:
        return f.get("where", "") == "direct message"

    def thread_read(self, event: AppEvent) -> tuple[str, dict[str, Any]] | None:
        channel, _, ts = event.external_id.partition(":")
        return ("slack_get_thread", {"channel": channel, "ts": ts}) if channel and ts else None

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        data = record.data
        if record.resource_type == "message":
            channel, ts = text(data.get("channel") or mapping(data.get("channel_info")).get("id")), text(data.get("ts"))
            if not channel or not ts:
                return None
            return Pointer(source=self.id, resource_type="message", external_id=f"{channel}:{ts}", method="native")
        return super().pointer_from_search(record)

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        raw = record.data
        if record.resource_type == "channel":
            body = "\n".join(
                filter(
                    None,
                    [text(raw.get("name")), text(mapping(raw.get("purpose")).get("value")), text(mapping(raw.get("topic")).get("value"))],
                )
            )
            return Rendered(title="#" + text(raw.get("name")), url="", sections=sections([("channel:" + external_id, body)]))
        if record.resource_type == "file":
            return Rendered(title=text(raw.get("name") or raw.get("title")) or "Slack file", url=text(raw.get("permalink")), sections=[])
        channel = text(raw.get("channel")) or external_id.split(":", 1)[0]
        who = text(mapping(raw.get("user_profile")).get("real_name") or raw.get("username") or raw.get("user"))
        pairs = [("message:" + external_id, f"{who}: {text(raw.get('text'))}" if who else text(raw.get("text")))]
        seen = {text(raw.get("ts"))}
        for reply in objects(raw.get("replies")):
            ts = text(reply.get("ts"))
            if not ts or ts in seen:
                continue
            seen.add(ts)
            name = text(mapping(reply.get("user_profile")).get("real_name") or reply.get("user"))
            stamp = iso_from_epoch(ts)
            pairs.append((f"message:{channel}:{ts}", f"[{stamp}] {name}: {text(reply.get('text'))}"))
        title = text(raw.get("channel_name"))
        return Rendered(
            title=f"Slack #{title}" if title else "Slack thread",
            url=text(raw.get("permalink")),
            sections=sections(pairs),
        )


PACK = SlackPack(
    id="slack",
    label="Slack",
    app="slack",
    etl_source="slack",
    kinds={"message": (Domain.CONVERSATION, "message")},
    index_types={"message": "message", "channel": "channel"},
    tool_prefixes=("slack_",),
    hints=(
        "Reply in the same thread (thread_ts) rather than the channel. Keep replies short and "
        "plain. Never post to a channel the member is not in; never @-mention everyone."
    ),
)
