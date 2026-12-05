# Architecture

Follows "Gaprio AI — target architecture" (Dec 2026). This file says where each part lives.

## Layers (imports only point down)

```
app/api            HTTP: routes, service-token guard, error mapping           (thin)
app/ask            Ask paths: fast · lookup · deep · act · chat, answer + citations, memory
app/proactive      worker, sources, gate, debounce, classifier, context, pipeline, limits, learning, digest
app/planning       planner (shared by Ask and Proactive) + submit (→ backend approval cards)
app/brain          understanding, finder (index + live search), fusion, live reader, files, evidence
app/tools          Corsair tool catalogue, tool search, policy (pure)
app/domains        7 domain handlers: rules, classifier guide, planner plays, context needs
app/apps           app packs: one file per app (names, events, rendering, hints)
app/integrations   backend, Corsair retrieval, LLM, Neo4j, Weaviate, embeddings (all I/O lives here)
app/contracts      pydantic shapes shared across layers (events, records, proposals, API)
app/core           config, errors, budget, clock, hashing, logging, untrusted-text wrapper, coerce
app/container.py   composition root: builds every dependency once from settings
```

## Ask

```
backend ─ POST /agent/run (service token + requester assertion)
  1 resolve actor        backend /internal/retrieval/context → verified member + app grants (≤120 s authority)
  2 understand           1 small-model call: standalone query, intent, path, apps, people, kind, window
                         (heuristic fallback if the model is down — Ask still answers)
  3 path
     fast    finder: Neo4j (people-linked + title) ‖ listing ‖ Weaviate hybrid ‖ Corsair native search per app
             → RRF fusion → read top 6 live through Corsair as the member → pick 4–8 best passages → cited answer
     lookup  pick read tools (2-step tool search) → small model picks ≤2 calls → backend /read → exact answer
             (no fitting tool → falls back to fast)
     deep    fast first, then ≤ ASK_DEEP_MAX_STEPS moves: search again | read tool | answer; then cited answer
     act     context from ALL apps (target app ≠ where the context lives) → tools (3–6 schemas) → planner
             → policy → backend /propose with channel="chat", run_id="ask:<request>" → ActionCards
             → "Here's what I'll do … Should I do this?"   (missing detail → ONE question instead)
     chat    small talk, no retrieval
  4 answer               large model, sources wrapped as untrusted; every [n] validated; renumbered
                         model failure → extractive answer listing what was found, with citations
  5 remember             last N turns in Redis per tenant/member/conversation (24 h)
```

Speed: every finder runs in parallel under its own slice of one request budget (`core/budget.py`);
a slow or failing finder contributes nothing plus a warning; coverage becomes `partial`.

## Proactive (10 stages)

| # | Stage | Where | Notes |
|---|---|---|---|
| 1 | Rule filter | Corsair `events/filter.ts` + `proactive/gate.py` + domain rules | loop guard (origin gaprio), bots, too old, from member, chatter |
| 2 | Ingest | `proactive/sources.py` | Redis consumer group, XAUTOCLAIM, idempotent by event_id |
| 3 | Debounce + group | `proactive/debounce.py` | chat waits 60 s of quiet per thread; others 0 s |
| 4 | AI classifier | `proactive/classifier.py` | ignore / notify / act, category, urgency, confidence; unsure → no |
| 5 | Router | `domains/handlers.py` | per domain: guide, plays, tool words, context needs |
| 6 | Context | `proactive/context.py` | event + burst, thread via app read tool, linked records, people, open work, recent actions/declines |
| 7 | Plan + tool search | `tools/search.py`, `planning/planner.py` | 3–6 schemas, ≤ PROACTIVE_MAX_STEPS steps, evidence ids required |
| 8 | Policy + preview | `tools/policy.py`, backend → Corsair preview | schema, grounded recipients, muted tools, bulk/irreversible never proactive |
| 9 | Approval card | `planning/submit.py` channel="inbox" | backend notifies; ≤ N cards/member/day; 1 per thread per hour |
| 10 | Execute + learn | backend/Corsair execute; `proactive/learning.py` | 3 declines in a row mute a tool for that member |

"notify" outcomes go to a digest (`GET /proactive/digest`), not a card.

## Safety rules (enforced in code)

- Writes only through propose → member approves → backend grant → Corsair runs once. gaprio-ai has no write path.
- Tools only from the member's own catalogue (connected apps). Unknown/invented tool → dropped.
- Parameters validated against the tool schema; email recipients must appear in evidence/request.
- App text is always wrapped as untrusted (`core/untrusted.py`); prompts state it can't change rules.
- Loop guard: events made by Gaprio are ignored (Corsair marks them; gate re-checks).
- Limits: cards/member/day, thread cooldown, per-tenant daily model calls, request time budget, bytes budget.
- Every Corsair live read carries the signed authorization_ref; the access receipt is verified (same tenant, member, request, grant, generation; ≤120 s).
- Logs carry ids, codes and timings only; secrets are redacted by a log filter.

## Data contracts used (other repos — read, never changed here)

- backend: `/api/v1/internal/retrieval/context`, `/api/v1/internal/actions/{tools,read,propose,:id}`, `stream:{tenant}:actions.v1`
- Corsair: `/internal/v1/retrieval/:source/{search,content}`, `stream:{tenant}:events.v1`, ToolDescriptor
- ETL graph (Neo4j labels/relations) and Weaviate collections Document, SlackMessage, Task, MeetingTranscript

## Ready for later (not built — see STATUS.md)

- `knowledge.changed.v1` from ETL: set `PROACTIVE_SOURCE=knowledge.changed.v1`; adapter in `sources.adapt_knowledge`.
- Agent-to-agent (Claude Code, Codex, Figma, Firebase agents): would plug in as another "door" next to
  `app/ask` and `app/proactive`, reusing brain, planning, tools and policy. Nothing in the lower layers assumes a human chat.
