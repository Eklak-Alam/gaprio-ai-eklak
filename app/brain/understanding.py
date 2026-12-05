"""Understand a question before doing anything: rewrite follow-ups, pick the intent and the path.

One small-model call returns a structured reading of the question. If the model is down or slow,
`heuristic()` gives a usable reading from the words alone, so Ask still answers.

Paths (architecture, "Ask"):
  fast    one round of index + live search, read a few records, answer         (3–6 s)
  lookup  counts and lists straight from the apps through Corsair read tools   (2–4 s)
  deep    a short agent loop (≤ ask_deep_max_steps) for questions that need several hops
  act     the member wants something changed: draft it and ask "Should I do this?"
  chat    greetings and small talk: no retrieval
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.apps.registry import AppRegistry
from app.contracts.api import AskPath, Intent
from app.core.clock import Clock
from app.core.coerce import one_of
from app.core.errors import GaprioError
from app.integrations.index.graph import Listing
from app.integrations.llm import LLM

KIND_LABELS: dict[str, tuple[str, ...]] = {
    "meeting": ("Meeting",),
    "task": ("Task", "ActionItem", "Issue"),
    "email": ("EmailThread",),
    "message": ("Message",),
    "file": ("File",),
    "event": ("Event",),
    "pull_request": ("PullRequest",),
}
WINDOWS = {
    "today",
    "yesterday",
    "tomorrow",
    "this_week",
    "last_week",
    "next_week",
    "this_month",
    "last_month",
    "recent",
    "upcoming",
    "none",
}

STOP = set(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "from",
        "by",
        "with",
        "about",
        "into",
        "over",
        "after",
        "before",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "i",
        "me",
        "my",
        "mine",
        "we",
        "our",
        "you",
        "your",
        "he",
        "she",
        "they",
        "them",
        "their",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "all",
        "any",
        "some",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "please",
        "tell",
        "show",
        "give",
        "find",
        "get",
        "let",
        "know",
        "latest",
        "last",
        "recent",
        "today",
        "yesterday",
        "tomorrow",
        "week",
        "month",
        "any",
        "there",
        "gaprio",
        "hey",
        "hi",
        "hello",
        "just",
        "also",
        "more",
        "most",
        "much",
        "many",
    ]
)
ACT_VERBS = re.compile(
    r"^\s*(please\s+)?(create|make|add|send|post|reply|draft|schedule|book|set up|setup|assign|reassign|move|"
    r"update|change|close|reopen|comment|remind|invite|share|forward|rename|transition|mark|tag|mention|"
    r"write|open an?|file an?)\b",
    re.IGNORECASE,
)
COUNT = re.compile(r"\b(how many|count|number of|total|list (all|every)|all my|every)\b", re.IGNORECASE)
DEEP = re.compile(
    r"\b(why|compare|across|summari[sz]e (all|every|everything)|timeline|what changed|root cause|trend|between)\b", re.IGNORECASE
)
CHAT = re.compile(
    r"^\s*(hi+|hello|hey|thanks?( you)?|thank you|ok(ay)?|good (morning|evening|night)|bye|who are you|what can you do)[\s!.?]*$",
    re.IGNORECASE,
)

SYSTEM = """You read one question a member asks their work assistant and return JSON only.

Fields:
- "query": the question rewritten to stand alone (resolve "it", "that", "him" from the history). Same language.
- "intent": "answer" (wants information), "act" (wants something created/sent/changed), "answer_then_act" (both), "chat" (small talk).
- "path": "fast" (a normal question), "lookup" (a count or a complete list of items straight from an app),
  "deep" (needs several searches or comparing many things), "act" (the change itself), "chat".
- "apps": app ids the question is about, from {apps}; [] when not specific.
- "people": names of people mentioned (not the member).
- "kind": one of meeting, task, email, message, file, event, pull_request, or "" when unclear.
- "window": one of today, yesterday, tomorrow, this_week, last_week, next_week, this_month, last_month, recent, upcoming, none.
- "mine": true when the member asks about their own items ("my tasks", "assigned to me").
- "open_only": true for open/pending/not done items.
- "keywords": up to 6 search words (no stop words, no dates).
- "action": for act intents, the change in one sentence; else "".

Today is {today} ({weekday}), local time {local_time} {timezone}."""


@dataclass
class Understanding:
    query: str
    intent: Intent = "answer"
    path: AskPath = "fast"
    apps: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    kind: str = ""
    window: str = "none"
    mine: bool = False
    open_only: bool = False
    keywords: list[str] = field(default_factory=list)
    action: str = ""
    listing: Listing | None = None
    by_model: bool = False

    @property
    def words(self) -> list[str]:
        """Search words for the graph: keywords plus people, lower-cased, de-duplicated."""
        out = [w.casefold() for w in [*self.keywords, *self.people] if w and len(w) > 1]
        return list(dict.fromkeys(out))[:10]


def keywords(text: str) -> list[str]:
    found = re.findall(r"[\w][\w.@-]{1,40}", text.casefold())
    return [w for w in dict.fromkeys(found) if w not in STOP and not w.isdigit()][:8]


def window_bounds(window: str, clock: Clock) -> tuple[datetime | None, datetime | None, bool]:
    """A named window → (since, until, upcoming) in the member's time zone."""
    day = clock.now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = day - timedelta(days=day.weekday())
    month = day.replace(day=1)
    match window:
        case "today":
            return day, day + timedelta(days=1), False
        case "yesterday":
            return day - timedelta(days=1), day, False
        case "tomorrow":
            return day + timedelta(days=1), day + timedelta(days=2), True
        case "this_week":
            return week, week + timedelta(days=7), False
        case "last_week":
            return week - timedelta(days=7), week, False
        case "next_week":
            return week + timedelta(days=7), week + timedelta(days=14), True
        case "this_month":
            return month, (month + timedelta(days=32)).replace(day=1), False
        case "last_month":
            prev = (month - timedelta(days=1)).replace(day=1)
            return prev, month, False
        case "recent":
            return clock.now - timedelta(days=14), None, False
        case "upcoming":
            return clock.now, clock.now + timedelta(days=30), True
    return None, None, False


