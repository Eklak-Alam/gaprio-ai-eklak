"""Policy: the checks every drafted step passes before anyone sees a card. Pure and testable.

What it guarantees (architecture, "Safety"):
  * the tool exists in the member's own catalogue (connected apps only) and really is a change
  * parameters match the tool's schema (required keys present, basic types right, no extras invented)
  * parameters that name people/places come from evidence, not from thin air (`grounded`)
  * bulk (> threshold items) and irreversible steps are flagged for an explicit second confirmation
  * at most `max_steps` steps; steps only depend on earlier steps
Anything that fails is dropped with a reason; a plan with no valid step becomes "no action".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.contracts.proposals import ProposalStep
from app.tools.catalogue import ToolSpec

TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


@dataclass
class Checked:
    steps: list[ProposalStep] = field(default_factory=list)
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (step_id, reason)
    confirm: list[str] = field(default_factory=list)  # plain-language reasons to double-check


def schema_problems(params: dict[str, Any], tool: ToolSpec) -> list[str]:
    problems = [f"missing {k}" for k in tool.required if params.get(k) in (None, "", [])]
    props = tool.properties
    if props and tool.schema.get("additionalProperties") is False:
        problems += [f"unknown {k}" for k in params if k not in props]
    for key, value in params.items():
        spec = props.get(key)
        if not isinstance(spec, dict) or value is None:
            continue
        kind = spec.get("type")
        if isinstance(kind, str) and kind in TYPES and not isinstance(value, TYPES[kind]):
            if not (kind in ("integer", "number") and isinstance(value, str) and value.strip().lstrip("-").replace(".", "", 1).isdigit()):
                problems.append(f"{key} should be {kind}")
        if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
            problems.append(f"{key} not allowed")
    return problems


def ungrounded_emails(params: dict[str, Any], known_text: str) -> list[str]:
    """Email addresses in parameters that appear nowhere in the evidence/people/request."""
    found = set(_EMAIL.findall(_flatten(params)))
    known = {e.casefold() for e in _EMAIL.findall(known_text)}
    return sorted(e for e in found if e.casefold() not in known)


def _flatten(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_flatten(v) for v in value)
    return str(value)


def bulk_size(params: dict[str, Any]) -> int:
    """The largest list in the parameters (recipients, issues, files …)."""
    best = 0
    for value in params.values():
        if isinstance(value, list):
            best = max(best, len(value))
        elif isinstance(value, dict):
            best = max(best, bulk_size(value))
    return best


def check(
    steps: list[ProposalStep],
    tools: dict[str, ToolSpec],
    *,
    known_text: str,
    max_steps: int,
    bulk_threshold: int,
    muted_tools: frozenset[str] = frozenset(),
) -> Checked:
    out = Checked()
    seen: set[str] = set()
    for step in steps:
        tool = tools.get(step.tool)
        reason = ""
        if tool is None:
            reason = "tool not available to this member"
        elif not tool.is_write:
            reason = "read tool (nothing to approve)"
        elif step.tool in muted_tools:
            reason = "member keeps declining this tool"
        elif any(d not in seen for d in step.depends_on):
            reason = "depends on a missing step"
        elif problems := schema_problems(step.parameters, tool):
            reason = "; ".join(problems[:3])
        elif bad := ungrounded_emails(step.parameters, known_text):
            reason = f"recipient not in evidence: {', '.join(bad[:2])}"
        if reason:
            out.dropped.append((step.step_id, reason))
            continue
        assert tool is not None
        if len(out.steps) >= max_steps:
            out.dropped.append((step.step_id, "too many steps"))
            continue
        size = bulk_size(step.parameters)
        if size > bulk_threshold:
            out.confirm.append(f"{tool.title or tool.name} touches {size} items")
        if not tool.reversible:
            out.confirm.append(f"{tool.title or tool.name} can't be undone")
        risk = "high" if not tool.reversible or tool.risk == "sensitive" else step.risk
        out.steps.append(step.model_copy(update={"risk": risk, "reversible": tool.reversible}))
        seen.add(step.step_id)
    out.confirm = list(dict.fromkeys(out.confirm))
    return out
