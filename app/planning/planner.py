"""The planner: turn a job (a member's request, or an event that needs action) into 1–4 tool steps.

Shared by Ask ("create a Jira ticket for this") and proactive ("Ravi asked you for the deck").
It only drafts: every step is checked by policy, previewed by Corsair through the backend, and runs
only after the member approves. Parameters must come from the context (evidence ids are required),
and when one needed detail is missing the planner asks one question instead of guessing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.apps.registry import AppRegistry
from app.contracts.proposals import ContextBundle, Proposal, ProposalStep
from app.contracts.records import Evidence
from app.core.clock import Clock
from app.core.coerce import one_of
from app.core.errors import GaprioError
from app.core.hashing import short_id
from app.core.untrusted import RULE, wrap
from app.integrations.llm import LLM
from app.tools.catalogue import ToolSpec
from app.tools.policy import check

SYSTEM = """You plan changes in a member's work apps. You draft; the member approves every step.

{rule}

Return JSON only:
{{"act": true|false,
  "question": "",            // ONE short question when a needed detail is missing (only if questions are allowed)
  "summary": "",             // one line the member reads: what will happen
  "steps": [{{"step_id": "s1", "tool": "<name from tools>", "parameters": {{...}},
             "reason": "<one sentence>", "evidence_ids": ["ev:..."], "risk": "low|medium|high",
             "depends_on": []}}]}}

Rules:
- Use only tools from the list, with parameters that match their schema exactly.
- Take every id, name, email, channel, date and text from the context or the member's words. Never invent
  ids or recipients. Cite the evidence ids you used for each step.
- At most {max_steps} steps. Prefer one step. Prefer replying/commenting over creating new items,
  and never create something that the context shows already exists.
- Writing for the member: short, plain, in their voice, no greetings to bots, no promises they didn't make.
- Times are the member's local time ({timezone}); today is {today} ({weekday}), now {local_time}.
- If nothing is worth doing, return {{"act": false, "steps": []}}.
{questions}

App notes:
{hints}

What usually helps here: {plays}"""


@dataclass
class Plan:
    proposal: Proposal | None
    question: str | None = None
    dropped: list[tuple[str, str]] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)


def _evidence_for_model(items: list[Evidence]) -> list[dict[str, Any]]:
    return [{"id": e.evidence_id, "app": e.source, "title": e.title, "where": e.anchor, "text": wrap(e.text, 1800)} for e in items]


def card_links(items: list[Evidence], registry: AppRegistry) -> list[dict[str, str]]:
    """Evidence → backend card links {title,url,app,quote} (≤10)."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for e in items:
        key = f"{e.source}:{e.external_id}"
        if key in seen:
            continue
        seen.add(key)
        pack = registry.get(e.source)
        item = {"title": (e.title or (pack.label if pack else e.source))[:300], "app": pack.app if pack else e.source}
        if e.url.startswith(("http://", "https://")):
            item["url"] = e.url[:2000]
        item["quote"] = e.text.strip()[:400]
        out.append(item)
    return out[:10]


class Planner:
    def __init__(self, *, llm: LLM, registry: AppRegistry) -> None:
        self.llm = llm
        self.registry = registry

    async def plan(
        self,
        *,
        source: str,
        tenant_id: str,
        member_id: str,
        job: str,
        context: ContextBundle,
        evidence: list[Evidence],
        tools: list[ToolSpec],
        clock: Clock,
        plays: str = "",
        max_steps: int = 2,
        bulk_threshold: int = 10,
        allow_question: bool = True,
        muted_tools: frozenset[str] = frozenset(),
        timeout: float = 20.0,
        source_event_id: str | None = None,
    ) -> Plan:
        writes = [t for t in tools if t.is_write]
        if not writes:
            return Plan(proposal=None, evidence=evidence)
        apps = {self.registry.get(t.app) or self.registry.for_tool(t.name) for t in tools}
        hints = "\n".join(f"- {p.label}: {p.hints}" for p in apps if p and p.hints) or "- none"
        system = SYSTEM.format(
            rule=RULE,
            max_steps=max_steps,
            hints=hints,
            plays=plays or "do exactly what the member asked",
            questions=(
                "- If a required detail is missing and can't be found in the context, set act=false and ask in `question`."
                if allow_question
                else "- Never ask questions: if a required detail is missing, return act=false."
            ),
            **clock.describe(),
        )
        user = {
            "job": wrap(job, 3000),
            "member": context.member,
            "event": context.event.for_model() if context.event else None,
            "evidence": _evidence_for_model(evidence),
            "people": context.people[:10],
            "recent_gaprio_actions": context.recent_gaprio_actions[:5],
            "recently_declined": context.recent_declines[:5],
            "tools": [t.for_model() for t in tools],
        }
        data = await self.llm.json("large", system, user, max_tokens=1500, timeout=timeout)
        question = str(data.get("question") or "").strip()[:300] or None
        raw_steps = data.get("steps") if isinstance(data.get("steps"), list) else []
        if not data.get("act") or not raw_steps:
            return Plan(proposal=None, question=question if allow_question else None, evidence=evidence)

        ids = {e.evidence_id for e in evidence}
        steps: list[ProposalStep] = []
        for i, s in enumerate(raw_steps[: max_steps + 2], start=1):
            if not isinstance(s, dict) or not isinstance(s.get("parameters"), dict):
                continue
            steps.append(
                ProposalStep(
                    step_id=str(s.get("step_id") or f"s{i}")[:32],
                    tool=str(s.get("tool") or ""),
                    parameters=s["parameters"],
                    reason=str(s.get("reason") or "")[:500] or "Drafted from your request",
                    evidence_ids=tuple(e for e in s.get("evidence_ids") or [] if isinstance(e, str) and e in ids),
                    risk=one_of(s.get("risk"), ("low", "medium", "high"), "medium"),
                    depends_on=tuple(d for d in s.get("depends_on") or [] if isinstance(d, str)),
                )
            )
        known_text = "\n".join([job, *(e.text for e in evidence), *(str(p) for p in context.people), str(context.member)])
        checked = check(
            steps,
            {t.name: t for t in tools},
            known_text=known_text,
            max_steps=max_steps,
            bulk_threshold=bulk_threshold,
            muted_tools=muted_tools,
        )
        if not checked.steps:
            return Plan(proposal=None, dropped=checked.dropped, evidence=evidence)
        used = {eid for st in checked.steps for eid in st.evidence_ids}
        cited = [e for e in evidence if e.evidence_id in used] or evidence[:3]
        proposal = Proposal(
            proposal_id=short_id("prop", tenant_id, member_id, source_event_id or job, [s.model_dump() for s in checked.steps]),
            source="ask" if source == "ask" else "proactive",
            tenant_id=tenant_id,
            member_id=member_id,
            summary=str(data.get("summary") or "")[:300],
            steps=checked.steps,
            evidence=card_links(cited, self.registry),
            source_event_id=source_event_id,
            needs_confirmation=checked.confirm,
        )
        return Plan(proposal=proposal, dropped=checked.dropped, evidence=evidence)


async def safe_plan(planner: Planner, **kwargs: Any) -> Plan:
    """plan() that turns model failures into 'no plan' (callers report it, never crash)."""
    try:
        return await planner.plan(**kwargs)
    except GaprioError:
        return Plan(proposal=None, dropped=[("*", "planner_unavailable")])
