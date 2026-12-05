"""Gmail: email threads (email domain). Sending always goes draft → member approves → send."""

from __future__ import annotations

import base64
import binascii
import html
import re

from app.apps.base import AppPack, Rendered, mapping, objects, sections, text
from app.contracts.events import Domain
from app.contracts.records import Pointer
from app.integrations.corsair import NativeRecord

_TAGS = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)
_QUOTE = re.compile(r"\n(On .{5,200} wrote:|-{2,} ?Original Message ?-{2,}|From: .+\nSent: ).*", re.DOTALL)


def _decode(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except (binascii.Error, ValueError):
        return ""


def body_of(payload: dict) -> str:
    """Plain text of a message: text/plain first, else HTML with tags removed; quoted history cut."""
    plain, rich = [], []

    def walk(part: dict) -> None:
        mime = text(part.get("mimeType"))
        data = text(mapping(part.get("body")).get("data"))
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            rich.append(html.unescape(_TAGS.sub(" ", _decode(data))))
        for child in objects(part.get("parts")):
            walk(child)

    walk(payload)
    body = "\n".join(plain) or "\n".join(rich)
    body = re.sub(r"[ \t]+", " ", body)
    body = re.sub(r"\n\s*\n+", "\n\n", body)
    return _QUOTE.sub("", body).strip()


def header(payload: dict, name: str) -> str:
    for h in objects(payload.get("headers")):
        if text(h.get("name")).lower() == name.lower():
            return text(h.get("value"))
    return ""


class GmailPack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        return "gmail:" + f.get("external_id", "")

    def is_direct(self, f: dict[str, str]) -> bool:
        return True  # it reached the member's own inbox

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        messages = objects(record.data.get("messages"))
        pairs, subject = [], ""
        for message in messages[-12:]:
            payload = mapping(message.get("payload"))
            subject = subject or header(payload, "Subject")
            meta = "\n".join(f"{k}: {v}" for k in ("From", "To", "Date", "Subject") if (v := header(payload, k)))
            body = body_of(payload) or text(message.get("snippet"))
            pairs.append(("message:" + text(message.get("id")), f"{meta}\n\n{body}"))
        return Rendered(
            title=subject or "Email thread",
            url=f"https://mail.google.com/mail/u/0/#all/{external_id}",
            sections=sections(pairs),
        )

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        data = record.data
        thread = text(data.get("threadId") or data.get("id"))
        if not thread:
            return None
        return Pointer(source=self.id, resource_type="email_thread", external_id=thread, method="native")


PACK = GmailPack(
    id="gmail",
    label="Gmail",
    app="gmail",
    etl_source="gmail",
    kinds={"thread": (Domain.EMAIL, "email")},
    index_types={"email_thread": "email_thread"},
    tool_prefixes=("gmail_",),
    hints=(
        "Draft replies with gmail_create_draft in the same thread; sending is a separate step the "
        "member approves. Never add recipients who were not on the thread unless asked."
    ),
)
