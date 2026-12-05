"""The deep path: a short, bounded agent loop for questions one search can't answer.

Each step the model sees what has been gathered so far (titles and short snippets, not everything)
and picks ONE next move: `search` the index + apps with a new query, `read_tool` (a Corsair read
tool), or `answer`. The loop stops at `ask_deep_max_steps`, when time is short, or when a step
finds nothing new. Then the normal cited answer is written from everything gathered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.apps.registry import AppRegistry
from app.ask.tool_reads import run_read
from app.brain.service import Brain
from app.brain.understanding import Understanding, keywords
from app.contracts.actor import Actor
from app.contracts.records import Evidence
from app.core.budget import Budget
from app.core.clock import Clock
from app.core.errors import GaprioError
from app.core.untrusted import RULE
from app.integrations.backend import BackendClient
from app.integrations.llm import LLM
from app.tools.catalogue import ToolSpec

SYSTEM = """You research a question in a member's work apps, one step at a time.

{rule}

Return JSON with ONE next move:
{{"move": "search", "query": "<new search words>", "apps": ["<app id>"]}}
{{"move": "read_tool", "tool": "<read tool name>", "parameters": {{...}}}}
{{"move": "answer"}}

Search for what is still missing (other people, other apps, the linked item, an earlier date).
Use read tools for exact lists, counts, statuses and filters. Answer as soon as the gathered notes
are enough. Never repeat a search or a tool call. Today is {today} ({weekday}), zone {timezone}.
Connected apps: {apps}."""


@dataclass
class Gathered:
    evidence: list[Evidence] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    partial: bool = False

    def add(self, items: list[Evidence]) -> int:
        have = {e.evidence_id for e in self.evidence}
        new = [e for e in items if e.evidence_id not in have]
        self.evidence += new
        return len(new)

    def notes(self) -> list[dict[str, str]]:
        return [{"app": e.source, "title": e.title, "snippet": e.text[:240]} for e in self.evidence[-24:]]


async def research(
    *,
    actor: Actor,
    u: Understanding,
    budget: Budget,
    clock: Clock,
    brain: Brain,
    llm: LLM,
    backend: BackendClient,
    registry: AppRegistry,
    read_tools: list[ToolSpec],
    max_steps: int,
    max_evidence: int = 16,
) -> Gathered:
    out = Gathered()
    first = await brain.retrieve(actor, u, budget)
    out.add(first.evidence)
    out.warnings += first.warnings
    seen_keys = {p.key for p in first.pointers[:6]}
    tools = {t.name: t for t in read_tools}
    done: set[str] = set()
    system = SYSTEM.format(rule=RULE, apps=", ".join(sorted(actor.sources)) or "none", **clock.describe())

    for step in range(1, max_steps):
        if budget.left_or_zero() < 12 or len(out.evidence) >= max_evidence:
            out.partial = out.partial or budget.left_or_zero() < 12
            break
        try:
            move = await llm.json(
                "small",
                system,
                {
                    "question": u.query,
                    "gathered": out.notes(),
                    "steps_so_far": out.steps,
                    "read_tools": [t.for_model() for t in read_tools],
                },
                max_tokens=400,
                timeout=budget.slice(0.25, floor=2.0),
            )
        except GaprioError:
            break
        kind = move.get("move")
        signature = f"{kind}:{move.get('query') or move.get('tool')}:{move.get('parameters')}"
        if kind == "answer" or signature in done:
            break
        done.add(signature)
        if kind == "search" and isinstance(move.get("query"), str) and move["query"].strip():
            q = move["query"].strip()[:300]
            sub = Understanding(
                query=q, intent="answer", path="fast", apps=[a for a in move.get("apps") or [] if isinstance(a, str)], keywords=keywords(q)
            )
            got = await brain.retrieve(actor, sub, budget, exclude=seen_keys, read_limit=4)
            seen_keys |= {p.key for p in got.pointers[:4]}
            added = out.add(got.evidence)
            out.steps.append({"search": q, "found": added})
        elif kind == "read_tool" and move.get("tool") in tools and isinstance(move.get("parameters"), dict):
            result = await run_read(
                backend,
                registry,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                tool=tools[move["tool"]],
                parameters=move["parameters"],
                run_id=f"ask:{actor.request_id}",
                step_id=f"deep{step}",
            )
            if isinstance(result, Evidence):
                out.add([result])
                out.steps.append({"read_tool": move["tool"], "ok": True})
            else:
                out.steps.append({"read_tool": move["tool"], "error": result})
        else:
            break
    out.warnings = list(dict.fromkeys(out.warnings))
    return out
