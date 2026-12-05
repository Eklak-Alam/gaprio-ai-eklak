"""The seven domain handlers. Each is small on purpose: shared behaviour lives in base.py and the
pipeline; a handler only says what is special about its kind of work."""

from __future__ import annotations

from dataclasses import dataclass

from app.contracts.events import AppEvent, Domain
from app.domains.base import ContextNeeds, DomainHandler, RuleVerdict


@dataclass(frozen=True)
class ConversationHandler(DomainHandler):
    def rule(self, event: AppEvent) -> RuleVerdict | None:
        if event.op == "deleted":
            return RuleVerdict("ignore", "deleted")
        if event.from_member:
            return RuleVerdict("ignore", "written_by_member")
        s = event.signals
        # A channel message that neither mentions the member nor asks anything is chatter
        if (
            not event.direct
            and not event.mentions_member
            and not (s.get("request") or s.get("question") or s.get("deadline") or s.get("urgent"))
        ):
            return RuleVerdict("ignore", "no_signal")
        return None


@dataclass(frozen=True)
class EmailHandler(DomainHandler):
    def rule(self, event: AppEvent) -> RuleVerdict | None:
        if event.op == "deleted":
            return RuleVerdict("ignore", "deleted")
        if event.from_member:
            return RuleVerdict("ignore", "sent_by_member")
        return None


@dataclass(frozen=True)
class TaskHandler(DomainHandler):
    def rule(self, event: AppEvent) -> RuleVerdict | None:
        if event.op == "deleted":
            return RuleVerdict("ignore", "deleted")
        if event.from_member:
            return RuleVerdict("ignore", "changed_by_member")
        return None


@dataclass(frozen=True)
class MeetingHandler(DomainHandler):
    def rule(self, event: AppEvent) -> RuleVerdict | None:
        if event.op == "deleted":
            return RuleVerdict("ignore", "deleted")
        if event.kind == "meeting" and event.op == "updated":
            return RuleVerdict("ignore", "meeting_edit")
        return None


@dataclass(frozen=True)
class CalendarHandler(DomainHandler):
    def rule(self, event: AppEvent) -> RuleVerdict | None:
        if event.op == "deleted":
            # A cancelled meeting is worth knowing about, never worth acting on by itself
            return RuleVerdict("notify", "event_cancelled", category="meeting follow-up", urgency="today")
        if event.from_member:
            return RuleVerdict("ignore", "own_event")
        return None


HANDLERS: dict[Domain, DomainHandler] = {
    Domain.CONVERSATION: ConversationHandler(
        domain=Domain.CONVERSATION,
        guide=(
            "Needs action when someone asks the member something, asks them to do something, "
            "assigns work, sets a deadline, or reports a problem the member owns. Small talk, FYIs "
            "and messages already answered in the thread need nothing."
        ),
        plays=(
            "reply in the thread with what was asked (from evidence only); create a task when the "
            "member is asked to do real work later; add a reaction only to acknowledge."
        ),
        tool_words=("reply", "message", "thread", "task", "create", "reaction"),
    ),
    Domain.EMAIL: EmailHandler(
        domain=Domain.EMAIL,
        guide=(
            "Needs action when a person (not a newsletter or system) writes to the member with a "
            "question, request, deadline, invoice, approval or meeting request. Receipts, "
            "notifications and CCs for awareness need nothing."
        ),
        plays="draft a reply in the thread; create a task for real follow-up work; propose a meeting time.",
        tool_words=("draft", "reply", "email", "task", "create", "calendar"),
    ),
    Domain.TASK: TaskHandler(
        domain=Domain.TASK,
        guide=(
            "Needs action when work is assigned to the member, a deadline moves close or changes, "
            "someone asks the member a question in a comment, or a task the member owns is blocked."
        ),
        plays="answer the comment; update status/assignee when the evidence says so; link duplicates.",
        tool_words=("comment", "update", "assign", "transition", "status", "issue", "task"),
        context=ContextNeeds(open_work=True),
    ),
    Domain.MEETING: MeetingHandler(
        domain=Domain.MEETING,
        guide=(
            "Needs action when a meeting produced action items for the member, decisions others "
            "wait on, or a follow-up was promised. A meeting with no outcome for the member needs nothing."
        ),
        plays="create tasks for the member's action items (check open work first); send the follow-up promised.",
        tool_words=("task", "create", "issue", "message", "draft", "follow"),
        context=ContextNeeds(open_work=True),
    ),
    Domain.DOCUMENT: DomainHandler(
        domain=Domain.DOCUMENT,
        guide="Needs action when a comment asks the member a question, asks for review, or assigns them.",
        plays="reply to the comment's request by message; create a review task.",
        tool_words=("comment", "share", "task", "message"),
    ),
    Domain.CALENDAR: CalendarHandler(
        domain=Domain.CALENDAR,
        guide=(
            "Needs action when someone invites the member and expects an answer, moves a meeting "
            "into a conflict, or asks for a time. Routine updates to accepted events need nothing."
        ),
        plays="propose a free slot; prepare a short agenda message; never accept or decline for the member.",
        tool_words=("calendar", "event", "free", "time", "meeting"),
        context=ContextNeeds(calendar=True, open_work=False),
    ),
    Domain.CODE: DomainHandler(
        domain=Domain.CODE,
        guide=(
            "Needs action when the member is asked to review, is assigned, is mentioned with a "
            "question, or a PR/issue they own gets a blocking comment or failing review."
        ),
        plays="comment on the issue or PR; create a linked task; never merge, close or relabel.",
        tool_words=("comment", "issue", "pull", "review", "task"),
        context=ContextNeeds(open_work=True),
    ),
}


def handler_for(domain: Domain) -> DomainHandler:
    return HANDLERS[domain]
