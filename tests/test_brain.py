from datetime import UTC, datetime

import pytest

from app.apps.registry import registry
from app.ask.answer import citations_for
from app.brain.evidence import lexical, select
from app.brain.files import extract
from app.brain.fusion import rrf
from app.brain.understanding import heuristic, window_bounds
from app.contracts.records import Evidence, LiveRecord, Pointer, Section
from app.core.clock import Clock
from app.core.errors import ModelError

CLOCK = Clock(timezone="Asia/Kolkata", now=datetime(2026, 12, 4, 15, 0, tzinfo=UTC))


def p(source, ext, title=None):
    return Pointer(source=source, resource_type="task", external_id=ext, title=title)


def test_rrf_rewards_agreement_and_keeps_titles():
    fused = rrf([[p("jira", "A"), p("jira", "B")], [p("jira", "B", "Bee"), p("jira", "C")]])
    assert fused[0].external_id == "B" and fused[0].title == "Bee"


@pytest.mark.parametrize(
    ("q", "intent", "path"),
    [
        ("hi!", "chat", "chat"),
        ("create a jira ticket for the login bug", "act", "act"),
        ("how many open tasks do I have", "answer", "lookup"),
        ("why did the release slip across teams", "answer", "deep"),
        ("what did Ravi say about pricing", "answer", "fast"),
    ],
)
def test_heuristic_paths(q, intent, path):
    u = heuristic(q, registry, CLOCK)
    assert (u.intent, u.path) == (intent, path)


def test_heuristic_listing_for_my_meetings_this_week():
    u = heuristic("my meetings this week", registry, CLOCK)
    assert u.listing and u.listing.labels == ("Meeting",) and u.listing.mine


def test_window_bounds_are_local_days():
    since, until, upcoming = window_bounds("tomorrow", CLOCK)
    assert (until - since).days == 1 and upcoming


def test_lexical_prefers_matching_passage():
    s = lexical("invoice due friday", ["lunch plans", "the invoice is due on friday", ""])
    assert s[1] > s[0] and s[2] == 0


async def test_select_keeps_headers_and_limits():
    now = datetime.now(UTC)
    recs = [
        LiveRecord(
            pointer=p("jira", f"E-{i}"),
            title=f"E-{i}",
            fetched_at=now,
            sections=[Section(anchor=f"task:E-{i}", text=f"Status: open {i}"), Section(anchor=f"comment:{i}", text="invoice talk " * 3)],
        )
        for i in range(6)
    ]
    ev = await select("invoice", recs, embeddings=None, max_items=5)
    assert len(ev) == 5 and ev[0].anchor == "task:E-0"


def test_citations_are_validated_and_renumbered():
    ev = [Evidence.make(source="jira", resource_type="task", external_id=str(i), anchor="a", text=f"t{i}") for i in range(3)]
    text, cites = citations_for("Second [3] then first [1] and [3].", ev)
    assert text == "Second [1] then first [2] and [1]."
    assert [c.resource_id for c in cites] == ["jira:task:2", "jira:task:0"]
    with pytest.raises(ModelError):
        citations_for("bad [4]", ev)


def test_extract_plain_text_chunks_and_binary_ignored():
    parts = extract(("para one\n\n" * 400).encode(), "text/plain")
    assert parts and parts[0][0] == "part:1"
    assert extract(b"\x00\x01binary", "application/octet-stream") == []
