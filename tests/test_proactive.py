import json
from datetime import UTC, datetime

from app.apps.registry import registry
from app.contracts.events import Actor, AppEvent, Domain, Origin
from app.contracts.proposals import ActionOutcome
from app.core.config import Settings
from app.planning.planner import Planner
from app.proactive.context import ContextBuilder
from app.proactive.debounce import Debouncer
from app.proactive.digest import Digest
from app.proactive.gate import gate
from app.proactive.learning import Learning
from app.proactive.limits import Limits
from app.proactive.pipeline import Pipeline
from app.proactive.sources import StreamReader, parse
from app.proactive.stats import Stats
from app.tools.catalogue import ToolCatalogue
from tests.fakes import FakeBackend, fake_llm

NOW = datetime.now(UTC).isoformat()


def event(**kw):
    base = dict(
        event_id="e1",
        tenant_id="t1",
        member_id="u1",
        app="slack",
        domain=Domain.CONVERSATION,
        kind="message",
        external_id="C1:1700.1",
        thread_id="slack:C1",
        actor=Actor(name="Ravi"),
        where="#eng",
        preview="@asha can you file the Safari login bug today?",
        published_at=NOW,
        signals={"request": True, "mention": True},
        mentions_member=True,
    )
    return AppEvent(**{**base, **kw})


def test_gate_rules():
    assert gate(event(origin=Origin.GAPRIO), max_age_minutes=60).reason == "made_by_gaprio"
    assert gate(event(actor=Actor(name="bot", is_bot=True)), max_age_minutes=60).reason == "bot"
    assert gate(event(published_at="2020-01-01T00:00:00Z"), max_age_minutes=60).reason == "too_old"
    assert gate(event(from_member=True), max_age_minutes=60).reason == "written_by_member"
    chatter = event(signals={}, mentions_member=False, preview="shipping the build now")
    assert gate(chatter, max_age_minutes=60).reason == "no_signal"
    cancelled = event(app="google_calendar", domain=Domain.CALENDAR, kind="event", op="deleted")
    assert gate(cancelled, max_age_minutes=60).outcome == "notify"
    assert gate(event(), max_age_minutes=60) is None


def test_parse_events_v1_and_knowledge_adapter():
    f = {
        "event_id": "e9",
        "tenant_id": "t1",
        "user_id": "u1",
        "app": "jira",
        "entity": "issue",
        "external_id": "ENG-1",
        "text": "x",
        "signals": "{}",
        "published_at": NOW,
    }
    assert parse(f, registry).domain == Domain.TASK
    k = {
        "event_id": "e9",
        "tenant_id": "t1",
        "member_id": "u1",
        "source": "linear",
        "entity_type": "issue",
        "source_id": "LIN-2",
        "preview": "y",
    }
    ev = parse(k, registry, "knowledge.changed.v1")
    assert ev.app == "linear" and ev.external_id == "LIN-2" and ev.preview == "y"
    assert parse({**f, "app": "unknown"}, registry) is None


async def test_stream_reader_roundtrip(redis):
    reader = StreamReader(redis, registry, consumer="w1")
    await reader.read(["t1"], block_ms=10)  # creates the group at "$"
    await redis.xadd(
        "stream:t1:events.v1",
        {
            "event_id": "e1",
            "tenant_id": "t1",
            "user_id": "u1",
            "app": "slack",
            "entity": "message",
            "external_id": "C1:1",
            "text": "hi?",
            "signals": "{}",
        },
    )
    got = await reader.read(["t1"], block_ms=10)
    assert len(got) == 1 and got[0].event and got[0].event.app == "slack"
    await reader.ack(got[0])
    assert await reader.tenants(()) == ["t1"]


async def test_debounce_groups_a_burst(redis):
    d = Debouncer(redis, chat_seconds=0)
    assert not d.waits(event())
    d = Debouncer(redis, chat_seconds=60)
    await d.hold(event(event_id="a", occurred_at="2026-12-04T10:00:00Z"))
    await d.hold(event(event_id="b", occurred_at="2026-12-04T10:00:30Z"))
    assert await d.due() == []
    await redis.zadd("ai:burst:due", {"ai:burst:t1:u1:slack:C1": 0})
    [(latest, earlier)] = await d.due()
    assert latest.event_id == "b" and [e.event_id for e in earlier] == ["a"]


