import json

from app.apps.registry import AppRegistry, registry
from app.contracts.events import Domain, Origin
from app.integrations.corsair import NativeRecord


def fields(**kw):
    base = {
        "event_id": "e1",
        "tenant_id": "t1",
        "user_id": "u1",
        "op": "created",
        "actor_name": "Ravi",
        "text": "can you review the deck by Friday?",
        "signals": json.dumps({"request": True, "deadline": True}),
        "published_at": "2026-12-04T10:00:00Z",
        "made_by_gaprio": "false",
        "from_self": "false",
    }
    return {**base, **kw}


def test_every_pack_is_found_by_all_its_names():
    for pack in registry.packs:
        assert registry.get(pack.id) is pack
        assert registry.get(pack.app) is pack
        assert registry.get(pack.etl_source) is pack
    assert registry.get("googledrive").id == "google_drive"
    assert registry.for_tool("jira_create_issue").id == "jira"
    assert registry.for_tool("calendar_find_free_time").id == "google_calendar"


def test_duplicate_names_are_refused():
    import pytest

    with pytest.raises(ValueError):
        AppRegistry((registry.get("slack"), registry.get("slack").__class__(id="x", label="X", app="slack", etl_source="x")))


def test_slack_event_groups_by_channel_and_detects_dm():
    ev = registry.get("slack").from_event(fields(app="slack", entity="message", external_id="C123:1700.1", where="direct message"))
    assert ev.domain == Domain.CONVERSATION and ev.thread_id == "slack:C123"
    assert ev.direct and ev.signals["request"] and ev.origin == Origin.HUMAN


def test_unknown_entity_is_not_an_event():
    assert registry.get("slack").from_event(fields(app="slack", entity="channel")) is None


def test_gaprio_marker_sets_origin():
    ev = registry.get("jira").from_event(fields(app="jira", entity="comment", external_id="10001", where="ENG-7", made_by_gaprio="true"))
    assert ev.origin == Origin.GAPRIO and ev.thread_id == "jira:ENG-7" and ev.domain == Domain.TASK


def test_thread_read_tools():
    jira = registry.get("jira")
    ev = jira.from_event(fields(app="jira", entity="comment", external_id="10001", where="ENG-7"))
    assert jira.thread_read(ev) == ("jira_get_issue", {"key": "ENG-7"})
    gh = registry.get("github")
    ev = gh.from_event(fields(app="github", entity="comment", external_id="x", url="https://github.com/acme/api/issues/42#c1"))
    assert gh.thread_read(ev) == ("github_get_issue", {"repo": "acme/api", "number": 42})
    assert ev.thread_id == "github:acme/api#42"


def test_index_child_records_point_to_parent():
    p = registry.get("fireflies").pointer_from_index({"entity_type": "action_item", "source_id": "M1:3", "title": "Sync"})
    assert p.resource_type == "meeting" and p.external_id == "M1"
    assert registry.get("slack").pointer_from_index({"entity_type": "user", "source_id": "U1"}) is None


def test_jira_render_has_facts_and_comments():
    rec = NativeRecord(
        "task",
        {
            "key": "ENG-7",
            "url": "https://x.atlassian.net/browse/ENG-7",
            "fields": {"summary": "Login broken", "status": {"name": "In Progress"}, "assignee": {"displayName": "Asha"}},
            "comments": [{"id": "9", "author": "Ravi", "created": "2026-12-01", "body_text": "Still failing on Safari"}],
        },
    )
    r = registry.get("jira").render(rec, "ENG-7")
    assert r.title.startswith("ENG-7")
    assert "In Progress" in r.sections[0].text and "Asha" in r.sections[0].text
    assert r.sections[-1].anchor == "comment:9"


def test_gmail_render_decodes_body_and_cuts_quotes():
    import base64

    body = base64.urlsafe_b64encode(b"Please send the invoice.\n\nOn Mon, Ravi wrote:\n> old stuff").decode().rstrip("=")
    rec = NativeRecord(
        "email_thread",
        {
            "messages": [
                {
                    "id": "m1",
                    "payload": {
                        "headers": [{"name": "Subject", "value": "Invoice"}, {"name": "From", "value": "Ravi <r@x.com>"}],
                        "mimeType": "text/plain",
                        "body": {"data": body},
                    },
                }
            ]
        },
    )
    r = registry.get("gmail").render(rec, "th1")
    assert r.title == "Invoice"
    assert "Please send the invoice." in r.sections[0].text and "old stuff" not in r.sections[0].text
