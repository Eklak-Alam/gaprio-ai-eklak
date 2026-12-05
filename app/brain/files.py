"""Text out of file bytes (Drive, attachments): PDF, Word, plain text, HTML. Bounded and defensive."""

from __future__ import annotations

import html
import io
import re

MAX_PAGES = 40
MAX_CHARS = 60_000
CHUNK = 1500
_TAGS = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)


def extract(data: bytes, mime_type: str) -> list[tuple[str, str]]:
    """→ [(anchor, text)], anchors like "page:3" or "part:2". Unknown/binary types give []."""
    mime = (mime_type or "").lower()
    try:
        if mime == "application/pdf" or data[:5] == b"%PDF-":
            return _pdf(data)
        if "wordprocessingml" in mime or mime == "application/msword":
            return _chunks(_docx(data))
        if mime.startswith("text/html"):
            return _chunks(html.unescape(_TAGS.sub(" ", data.decode("utf-8", "replace"))))
        if mime.startswith("text/") or mime in ("application/json", "application/csv", "application/xml", ""):
            text = data.decode("utf-8", "replace")
            if mime == "" and "\x00" in text[:1000]:
                return []
            return _chunks(text)
    except Exception:  # a broken file must never break the answer
        return []
    return []


def _pdf(data: bytes) -> list[tuple[str, str]]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    out, total = [], 0
    for i, page in enumerate(reader.pages[:MAX_PAGES], start=1):
        text = _tidy(page.extract_text() or "")
        if text:
            out.append((f"page:{i}", text[: CHUNK * 2]))
            total += len(text)
        if total > MAX_CHARS:
            break
    return out


def _docx(data: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _chunks(text: str) -> list[tuple[str, str]]:
    """Split on paragraph boundaries into ~CHUNK-sized parts."""
    text = _tidy(text)[:MAX_CHARS]
    out, buf = [], ""
    for para in text.split("\n\n"):
        if buf and len(buf) + len(para) > CHUNK:
            out.append(buf)
            buf = ""
        buf = f"{buf}\n\n{para}" if buf else para
        while len(buf) > CHUNK * 2:
            out.append(buf[:CHUNK])
            buf = buf[CHUNK:]
    if buf.strip():
        out.append(buf)
    return [(f"part:{i}", part) for i, part in enumerate(out, start=1)]
