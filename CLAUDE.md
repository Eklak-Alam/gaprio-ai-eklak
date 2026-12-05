# CLAUDE.md

Follow AGENTS.md (the rules) — this file only adds working notes for Claude Code sessions.

- Workspace: sibling repos in `E:\Gaprio` (gaprio-backend, gaprio-corsair, gaprio-etl, gaprio-frontend,
  gaprio-neo4j, gaprio-weaviate, old gaprio-ai). **Read them for contracts; never edit them from here.**
- Python: always the repo venv (`.venv\Scripts\python`). Tests use fakes (`tests/fakes.py`) and fakeredis; no network.
- `.env` holds real secrets: never print, read aloud, copy or commit it. Use `.env.example` for docs.
- Contracts that must not drift: `app/contracts/api.py` (backend reads it), `app/contracts/actor.py`
  (backend/Corsair field names), Corsair `events.v1` fields (`app/apps/base.py::from_event`).
- When a change needs another repo, add it to `docs/INTEGRATION_CHANGES.md` and tell the user.
- Prompts live next to the stage that uses them (search for `SYSTEM =`); OpenUI spec in `app/prompts/`.
- Run all four checks (see AGENTS.md) before saying something is done.
