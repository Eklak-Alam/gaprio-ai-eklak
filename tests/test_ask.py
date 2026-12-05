from app.apps.registry import registry
from app.ask.memory import ConversationMemory
from app.ask.service import AskDeps, AskService
from app.brain.finder import Finder
from app.brain.reader import LiveReader
from app.brain.service import Brain
from app.contracts.api import AgentRunRequest
from app.core.config import Settings
from app.integrations.corsair import NativeRecord
from app.planning.planner import Planner
from app.tools.catalogue import ToolCatalogue
from tests.fakes import FakeBackend, FakeCorsair, fake_llm

THREAD = NativeRecord(
    "message",
    {
        "channel": "C1",
        "ts": "1700.1",
        "text": "Login is broken on Safari, can someone file it?",
        "user_profile": {"real_name": "Ravi"},
        "channel_name": "eng",
    },
)


def understanding(intent, path, **kw):
    return {
        "query": kw.pop("query", "q"),
        "intent": intent,
        "path": path,
        "apps": kw.pop("apps", []),
        "people": [],
        "kind": "",
        "window": "none",
        "keywords": kw.pop("keywords", ["login", "safari"]),
        "action": kw.pop("action", ""),
        **kw,
    }


def service(script, redis, backend=None):
    settings = Settings(_env_file=None, service_token="t", redis_url="redis://unused")
    backend = backend or FakeBackend()
    corsair = FakeCorsair(records={"slack:C1:1700.1": THREAD}, search={"slack": [THREAD]})
    llm = fake_llm(script)
    brain = Brain(
        finder=Finder(registry=registry, graph=None, vectors=None, corsair=corsair),
        reader=LiveReader(registry=registry, corsair=corsair),
        embeddings=None,
    )
    deps = AskDeps(
        settings=settings,
        backend=backend,
        brain=brain,
        llm=llm,
        registry=registry,  # type: ignore[arg-type]
        catalogue=ToolCatalogue(backend, registry),
        planner=Planner(llm=llm, registry=registry),  # type: ignore[arg-type]
        memory=ConversationMemory(redis, 6),
    )
    return AskService(deps), backend


def req(q):
    return AgentRunRequest(tenant_id="t1", user_id="u1", conversation_id="c1", query=q)


async def test_fast_answer_is_cited(redis):
    def script(system, user):
        if system.startswith("You read one question"):
            return understanding("answer", "fast")
        return {"answer": "Ravi says login is broken on Safari [1].", "coverage": "complete"}

    svc, _ = service(script, redis)
    res = await svc.run(req("what's wrong with login?"), "assertion")
    assert res.path == "fast" and res.citations and res.citations[0].source_system == "slack"
    assert res.message.endswith("[1].")
    # memory kept the turn for follow-ups
    assert len(await svc.d.memory.history("t1", "u1", "c1")) == 2


async def test_act_drafts_in_chat_without_notification(redis):
    def script(system, user):
        if system.startswith("You read one question"):
            return understanding("act", "act", apps=["jira"], action="Create a Jira issue for the Safari login bug")
        if system.startswith("You plan changes"):
            ev = user["evidence"][0]["id"]
            return {
                "act": True,
                "summary": "I'll file this in Jira:",
                "steps": [
                    {
                        "step_id": "s1",
                        "tool": "jira_create_issue",
                        "parameters": {"project": "ENG", "summary": "Login broken on Safari"},
                        "reason": "Ravi reported it in #eng",
                        "evidence_ids": [ev],
                    }
                ],
            }
        return {"tools": ["jira_create_issue"]}

    svc, backend = service(script, redis)
    res = await svc.run(req("create a jira ticket for the safari login bug"), "assertion")
    assert res.intent == "act" and "Should I do this?" in res.message
    assert res.actions and res.actions[0].action_id == "act_1" and res.actions[0].channel == "chat"
    sent = backend.proposed[0]
    assert sent["channel"] == "chat" and sent["run_id"].startswith("ask:")


async def test_act_refused_preview_changes_nothing(redis):
    def script(system, user):
        if system.startswith("You read one question"):
            return understanding("act", "act", apps=["jira"])
        if system.startswith("You plan changes"):
            return {"act": True, "steps": [{"tool": "jira_create_issue", "parameters": {"project": "X", "summary": "y"}, "reason": "r"}]}
        return {"tools": []}

    svc, _ = service(script, redis, FakeBackend(refuse={"jira_create_issue"}))
    res = await svc.run(req("create a ticket"), "assertion")
    assert "Nothing was changed" in res.message and res.actions[0].error


async def test_lookup_uses_read_tool(redis):
    def script(system, user):
        if system.startswith("You read one question"):
            return understanding("answer", "lookup", apps=["jira"])
        if system.startswith("Choose the read tool"):
            return {"calls": [{"tool": "jira_search_issues", "parameters": {"jql": "assignee = currentUser()"}}]}
        return {"answer": "You have 1 open issue [1].", "coverage": "complete"}

    svc, backend = service(script, redis)
    res = await svc.run(req("how many open jira issues do I have"), "assertion")
    assert res.path == "lookup" and backend.reads[0]["tool"] == "jira_search_issues"
    assert res.citations[0].anchor == "tool:jira_search_issues"


async def test_model_down_still_answers_from_sources(redis):
    def script(system, user):
        raise RuntimeError("provider down")

    svc, _ = service(script, redis)
    res = await svc.run(req("what did Ravi say about login"), "assertion")
    assert res.coverage == "partial" and res.citations and "model_unavailable" in res.warnings
