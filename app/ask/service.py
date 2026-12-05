"""Ask: answer a member's question, or draft what they asked for and ask "Should I do this?".

  verify member → understand (intent + path) → fast | lookup | deep | act | chat → cited reply

Ask never raises a notification: drafted changes go to the backend with channel="chat" and come
back in `actions`, so the chat shows Approve / Reject inline. Nothing runs until the member approves
(the backend signs a short-lived grant; Corsair runs the step once).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from app.apps.registry import AppRegistry
from app.ask.answer import compose
from app.ask.deep import research
from app.ask.memory import ConversationMemory
from app.ask.tool_reads import run_read
from app.brain.service import Brain, Retrieved
from app.brain.understanding import Understanding, understand
from app.contracts.actor import Actor
from app.contracts.api import ActionCard, AgentRunRequest, AgentRunResponse, Citation
from app.contracts.proposals import ContextBundle
from app.contracts.records import Evidence
from app.core.budget import Budget
from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import AuthError, BackendError, BudgetError, GaprioError, ModelError
from app.core.logging import get_logger
from app.integrations.backend import BackendClient
from app.integrations.llm import LLM
from app.planning.planner import Planner, safe_plan
from app.planning.submit import submit
from app.tools.catalogue import ToolCatalogue, ToolSpec
from app.tools.search import pick

logger = get_logger("ask")

LOOKUP_SYSTEM = """Choose the read tool calls that answer the question exactly (a count, a full list, a status).
Return JSON {"calls": [{"tool": "<name>", "parameters": {...}}]} with at most 2 calls, or {"calls": []}
if no listed tool can answer. Parameters must match the schema. Today is {today}, zone {timezone}."""

CHAT_SYSTEM = """You are Gaprio, a friendly work assistant connected to the member's apps ({apps}).
Reply to small talk in one or two sentences. If asked what you can do: answer questions from their
apps with sources, and draft changes (tasks, replies, events) that they approve. Return JSON {"answer": "..."}."""

NOTHING_FOUND = "I couldn't find anything about that in your connected apps."


@dataclass
class AskDeps:
    settings: Settings
    backend: BackendClient
    brain: Brain
    llm: LLM
    registry: AppRegistry
    catalogue: ToolCatalogue
    planner: Planner
    memory: ConversationMemory


class AskService:
    def __init__(self, deps: AskDeps) -> None:
        self.d = deps

    # ── Entry ────────────────────────────────────────────────────────────────────────────────
    async def run(self, req: AgentRunRequest, assertion: str | None) -> AgentRunResponse:
        s = self.d.settings
        if not s.ask_enabled or not s.tenant_allowed(s.ask_tenants, req.tenant_id):
            raise AuthError("denied_or_missing", "Ask is not enabled for this workspace")
        budget = Budget(seconds=s.ask_timeout_seconds)
        actor = await self.d.backend.resolve_actor(
            tenant_id=req.tenant_id, user_id=req.user_id, conversation_id=req.conversation_id, assertion=assertion, timezone=req.timezone
        )
        clock = Clock.for_member(req.timezone or actor.timezone, s.default_timezone)
        history = await self.d.memory.history(actor.tenant_id, actor.user_id, req.conversation_id)
        connected = [p for p in self.d.registry.ids() if p in actor.sources]
        u = await understand(
            req.query,
            history=history,
            clock=clock,
            llm=self.d.llm,
            registry=self.d.registry,
            connected=connected,
            timeout=min(6.0, budget.slice(0.15, floor=2.0)),
        )
        try:
            if u.path == "chat":
                res = await self._chat(u, connected, budget)
            elif u.path == "act" and s.ask_actions_enabled:
                res = await self._act(actor, u, clock, history, budget)
            elif u.path == "lookup":
                res = await self._lookup(actor, u, clock, history, budget)
            elif u.path == "deep":
                res = await self._deep(actor, u, clock, history, budget)
            else:
                res = await self._fast(actor, u, clock, history, budget)
            if u.intent == "answer_then_act" and s.ask_actions_enabled and budget.left_or_zero() > 10:
                acted = await self._act(actor, u, clock, history, budget)
                res.actions, res.question = acted.actions, acted.question
                res.needs_confirmation = acted.needs_confirmation
                res.message = f"{res.message}\n\n{acted.message}".strip()
                res.intent = "answer_then_act"
        except BudgetError:
            res = AgentRunResponse(
                message="That took longer than I can wait. Try a narrower question.", coverage="none", warnings=["budget_exceeded"]
            )
        res.execution_time_ms = budget.elapsed_ms()
        await self.d.memory.remember(actor.tenant_id, actor.user_id, req.conversation_id, req.query, res.message[:800])
        return res

    # ── Paths ────────────────────────────────────────────────────────────────────────────────
    async def _chat(self, u: Understanding, connected: list[str], budget: Budget) -> AgentRunResponse:
        labels = ", ".join(p.label for a in connected if (p := self.d.registry.get(a))) or "no apps yet"
        message = "Hi! Ask me anything about your work, or tell me what to do and I'll draft it for your approval."
        if self.d.llm.configured("small"):
            try:
                data = await self.d.llm.json(
                    "small", CHAT_SYSTEM.replace("{apps}", labels), u.query, max_tokens=200, timeout=budget.slice(0.2, floor=2.0)
                )
                message = str(data.get("answer") or message)[:1000]
            except GaprioError:
                pass
        return AgentRunResponse(message=message, coverage="complete", intent="chat", path="chat")

    async def _fast(self, actor: Actor, u: Understanding, clock: Clock, history: list[dict[str, str]], budget: Budget) -> AgentRunResponse:
        got = await self.d.brain.retrieve(actor, u, budget)
        return await self._answer(u, got.evidence, got.coverage, got.warnings, clock, history, budget, path="fast", retrieved=got)

    async def _deep(self, actor: Actor, u: Understanding, clock: Clock, history: list[dict[str, str]], budget: Budget) -> AgentRunResponse:
        reads = await self._tools(actor, u, write=False)
        g = await research(
            actor=actor,
            u=u,
            budget=budget,
            clock=clock,
            brain=self.d.brain,
            llm=self.d.llm,
            backend=self.d.backend,
            registry=self.d.registry,
            read_tools=reads,
            max_steps=self.d.settings.ask_deep_max_steps,
        )
        coverage = "none" if not g.evidence else "partial" if g.partial else "complete"
        return await self._answer(u, g.evidence[:16], coverage, g.warnings, clock, history, budget, path="deep")

    async def _lookup(
        self, actor: Actor, u: Understanding, clock: Clock, history: list[dict[str, str]], budget: Budget
    ) -> AgentRunResponse:
        reads = await self._tools(actor, u, write=False)
        evidence: list[Evidence] = []
        if reads and self.d.llm.configured("small"):
            try:
                data = await self.d.llm.json(
                    "small",
                    LOOKUP_SYSTEM.replace("{today}", clock.describe()["today"]).replace("{timezone}", clock.timezone),
                    {"question": u.query, "tools": [t.for_model() for t in reads]},
                    max_tokens=400,
                    timeout=budget.slice(0.2, floor=2.0),
                )
            except GaprioError:
                data = {}
            by_name = {t.name: t for t in reads}
            for i, call in enumerate((data.get("calls") or [])[:2], start=1):
                if not isinstance(call, dict) or call.get("tool") not in by_name or not isinstance(call.get("parameters"), dict):
                    continue
                result = await run_read(
                    self.d.backend,
                    self.d.registry,
                    tenant_id=actor.tenant_id,
                    user_id=actor.user_id,
                    tool=by_name[call["tool"]],
                    parameters=call["parameters"],
                    run_id=f"ask:{actor.request_id}",
                    step_id=f"lookup{i}",
                )
                if isinstance(result, Evidence):
                    evidence.append(result)
        if not evidence:  # no read tool fits: the index listing is the next best exact source
            return await self._fast(actor, u, clock, history, budget)
        return await self._answer(u, evidence, "complete", [], clock, history, budget, path="lookup")

    async def _act(self, actor: Actor, u: Understanding, clock: Clock, history: list[dict[str, str]], budget: Budget) -> AgentRunResponse:
        s = self.d.settings
        job = u.action or u.query
        # The app named in a request is where the change goes ("a Jira ticket"); what it is about may
        # live anywhere ("the bug Ravi posted in Slack"), so context is searched across every app
        got = await self.d.brain.retrieve(actor, replace(u, apps=[]), budget, read_limit=5)
        tools = await self._tools(actor, u, write=None, job=job)
        if not any(t.is_write for t in tools):
            return AgentRunResponse(
                message="I can't make that change: none of your connected apps has a tool for it.",
                coverage=got.coverage,
                intent="act",
                path="act",
                warnings=got.warnings,
            )
        people = await self._people(actor, u)
        plan = await safe_plan(
            self.d.planner,
            source="ask",
            tenant_id=actor.tenant_id,
            member_id=actor.user_id,
            job=job,
            context=ContextBundle(request=u.query, member={"user_id": actor.user_id, "timezone": clock.timezone}, people=people),
            evidence=got.evidence,
            tools=tools,
            clock=clock,
            max_steps=4,
            bulk_threshold=s.ask_bulk_threshold,
            allow_question=True,
            timeout=budget.slice(0.5, floor=5.0),
        )
        if plan.proposal is None:
            if plan.question:
                return AgentRunResponse(message=plan.question, question=plan.question, intent="act", path="act", coverage=got.coverage)
            why = "; ".join(r for _, r in plan.dropped[:2])
            msg = "I couldn't draft that safely" + (f" ({why})." if why else ".") + " Can you tell me a bit more?"
            return AgentRunResponse(message=msg, intent="act", path="act", coverage=got.coverage, warnings=got.warnings)

        proposal = plan.proposal
        submitted = await submit(self.d.backend, proposal, run_id=f"ask:{actor.request_id}", channel=s.ask_actions_channel)
        steps = {st.step_id: st for st in proposal.steps}
        cards: list[ActionCard] = []
        for sub in submitted.steps:
            step = steps[sub.step_id]
            pack = self.d.registry.for_tool(step.tool)
            cards.append(
                ActionCard(
                    action_id=sub.action_id,
                    step_id=sub.step_id,
                    tool=step.tool,
                    app=pack.app if pack else "",
                    summary=sub.summary or step.reason,
                    reason=step.reason,
                    parameters=step.parameters,
                    targets=sub.targets,
                    risk=step.risk,
                    reversible=step.reversible,
                    status=sub.status,
                    channel=s.ask_actions_channel,
                    error={"code": sub.error_code, "message": sub.error_message or ""} if sub.error_code else None,
                )
            )
        ready = [c for c in cards if c.action_id and not c.error]
        lines = [f"{i}. {c.summary}" for i, c in enumerate(ready, start=1)]
        if ready:
            head = proposal.summary or "Here's what I'll do:"
            confirm = "\n\nPlease double-check: " + "; ".join(proposal.needs_confirmation) + "." if proposal.needs_confirmation else ""
            message = f"{head}\n\n" + "\n".join(lines) + confirm + "\n\n**Should I do this?**"
        else:
            reasons = "; ".join(f"{c.tool}: {c.error['message'] or c.error['code']}" for c in cards if c.error)
            message = f"I drafted it, but your apps refused the preview ({reasons}). Nothing was changed."
        return AgentRunResponse(
            message=message,
            intent="act",
            path="act",
            actions=cards,
            needs_confirmation=proposal.needs_confirmation,
            coverage=got.coverage,
            warnings=got.warnings,
        )

    # ── Helpers ──────────────────────────────────────────────────────────────────────────────
    async def _answer(
        self,
        u: Understanding,
        evidence: list[Evidence],
        coverage: str,
        warnings: list[str],
        clock: Clock,
        history: list[dict[str, str]],
        budget: Budget,
        *,
        path: str,
        retrieved: Retrieved | None = None,
    ) -> AgentRunResponse:
        if not evidence:
            return AgentRunResponse(message=NOTHING_FOUND, coverage="none", warnings=warnings, path=path)  # type: ignore[arg-type]
        try:
            answer, cites, cov, ui = await compose(
                self.d.llm,
                question=u.query,
                evidence=evidence,
                clock=clock,
                history=history,
                timeout=max(5.0, budget.slice(0.85, floor=5.0)),
            )
        except ModelError as exc:
            if exc.code == "invalid_citation":
                raise
            return self._extractive(evidence, [*warnings, "model_unavailable"], path)
        final = "partial" if coverage == "partial" and cov == "complete" else cov
        return AgentRunResponse(message=answer, citations=cites, coverage=final, warnings=warnings, ui=ui, path=path)  # type: ignore[arg-type]

    @staticmethod
    def _extractive(evidence: list[Evidence], warnings: list[str], path: str) -> AgentRunResponse:
        """No model: still useful — list what was found, each with its source."""
        lines, cites = [], []
        for i, e in enumerate(evidence[:5], start=1):
            lines.append(f"- {e.title or e.source}: {e.text.strip().splitlines()[0][:200]} [{i}]")
            cites.append(
                Citation(
                    evidence_id=e.evidence_id,
                    resource_id=f"{e.source}:{e.resource_type}:{e.external_id}",
                    source_system=e.source,
                    source_url=e.url or None,
                    anchor=e.anchor,
                    content_snippet=e.text[:500],
                    title=e.title or None,
                    fetched_at=e.fetched_at.isoformat() if e.fetched_at else None,
                )
            )
        msg = "I couldn't write a full answer right now, but here is what I found:\n\n" + "\n".join(lines)
        return AgentRunResponse(message=msg, citations=cites, coverage="partial", warnings=warnings, path=path)  # type: ignore[arg-type]

    async def _tools(self, actor: Actor, u: Understanding, *, write: bool | None, job: str | None = None) -> list[ToolSpec]:
        try:
            all_tools = await self.d.catalogue.for_member(actor.tenant_id, actor.user_id)
        except BackendError:
            return []
        if write is False:
            all_tools = [t for t in all_tools if not t.is_write]
        apps = {p.app for a in u.apps if (p := self.d.registry.get(a))}
        return await pick(
            self.d.llm,
            all_tools,
            job=job or u.query,
            apps=apps,
            limit=self.d.settings.tools_max_loaded,
            timeout=6.0,
        )

    async def _people(self, actor: Actor, u: Understanding) -> list[dict[str, Any]]:
        graph = self.d.brain.finder.graph
        if not u.people or graph is None or not graph.enabled:
            return []
        try:
            return await graph.people(u.people, tenant_id=actor.tenant_id)
        except Exception:
            return []