def _listing(u: Understanding, clock: Clock) -> Listing | None:
    labels = KIND_LABELS.get(u.kind)
    if not labels:
        return None
    if u.window == "none" and not u.mine and not u.open_only and u.path != "lookup":
        return None
    since, until, upcoming = window_bounds(u.window, clock)
    return Listing(labels=labels, since=since, until=until, upcoming=upcoming, mine=u.mine, open_only=u.open_only, limit=10)


def heuristic(query: str, registry: AppRegistry, clock: Clock) -> Understanding:
    q = query.strip()
    low = q.casefold()
    if CHAT.match(q):
        return Understanding(query=q, intent="chat", path="chat")
    act = bool(ACT_VERBS.match(q))
    apps = [p.id for p in registry.packs if p.label.casefold() in low or p.id in low or p.app in low]
    kind = next(
        (
            k
            for k, words in {
                "meeting": ("meeting", "call", "transcript"),
                "task": ("task", "ticket", "issue", "todo", "to-do"),
                "email": ("email", "mail", "inbox"),
                "message": ("message", "slack", "dm"),
                "file": ("file", "doc", "document", "deck", "sheet"),
                "event": ("event", "calendar", "schedule"),
                "pull_request": ("pull request", " pr ", "prs"),
            }.items()
            if any(w in f" {low} " for w in words)
        ),
        "",
    )
    window = next(
        (
            w
            for w, words in {
                "today": ("today",),
                "yesterday": ("yesterday",),
                "tomorrow": ("tomorrow",),
                "this_week": ("this week",),
                "last_week": ("last week",),
                "next_week": ("next week",),
                "this_month": ("this month",),
                "last_month": ("last month",),
                "upcoming": ("upcoming", "next "),
                "recent": ("latest", "recent", "last "),
            }.items()
            if any(w in low for w in words)
        ),
        "none",
    )
    u = Understanding(
        query=q,
        intent="act" if act else "answer",
        path="act" if act else "lookup" if COUNT.search(q) else "deep" if DEEP.search(q) or len(q) > 400 else "fast",
        apps=apps,
        kind=kind,
        window=window,
        mine=bool(re.search(r"\b(my|mine|me|assigned to me)\b", low)),
        open_only=bool(re.search(r"\b(open|pending|not done|unfinished|todo|due)\b", low)),
        keywords=keywords(q),
        action=q if act else "",
    )
    u.listing = _listing(u, clock)
    return u


async def understand(
    query: str,
    *,
    history: list[dict[str, str]],
    clock: Clock,
    llm: LLM,
    registry: AppRegistry,
    connected: list[str],
    timeout: float,
) -> Understanding:
    fallback = heuristic(query, registry, clock)
    if fallback.path == "chat" and not history:
        return fallback
    if not llm.configured("small"):
        return fallback
    system = SYSTEM.format(apps=", ".join(connected) or "none", **clock.describe())
    try:
        data: dict[str, Any] = await llm.json(
            "small", system, {"history": history[-6:], "question": query}, max_tokens=400, timeout=timeout
        )
    except GaprioError:
        return fallback
    u = Understanding(
        query=str(data.get("query") or query)[:2000],
        intent=one_of(data.get("intent"), ("answer", "act", "answer_then_act", "chat"), fallback.intent),
        path=one_of(data.get("path"), ("fast", "lookup", "deep", "act", "chat"), fallback.path),
        apps=[a for a in data.get("apps") or [] if isinstance(a, str) and registry.get(a)],
        people=[p for p in data.get("people") or [] if isinstance(p, str)][:5],
        kind=one_of(data.get("kind"), KIND_LABELS, ""),
        window=one_of(data.get("window"), WINDOWS, "none"),
        mine=bool(data.get("mine")),
        open_only=bool(data.get("open_only")),
        keywords=[k for k in data.get("keywords") or [] if isinstance(k, str)][:6] or fallback.keywords,
        action=str(data.get("action") or "")[:500],
        by_model=True,
    )
    # Normalise app names to pack ids and keep the intent/path pair consistent
    u.apps = list(dict.fromkeys(p.id for a in u.apps if (p := registry.get(a))))
    if u.intent == "act":
        u.path = "act"
    elif u.intent == "chat":
        u.path = "chat"
    elif u.path in ("act", "chat"):
        u.path = "fast"
    u.listing = _listing(u, clock)
    return u
