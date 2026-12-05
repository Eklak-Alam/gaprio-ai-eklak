"""Test doubles: a scripted model, a backend, Corsair retrieval and tool descriptors. No network."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from pydantic import SecretStr

from app.contracts.actor import Actor, ConnectorGrant
from app.core.errors import BackendError
from app.integrations.corsair import ContentResult, NativeRecord
from app.integrations.llm import LLM

Script = Callable[[str, Any], dict[str, Any]]


def fake_llm(script: Script, redis: Any = None) -> LLM:
    """An LLM whose completion is `script(system_prompt, user_payload)` → JSON object."""

    async def completion(*, model: str, messages: list[dict[str, str]], **_: Any) -> dict[str, Any]:
        system, user = messages[0]["content"], messages[-1]["content"]
        try:
            payload: Any = json.loads(user)
        except ValueError:
            payload = user
        return {"choices": [{"message": {"content": json.dumps(script(system, payload))}}]}

    return LLM(small="deepseek/test", large="deepseek/test", api_keys={}, completion=completion, redis=redis, max_retries=0)


def tool(
    name: str,
    kind: str = "write",
    *,
    app: str,
    required: list[str] | None = None,
    props: dict[str, Any] | None = None,
    risk: str | None = None,
    undo: str = "",
) -> dict[str, Any]:
    return {
        "name": name,
        "title": name.replace("_", " "),
        "description": f"{name} tool",
        "app": app,
        "kind": kind,
        "risk": risk or ("read" if kind == "read" else "write"),
        "undo": undo,
        "source": "curated",
        "parametersSchema": {"type": "object", "properties": props or {}, "required": required or []},
    }


TOOLS = [
    tool(
        "slack_post_message",
        app="slack",
        required=["channel", "text"],
        props={"channel": {"type": "string"}, "text": {"type": "string"}, "thread_ts": {"type": "string"}},
        undo="slack_delete_message",
    ),
    tool(
        "slack_get_thread", "read", app="slack", required=["channel", "ts"], props={"channel": {"type": "string"}, "ts": {"type": "string"}}
    ),
    tool(
        "jira_create_issue",
        app="jira",
        required=["project", "summary"],
        props={"project": {"type": "string"}, "summary": {"type": "string"}},
    ),
    tool("jira_search_issues", "read", app="jira", required=["jql"], props={"jql": {"type": "string"}}),
    tool(
        "gmail_create_draft",
        app="gmail",
        required=["to", "subject", "body"],
        props={"to": {"type": "array"}, "subject": {"type": "string"}, "body": {"type": "string"}},
    ),
    tool("calendar_delete_event", app="googlecalendar", required=["event_id"], props={"event_id": {"type": "string"}}, risk="sensitive"),
]


class FakeBackend:
    def __init__(self, tools: list[dict[str, Any]] | None = None, read_result: Any = None, refuse: set[str] | None = None) -> None:
        self._tools = TOOLS if tools is None else tools
        self.read_result = read_result if read_result is not None else {"issues": [{"key": "ENG-1", "status": "Open"}], "total": 1}
        self.refuse = refuse or set()
        self.proposed: list[dict[str, Any]] = []
        self.reads: list[dict[str, Any]] = []

    async def resolve_actor(
        self, *, tenant_id: str, user_id: str, conversation_id: str | None, assertion: str | None, timezone: str | None = None
    ) -> Actor:
        return actor(tenant_id, user_id)

    async def tools(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        return self._tools

    async def read(
        self, tenant_id: str, user_id: str, tool: str, parameters: dict[str, Any], *, run_id: str | None = None, step_id: str | None = None
    ) -> Any:
        self.reads.append({"tool": tool, "parameters": parameters, "run_id": run_id})
        return self.read_result

    async def propose(self, **kw: Any) -> tuple[dict[str, Any], bool]:
        if kw["tool"] in self.refuse:
            raise BackendError(400, "VALIDATION_ERROR", "bad parameters")
        self.proposed.append(kw)
        return {"id": f"act_{len(self.proposed)}", "status": "PROPOSED", "summary": f"Run {kw['tool']}", "targets": {}}, False


def actor(tenant_id: str = "t1", user_id: str = "u1", sources: tuple[str, ...] = ("slack", "jira", "gmail")) -> Actor:
    return Actor(
        tenant_id=tenant_id,
        user_id=user_id,
        request_id="req1",
        authorization_ref=SecretStr("v1.secret"),
        grants=tuple(
            ConnectorGrant(
                tenant_id=tenant_id,
                user_id=user_id,
                connector_id=f"c-{s}",
                grant_id=f"g-{s}",
                source_system=s,
                source_principal_id="p",
                generation="1",
            )
            for s in sources
        ),
    )


class FakeCorsair:
    def __init__(self, records: dict[str, NativeRecord] | None = None, search: dict[str, list[NativeRecord]] | None = None) -> None:
        self.records = records or {}
        self._search = search or {}

    async def search(self, source: str, actor: Actor, query: str, budget: Any) -> tuple[list[NativeRecord], bool]:
        return self._search.get(source, []), False

    async def content(self, source: str, actor: Actor, resource_type: str, external_id: str, budget: Any) -> ContentResult:
        rec = self.records.get(f"{source}:{external_id}")
        if rec is None:
            from app.core.errors import SourceError

            raise SourceError("denied_or_missing", "gone")
        return ContentResult(record=rec, version=rec.version)
