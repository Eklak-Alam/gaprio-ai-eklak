# Status — 2026-12-04

## Done
- Base: settings, errors with stable codes, request budget, member clock, untrusted-text wrapping, secret-redacting logs.
- Integrations: backend (identity, tools, read, propose), Corsair live retrieval with receipt checks, LLM wrapper (JSON-only, timeouts, retry, per-tenant daily budget), Neo4j graph reads, Weaviate hybrid search, TEI embeddings.
- 10 app packs: Slack, Gmail, GitHub, Asana, Jira, Linear, Google Calendar, Google Drive, Zoom, Fireflies.
- 7 domain handlers: conversation, email, task, meeting, document, calendar, code.
- Brain: understanding (model + heuristic fallback), parallel finder (graph, listing, vectors, native search), RRF fusion, live reader (+ PDF/Word/text extraction), passage selection (embeddings or lexical).
- Ask: fast, lookup (Corsair read tools), deep (bounded loop), act (draft → "Should I do this?" with ActionCards, channel=chat), chat; citation validation; extractive fallback; conversation memory.
- Proactive: stream reader (consumer groups, XAUTOCLAIM), gate, debounce, classifier (3 outcomes), context builder, planner, policy, inbox cards, limits, learning (decline muting), digest, stats, worker process.
- API, tests (45), ruff, mypy clean.

## Verified
- Unit/integration tests with fakes: app parsing/rendering, policy, planner, Ask paths (fast, lookup, act, refused preview, model down), proactive pipeline (propose, cooldown, notify→digest, unsure→no, AI budget), stream reader + debounce on fakeredis, API auth/validation.
- The service boots with the real `.env`; `/health`, `/health/ready`, `/apps` respond.

## Not verified yet (needs the stack running)
- End-to-end against live backend + Corsair + Neo4j + Weaviate + DeepSeek (Redis was not running locally at build time).
- Exact Corsair search record shapes for every app (packs read them defensively; GitHub `locator`, Slack search `channel` fields are best guesses from the providers).
- Prompt quality on real data (classifier precision, planner parameter accuracy) — tune with `/proactive/stats`.

## Known gaps
- In-chat Approve/Reject needs backend + frontend changes: docs/INTEGRATION_CHANGES.md.
- Proactive uses DEFAULT_TIMEZONE (events carry no member zone).
- Proactive context can't live-read records (no requester assertion); it uses app read tools + index.
- Gmail/Asana/Drive have no single "get thread" read tool in Corsair yet; context uses the event text.

## Future
- ETL `knowledge.changed.v1` as the proactive source (adapter ready).
- Agent-to-agent door (Claude Code, Codex, Figma, Firebase agents) reusing brain/planning/tools/policy.
- Streaming Ask answers (SSE token stream) once the backend relays it.
- A learned reranker; per-member classifier calibration from approvals/declines.
