"""Run Corsair READ tools as the member (through the backend) and turn results into evidence.

Used by the lookup path ("how many open Jira issues do I have?") and by the deep loop. Reads never
change anything; the backend refuses a write tool here (USE_PROPOSE).
"""

from __future__ import annotations

import json
from typing import Any

from app.apps.registry import AppRegistry
from app.contracts.records import Evidence
from app.core.clock import utcnow
from app.core.errors import BackendError
from app.integrations.backend import BackendClient
from app.tools.catalogue import ToolSpec
from app.tools.policy import schema_problems

MAX_RESULT_CHARS = 8000


def _shrink(value: Any, depth: int = 0) -> Any:
    """Keep results readable: drop empty/noisy fields, cap list lengths and long strings."""
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        return {k: _shrink(v, depth + 1) for k, v in value.items() if v not in (None, "", [], {}) and not str(k).startswith("_")}
    if isinstance(value, list):
        return [_shrink(v, depth + 1) for v in value[:50]] + ([f"… {len(value) - 50} more"] if len(value) > 50 else [])
    if isinstance(value, str) and len(value) > 600:
        return value[:600] + "…"
    return value


async def run_read(
    backend: BackendClient,
    registry: AppRegistry,
    *,
    tenant_id: str,
    user_id: str,
    tool: ToolSpec,
    parameters: dict[str, Any],
    run_id: str,
    step_id: str,
) -> Evidence | str:
    """→ Evidence, or a short error string the caller can show to the model."""
    if tool.is_write:
        return "that tool changes things; it can't be used to look something up"
    if problems := schema_problems(parameters, tool):
        return "bad parameters: " + "; ".join(problems[:3])
    try:
        data = await backend.read(tenant_id, user_id, tool.name, parameters, run_id=run_id, step_id=step_id)
    except BackendError as exc:
        return f"{tool.name} failed ({exc.code})"
    body = json.dumps(_shrink(data), ensure_ascii=False, default=str)
    if len(body) > MAX_RESULT_CHARS:
        body = body[:MAX_RESULT_CHARS] + "… (truncated)"
    pack = registry.get(tool.app) or registry.for_tool(tool.name)
    source = pack.id if pack else tool.app
    return Evidence.make(
        source=source,
        resource_type="tool_result",
        external_id=f"{tool.name}:{step_id}",
        anchor=f"tool:{tool.name}",
        text=f"Result of {tool.title or tool.name} with {json.dumps(parameters, ensure_ascii=False)[:300]}:\n{body}",
        title=f"{pack.label if pack else tool.app}: {tool.title or tool.name}",
        fetched_at=utcnow(),
        kind="tool",
    )
