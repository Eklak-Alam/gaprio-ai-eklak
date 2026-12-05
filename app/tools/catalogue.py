"""The member's Corsair tools, as the backend lists them (only apps they connected).

gaprio-ai never defines its own tools: every read and every change is a Corsair tool, listed by
`GET /api/v1/internal/actions/tools`, run by Corsair as the member. A ToolSpec is our read-only view
of Corsair's ToolDescriptor (gaprio-corsair/src/tools/base.tool.ts).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.apps.registry import AppRegistry
from app.core.coerce import one_of
from app.integrations.backend import BackendClient


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    app: str  # Corsair app id (slack, googlecalendar …)
    kind: str  # read | write
    risk: str  # read | write | sensitive
    undo: str = ""
    curated: bool = True
    schema: dict[str, Any] = field(default_factory=dict)

    @property
    def is_write(self) -> bool:
        return self.kind == "write"

    @property
    def reversible(self) -> bool:
        """Corsair names an undo for reversible writes; sensitive tools without one are not."""
        return bool(self.undo) or self.risk != "sensitive"

    @property
    def required(self) -> list[str]:
        req = self.schema.get("required")
        return [r for r in req if isinstance(r, str)] if isinstance(req, list) else []

    @property
    def properties(self) -> dict[str, Any]:
        props = self.schema.get("properties")
        return props if isinstance(props, dict) else {}

    def for_model(self) -> dict[str, Any]:
        """What a prompt sees: name, purpose, parameters (schema trimmed of noise)."""
        return {
            "name": self.name,
            "does": (self.title + ": " if self.title else "") + self.description[:400],
            "changes_something": self.is_write,
            "parameters": _trim(self.schema),
        }


def _trim(schema: Any, depth: int = 0) -> Any:
    if not isinstance(schema, dict) or depth > 4:
        return schema
    keep = {"type", "properties", "required", "items", "enum", "description", "format", "anyOf", "default", "minimum", "maximum"}
    out = {k: v for k, v in schema.items() if k in keep}
    if isinstance(out.get("description"), str):
        out["description"] = out["description"][:200]
    if isinstance(out.get("properties"), dict):
        out["properties"] = {k: _trim(v, depth + 1) for k, v in list(out["properties"].items())[:30]}
    if "items" in out:
        out["items"] = _trim(out["items"], depth + 1)
    if isinstance(out.get("anyOf"), list):
        out["anyOf"] = [_trim(v, depth + 1) for v in out["anyOf"][:4]]
    return out


def to_spec(raw: dict[str, Any]) -> ToolSpec | None:
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        return None
    kind = one_of(raw.get("kind"), ("read", "write"), "write")  # unknown → treat as a change
    return ToolSpec(
        name=name,
        title=str(raw.get("title") or ""),
        description=str(raw.get("description") or ""),
        app=str(raw.get("app") or "").lower(),
        kind=kind,
        risk=str(raw.get("risk") or ("read" if kind == "read" else "write")),
        undo=str(raw.get("undo") or ""),
        curated=raw.get("source") != "generated",
        schema=schema if isinstance(schema := raw.get("parametersSchema"), dict) else {},
    )


class ToolCatalogue:
    def __init__(self, backend: BackendClient, registry: AppRegistry) -> None:
        self.backend = backend
        self.registry = registry

    async def for_member(self, tenant_id: str, user_id: str) -> list[ToolSpec]:
        raw = await self.backend.tools(tenant_id, user_id)
        specs = [s for r in raw if (s := to_spec(r))]
        # Only apps we have a pack for (we know how to cite and guard them); curated tools first
        known = [s for s in specs if self.registry.get(s.app) or self.registry.for_tool(s.name)]
        return sorted(known, key=lambda s: (not s.curated, s.name))
