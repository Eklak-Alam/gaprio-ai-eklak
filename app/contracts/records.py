"""Pointers (where to look), live records (what was read) and evidence (what the model may cite).

The index (Neo4j, Weaviate) and app searches only produce pointers. Text reaches the model only after
Corsair has read the record live as the member; each piece of that text becomes one Evidence item.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.hashing import sha256_hex

FindMethod = Literal["graph", "vector", "listing", "native", "tool"]


class Pointer(BaseModel):
    """One record somewhere, in gaprio-ai source names (the app pack knows the native shape)."""

    model_config = ConfigDict(frozen=True)
    source: str  # slack, gmail, google_drive …
    resource_type: str  # message, email_thread, task, file, meeting, event …
    external_id: str
    title: str | None = None
    method: FindMethod = "native"
    score: float = 0.0

    @property
    def key(self) -> str:
        return f"{self.source}:{self.resource_type}:{self.external_id}"


class Section(BaseModel):
    """One readable piece of a live record: an anchor ("message:C1:17.2", "turn:abc:12") and its text."""

    anchor: str
    text: str


class LiveRecord(BaseModel):
    """A record Corsair just read as the member, already rendered into sections by its app pack."""

    pointer: Pointer
    title: str = ""
    url: str = ""
    version: str | None = None
    sections: list[Section] = Field(default_factory=list)
    fetched_at: datetime
    partial: bool = False


class Evidence(BaseModel):
    """A citable piece of text. `evidence_id` is stable for the same text of the same record."""

    evidence_id: str
    source: str
    resource_type: str
    external_id: str
    anchor: str
    title: str = ""
    text: str
    url: str = ""
    fetched_at: datetime | None = None
    kind: Literal["passage", "fact", "tool"] = "passage"

    @classmethod
    def make(
        cls,
        *,
        source: str,
        resource_type: str,
        external_id: str,
        anchor: str,
        text: str,
        title: str = "",
        url: str = "",
        fetched_at: datetime | None = None,
        kind: Literal["passage", "fact", "tool"] = "passage",
    ) -> Evidence:
        eid = "ev:" + sha256_hex(source, resource_type, external_id, anchor, text)
        return cls(
            evidence_id=eid,
            source=source,
            resource_type=resource_type,
            external_id=external_id,
            anchor=anchor,
            title=title,
            text=text,
            url=url,
            fetched_at=fetched_at,
            kind=kind,
        )
