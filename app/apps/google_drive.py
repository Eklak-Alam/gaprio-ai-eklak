"""Google Drive: files and comments (document domain). File text comes from the bytes (brain/files)."""

from __future__ import annotations

from app.apps.base import AppPack, Rendered, text
from app.contracts.events import Domain
from app.contracts.records import Pointer
from app.integrations.corsair import NativeRecord


class DrivePack(AppPack):
    def thread_of(self, f: dict[str, str]) -> str:
        return "drive:" + (f.get("where") or f.get("external_id", ""))

    def pointer_from_search(self, record: NativeRecord) -> Pointer | None:
        file_id = text(record.data.get("id"))
        name = text(record.data.get("name")) or None  # Corsair search sends ids only; the index has names
        return Pointer(source=self.id, resource_type="file", external_id=file_id, title=name, method="native") if file_id else None

    def render(self, record: NativeRecord, external_id: str) -> Rendered:
        return Rendered(
            title=text(record.data.get("name")) or "Drive file", url=f"https://drive.google.com/open?id={external_id}", sections=[]
        )


PACK = DrivePack(
    id="google_drive",
    label="Google Drive",
    app="googledrive",
    etl_source="googledrive",
    kinds={"comment": (Domain.DOCUMENT, "comment")},
    index_types={"file": "file"},
    tool_prefixes=("drive_",),
    hints="Share files only with people named by the member; prefer 'reader' access.",
)
