from datetime import UTC, datetime

from app.apps.registry import registry
from app.contracts.proposals import ContextBundle, ProposalStep
from app.contracts.records import Evidence
from app.core.clock import Clock
from app.planning.planner import Planner
from app.tools.catalogue import to_spec
from app.tools.policy import check
from tests.fakes import TOOLS, fake_llm

SPECS = {s.name: s for t in TOOLS if (s := to_spec(t))}
CLOCK = Clock(timezone="UTC", now=datetime(2026, 12, 4, 9, tzinfo=UTC))


def step(tool, params, **kw):
    return ProposalStep(step_id=kw.pop("step_id", "s1"), tool=tool, parameters=params, reason="r", **kw)


def test_policy_drops_unknown_read_and_bad_params():
    out = check(
        [
            step("nope_tool", {}, step_id="a"),
            step("slack_get_thread", {"channel": "C", "ts": "1"}, step_id="b"),
            step("jira_create_issue", {"project": "ENG"}, step_id="c"),
            step("jira_create_issue", {"project": "ENG", "summary": "Fix login"}, step_id="d"),
        ],
        SPECS,
        known_text="",
        max_steps=4,
        bulk_threshold=10,
    )
    assert [s.step_id for s in out.steps] == ["d"]
    assert {sid for sid, _ in out.dropped} == {"a", "b", "c"}


def test_policy_blocks_invented_recipients_and_flags_bulk():
    params = {"to": ["boss@acme.com"], "subject": "Hi", "body": "x"}
    out = check([step("gmail_create_draft", params)], SPECS, known_text="ravi@acme.com", max_steps=2, bulk_threshold=10)
    assert not out.steps and "recipient" in out.dropped[0][1]
    many = {"to": [f"p{i}@acme.com" for i in range(12)], "subject": "Hi", "body": "x"}
    out = check([step("gmail_create_draft", many)], SPECS, known_text=" ".join(many["to"]), max_steps=2, bulk_threshold=10)
    assert out.steps and any("12 items" in c for c in out.confirm)


def test_policy_marks_irreversible_high_risk_and_respects_mutes():
    out = check([step("calendar_delete_event", {"event_id": "e1"})], SPECS, known_text="", max_steps=2, bulk_threshold=10)
    assert out.steps[0].risk == "high" and not out.steps[0].reversible and out.confirm
    out = check(
        [step("jira_create_issue", {"project": "E", "summary": "s"})],
        SPECS,
        known_text="",
        max_steps=2,
        bulk_threshold=10,
        muted_tools=frozenset({"jira_create_issue"}),
    )
    assert not out.steps


async def test_planner_builds_checked_proposal_with_card_links():
    ev = Evidence.make(
        source="slack",
        resource_type="message",
        external_id="C1:1",
        anchor="message:C1:1",
        text="Ravi: login is broken on Safari",
        title="#eng",
        url="https://acme.slack.com/x",
    )

    def script(system, user):
        return {
            "act": True,
            "summary": "File the bug",
            "steps": [
                {
                    "step_id": "s1",
                    "tool": "jira_create_issue",
                    "parameters": {"project": "ENG", "summary": "Login broken on Safari"},
                    "reason": "Ravi reported it",
                    "evidence_ids": [ev.evidence_id],
                },
                {"step_id": "s2", "tool": "made_up_tool", "parameters": {}, "reason": "x"},
            ],
        }

    planner = Planner(llm=fake_llm(script), registry=registry)
    plan = await planner.plan(
        source="ask",
        tenant_id="t1",
        member_id="u1",
        job="file a ticket for the safari bug",
        context=ContextBundle(),
        evidence=[ev],
        tools=list(SPECS.values()),
        clock=CLOCK,
        max_steps=4,
    )
    assert plan.proposal and [s.tool for s in plan.proposal.steps] == ["jira_create_issue"]
    assert plan.proposal.evidence[0]["app"] == "slack" and plan.proposal.evidence[0]["url"].startswith("https://")
    assert plan.dropped == [("s2", "tool not available to this member")]


async def test_planner_question_when_detail_missing():
    planner = Planner(llm=fake_llm(lambda s, u: {"act": False, "question": "Which Jira project?", "steps": []}), registry=registry)
    plan = await planner.plan(
        source="ask",
        tenant_id="t1",
        member_id="u1",
        job="make a ticket",
        context=ContextBundle(),
        evidence=[],
        tools=list(SPECS.values()),
        clock=CLOCK,
    )
    assert plan.proposal is None and plan.question == "Which Jira project?"
