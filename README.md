# Gaprio AI

One brain, two doors:

- **Ask** — a member asks in chat. Gaprio finds the right records across their connected apps, reads them live as the member, and answers with citations. If they ask for a change ("create a Jira ticket for this"), Gaprio drafts it and asks **"Should I do this?"** with Approve / Reject in the same chat. No notification.
- **Proactive** — something happens in an app (a Slack request, an email, an assigned task, meeting action items). Gaprio decides whether the member needs to act and, if so, drafts the change as an **approval card** (notification + Actions page).

Gaprio AI never defines its own tools and never changes anything by itself. Every read and every change is a **Corsair tool**, run as the member, and every change runs only after the member approves it (the backend signs a 5-minute grant; Corsair runs the step once).

```
                 ┌──────────── gaprio-backend (auth, approvals, notifications) ────────────┐
   frontend ──►  │  POST /api/v1/agent/run  ──►  gaprio-ai (this repo)                      │
                 └──────────────────────────────────▲──────────────┬──────────────────────┘
                                                     │              │ tools / read / propose
   Corsair events.v1 ──► Redis stream ──► proactive worker          ▼
                                                     │        gaprio-corsair (Slack, Gmail, Jira, …)
   gaprio-etl ──► Neo4j (graph) + Weaviate (vectors) ┘  index to find, live to read
```

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
copy .env.example .env   # then fill in SERVICE_TOKEN and DEEPSEEK_API_KEY
.venv\Scripts\uvicorn app.main:app --port 8001          # Ask API
.venv\Scripts\python -m app.proactive                   # proactive worker (PROACTIVE_ENABLED=true)
```

Checks (all must pass before a change lands):

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check app tests
.venv\Scripts\python -m ruff format --check app tests
.venv\Scripts\python -m mypy app
```

## API

All routes except `/health` need header `X-Service-Token` (only gaprio-backend calls us).

| Route | What |
|---|---|
| `GET /api/v1/health` | liveness (no dependency calls) |
| `GET /api/v1/health/ready` | Redis / model / index status |
| `POST /api/v1/agent/run` | Ask. Body `{tenant_id, user_id, conversation_id?, query, timezone?}`, header `X-Requester-Assertion`. Returns `message, citations, coverage, warnings, ui, execution_time_ms` (unchanged contract) plus `intent, path, actions[], needs_confirmation[], question` |
| `GET /api/v1/apps` | supported app packs |
| `GET /api/v1/proactive/stats?tenant_id=` | today's proactive outcomes |
| `GET /api/v1/proactive/digest?tenant_id=&user_id=` | "worth knowing" items that got no card |

Errors: `{"detail": "<code>", "message": "...", "retryable": bool}` with 401 (service token), 403 (member not verified), 422, 429, 502 (`invalid_citation` → the backend retries once), 503, 504.

## Supported apps

| App | Ask (find + read live) | Proactive events | Thread read for context | Typical actions (Corsair tools) |
|---|---|---|---|---|
| Slack | ✓ | messages | `slack_get_thread` | reply in thread, react |
| Gmail | ✓ | threads | (event text) | draft reply → member sends |
| GitHub | ✓ | issues, PRs, comments, reviews | `github_get_issue` | comment, create/update issue |
| Asana | ✓ | tasks, comments | (event text) | create/update task, comment |
| Jira | ✓ | issues, comments | `jira_get_issue` | comment, transition, assign, create |
| Linear | ✓ | issues, comments | `linear_get_issue` | comment, update, create |
| Google Calendar | ✓ | events (invites, cancellations) | `calendar_list_events` | propose a time, create/update event |
| Google Drive | ✓ (PDF/Word/text) | comments | (event text) | share, create doc |
| Zoom | ✓ | meetings, action items | `zoom_get_meeting` | create/update meeting |
| Fireflies | ✓ | meetings, action items | `fireflies_get_meeting` | (read-only → tasks in your task app) |

Adding an app: see [docs/ADDING_AN_APP.md](docs/ADDING_AN_APP.md) — one file plus one registry line.

## Documents

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — how Ask and Proactive work, stage by stage, and why
- [docs/INTEGRATION_CHANGES.md](docs/INTEGRATION_CHANGES.md) — what backend/frontend must add for in-chat approval (not done: other repos untouched)
- [docs/ADDING_AN_APP.md](docs/ADDING_AN_APP.md) — new platform checklist
- [docs/STATUS.md](docs/STATUS.md) — what is done, verified, not verified, known gaps, future work
- [AGENTS.md](AGENTS.md) — rules for anyone (human or AI) changing this code · [CLAUDE.md](CLAUDE.md) · [SKILLS.md](SKILLS.md)
