"""The proactive pipeline: one event in, one outcome out. The same ten stages for every app.

  1 gate (rules)  2 ingest (stream)  3 debounce/group  4 classify  5 route (domain)
  6 context       7 tools + plan     8 policy         9 approval card (inbox)  10 learn (worker)

Stages 2, 3 and 10 live in the worker; this class runs the rest for one (possibly grouped) event.
Every early exit says why (`Result.reason`), and is counted in stats.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.apps.registry import AppRegistry
from app.contracts.events import AppEvent
from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import BackendError, GaprioError, ModelBudgetError
from app.core.logging import get_logger
from app.domains.handlers import handler_for
from app.integrations.backend import BackendClient
from app.integrations.llm import LLM
from app.planning.planner import Planner, safe_plan
from app.planning.submit import submit
from app.proactive.classifier import classify
from app.proactive.context import ContextBuilder
from app.proactive.digest import Digest
from app.proactive.gate import gate
from app.proactive.learning import Learning
from app.proactive.limits import Limits
from app.proactive.stats import Stats
from app.tools.catalogue import ToolCatalogue
from app.tools.search import pick

logger = get_logger("pipeline")


@dataclass(frozen=True)
class Result:
    outcome: str  # ignored | notified | proposed | skipped | failed
    reason: str
    action_ids: tuple[str, ...] = ()


class Pipeline:
    def __init__(
        self,
        *,
        settings: Settings,
        registry: AppRegistry,
        llm: LLM,
        backend: BackendClient,
        catalogue: ToolCatalogue,
        planner: Planner,
        context: ContextBuilder,
        limits: Limits,
        learning: Learning,
        digest: Digest,
        stats: Stats,
    ) -> None:
        self.s = settings
        self.registry = registry
        self.llm = llm
        self.backend = backend
        self.catalogue = catalogue
        self.planner = planner
        self.context = context
        self.limits = limits
        self.learning = learning
        self.digest = digest
        self.stats = stats

    async def handle(self, event: AppEvent, earlier: list[AppEvent] | None = None) -> Result:
        result = await self._handle(event, earlier or [])
        await self.stats.count(event.tenant_id, f"{result.outcome}:{result.reason}")
        logger.info("event %s %s/%s → %s (%s)", event.event_id, event.app, event.kind, result.outcome, result.reason)
        return result

    async def _handle(self, event: AppEvent, earlier: list[AppEvent]) -> Result:
        s = self.s
        # 1 — rules
        verdict = gate(event, max_age_minutes=s.proactive_max_age_minutes)
        if verdict and verdict.outcome == "ignore":
            return Result("ignored", verdict.reason)
        if verdict and verdict.outcome == "notify":
            await self.digest.add(event, why=verdict.reason, category=verdict.category, urgency=verdict.urgency)
            return Result("notified", verdict.reason)
        if await self.limits.cooling(event.tenant_id, event.member_id, event.thread_id):
            return Result("skipped", "thread_cooldown")
        if await self.limits.cards_left(event.tenant_id, event.member_id) <= 0:
            return Result("skipped", "daily_card_limit")

        clock = Clock.for_member(None, s.default_timezone)
        # 4 — AI filter (charged to the tenant's daily budget)
        try:
            await self.llm.charge(event.tenant_id, s.proactive_daily_ai_calls)
            v = await classify(self.llm, event, earlier, clock, min_confidence=s.proactive_min_confidence)
        except ModelBudgetError:
            return Result("skipped", "ai_budget_spent")
        except GaprioError as exc:
            return Result("failed", f"classifier_{exc.code}")
        if v.outcome == "ignore":
            return Result("ignored", f"classifier:{v.category}")
        if v.outcome == "notify":
            await self.digest.add(event, why=v.why, category=v.category, urgency=v.urgency)
            return Result("notified", v.category)

        # 5 — route; 7a — the member's tools for this job
        handler = handler_for(event.domain)
        try:
            catalogue = await self.catalogue.for_member(event.tenant_id, event.member_id)
        except BackendError as exc:
            return Result("failed", f"tools_{exc.code}")
        muted = await self.learning.muted(event.tenant_id, event.member_id)
        catalogue = [t for t in catalogue if t.name not in muted]
        pack = self.registry.get(event.app)
        job = f"{v.category}: {v.why}\n{event.title}\n{event.preview}"
        tools = await pick(
            self.llm, catalogue, job=job, apps={pack.app} if pack else set(), hint_words=handler.tool_words, limit=s.tools_max_loaded
        )
        if not any(t.is_write for t in tools):
            await self.digest.add(event, why=v.why, category=v.category, urgency=v.urgency)
            return Result("notified", "no_write_tool")

        # 6 — context (reads only; includes the thread via the app's read tool)
        bundle, evidence = await self.context.build(event, earlier, catalogue, clock)

        # 7b + 8 — plan, then policy (inside the planner)
        try:
            await self.llm.charge(event.tenant_id, s.proactive_daily_ai_calls)
        except ModelBudgetError:
            return Result("skipped", "ai_budget_spent")
        plan = await safe_plan(
            self.planner,
            source="proactive",
            tenant_id=event.tenant_id,
            member_id=event.member_id,
            job=f"Help the member with this {v.category} ({v.urgency}): {v.why}",
            context=bundle,
            evidence=evidence,
            tools=tools,
            clock=clock,
            plays=handler.plays,
            max_steps=s.proactive_max_steps,
            bulk_threshold=s.ask_bulk_threshold,
            allow_question=False,
            muted_tools=muted,
            source_event_id=event.event_id,
        )
        if plan.proposal is None:
            await self.digest.add(event, why=v.why, category=v.category, urgency=v.urgency)
            reason = plan.dropped[0][1] if plan.dropped else "planner_no_action"
            return Result("notified", reason[:60])
        # Proactive never proposes what would need a second confirmation (bulk/irreversible)
        if plan.proposal.needs_confirmation:
            await self.digest.add(event, why=v.why, category=v.category, urgency=v.urgency)
            return Result("notified", "needs_confirmation")

        # 9 — approval card in the member's inbox (the backend notifies; Corsair previews first)
        submitted = await submit(self.backend, plan.proposal, run_id=f"pro:{event.event_id}", channel="inbox")
        made = [st for st in submitted.ok if not st.duplicate]
        if made:
            await self.limits.record_card(event.tenant_id, event.member_id, event.thread_id, len(made))
        ids = tuple(st.action_id for st in submitted.ok if st.action_id)
        if not ids:
            codes = ",".join(st.error_code or "?" for st in submitted.steps)
            return Result("failed", f"propose_{codes}"[:60])
        return Result("proposed", v.category, ids)
