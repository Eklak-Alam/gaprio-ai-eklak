"""Tool search: give the planner 3–6 relevant tool schemas, never the whole catalogue (374 tools).

Two steps (fast and cheap):
  1. score every tool by words (name, title, description) + the apps/domain in play → top ~20
  2. optionally let the small model pick the few it needs from that short list (names only)
Fewer schemas in the prompt means faster, cheaper and more accurate plans.
"""

from __future__ import annotations

import re

from app.core.errors import GaprioError
from app.integrations.llm import LLM
from app.tools.catalogue import ToolSpec

_WORD = re.compile(r"[a-z]{3,}")

PICK_SYSTEM = """Pick the tools needed for the job. Return JSON {"tools": ["name", ...]} with at most {limit}
names copied exactly from the list. Prefer read tools to look things up and the one write tool that
makes the change. Return {"tools": []} if none fit."""


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold().replace("_", " ")))


def score(tool: ToolSpec, words: set[str], apps: set[str], want_write: bool | None) -> float:
    s = 0.0
    name_words = _words(tool.name)
    s += 3.0 * len(words & name_words)
    s += 1.5 * len(words & _words(tool.title))
    s += 0.5 * len(words & _words(tool.description[:300]))
    if tool.app in apps:
        s += 4.0
    if want_write is not None and tool.is_write == want_write:
        s += 1.0
    if tool.curated:
        s += 1.0
    return s


def shortlist(
    tools: list[ToolSpec], *, text: str, apps: set[str], hint_words: tuple[str, ...] = (), want_write: bool | None = None, limit: int = 20
) -> list[ToolSpec]:
    words = _words(text) | {w for h in hint_words for w in _words(h)}
    ranked = sorted(tools, key=lambda t: -score(t, words, apps, want_write))
    return [t for t in ranked if score(t, words, apps, want_write) > 1.0][:limit]


async def pick(
    llm: LLM,
    tools: list[ToolSpec],
    *,
    job: str,
    apps: set[str],
    hint_words: tuple[str, ...] = (),
    limit: int = 6,
    timeout: float = 6.0,
) -> list[ToolSpec]:
    short = shortlist(tools, text=job, apps=apps, hint_words=hint_words)
    if len(short) <= limit or not llm.configured("small"):
        return short[:limit]
    menu = [{"name": t.name, "does": (t.title or t.description)[:140], "changes": t.is_write} for t in short]
    try:
        data = await llm.json(
            "small", PICK_SYSTEM.replace("{limit}", str(limit)), {"job": job[:1500], "tools": menu}, max_tokens=200, timeout=timeout
        )
    except GaprioError:
        return short[:limit]
    by_name = {t.name: t for t in short}
    chosen = [by_name[n] for n in data.get("tools") or [] if isinstance(n, str) and n in by_name][:limit]
    return chosen or short[:limit]