async def test_learning_mutes_after_repeated_declines(redis):
    learning = Learning(redis)
    for i in range(3):
        await learning.record(
            ActionOutcome(type="rejected", action_id=str(i), tenant_id="t1", member_id="u1", tool="slack_post_message", run_id="pro:x")
        )
    assert await learning.muted("t1", "u1") == frozenset({"slack_post_message"})
    await learning.record(ActionOutcome(type="approved", action_id="9", tenant_id="t1", member_id="u1", tool="slack_post_message"))
    assert await learning.muted("t1", "u1") == frozenset()
    # declining an Ask draft never mutes proactive
    await learning.record(
        ActionOutcome(type="rejected", action_id="a", tenant_id="t1", member_id="u1", tool="jira_create_issue", run_id="ask:r")
    )
    assert "jira_create_issue" not in await learning.muted("t1", "u1")


def pipeline(redis, script, backend=None):
    s = Settings(_env_file=None, proactive_cards_per_member_day=1)
    backend = backend or FakeBackend()
    llm = fake_llm(script, redis)
    learning = Learning(redis)
    return Pipeline(
        settings=s,
        registry=registry,
        llm=llm,
        backend=backend,
        catalogue=ToolCatalogue(backend, registry),  # type: ignore[arg-type]
        planner=Planner(llm=llm, registry=registry),
        context=ContextBuilder(registry=registry, backend=backend, graph=None, learning=learning),  # type: ignore[arg-type]
        limits=Limits(redis, cards_per_day=1, cooldown_minutes=60),
        learning=learning,
        digest=Digest(redis),
        stats=Stats(redis),
    ), backend


def acting_script(system, user):
    if system.startswith("You decide whether"):
        return {
            "needs_action": True,
            "outcome": "act",
            "category": "request",
            "urgency": "today",
            "confidence": 0.9,
            "why": "Ravi asked to file a bug",
        }
    if system.startswith("Pick the tools"):
        return {"tools": ["jira_create_issue", "slack_post_message"]}
    if system.startswith("You plan changes"):
        ev = user["evidence"][-1]["id"]
        return {
            "act": True,
            "steps": [
                {
                    "tool": "jira_create_issue",
                    "parameters": {"project": "ENG", "summary": "Safari login bug"},
                    "reason": "Ravi asked you to file it",
                    "evidence_ids": [ev],
                }
            ],
        }
    return {}


async def test_pipeline_proposes_to_inbox_then_cools_down(redis):
    pipe, backend = pipeline(redis, acting_script)
    res = await pipe.handle(event())
    assert res.outcome == "proposed" and res.action_ids == ("act_1",)
    sent = backend.proposed[0]
    assert sent["channel"] == "inbox" and sent["source_event_id"] == "e1" and sent["run_id"] == "pro:e1"
    # thread context came through the app's read tool, as the member
    assert backend.reads and backend.reads[0]["tool"] == "slack_get_thread"
    again = await pipe.handle(event(event_id="e2"))
    assert again.outcome == "skipped" and again.reason == "thread_cooldown"
    stats = await Stats(redis).day("t1")
    assert stats["proposed:request"] == 1


async def test_pipeline_notify_goes_to_digest_not_card(redis):
    def script(system, user):
        return {
            "needs_action": False,
            "outcome": "notify",
            "category": "risk",
            "urgency": "today",
            "confidence": 0.8,
            "why": "Release slipped",
        }

    pipe, backend = pipeline(redis, script)
    res = await pipe.handle(event())
    assert res.outcome == "notified" and not backend.proposed
    items = await Digest(redis).list("t1", "u1")
    assert items[0]["why"] == "Release slipped"


async def test_pipeline_unsure_means_no(redis):
    def script(system, user):
        return {"needs_action": True, "outcome": "act", "category": "request", "urgency": "today", "confidence": 0.3}

    pipe, backend = pipeline(redis, script)
    assert (await pipe.handle(event())).outcome == "ignored" and not backend.proposed


async def test_pipeline_respects_ai_budget(redis):
    pipe, backend = pipeline(redis, acting_script)
    pipe.s = Settings(_env_file=None, proactive_daily_ai_calls=1)
    await redis.set(f"ai:calls:t1:{datetime.now(UTC):%Y-%m-%d}", 5)
    res = await pipe.handle(event())
    assert res.reason == "ai_budget_spent" and not backend.proposed


def test_event_for_model_has_no_ids():
    data = event().for_model()
    assert "event_id" not in json.dumps(data) and data["hints"] == ["mention", "request"]
