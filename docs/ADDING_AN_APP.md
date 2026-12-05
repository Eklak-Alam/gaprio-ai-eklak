# Adding an app (platform)

Prerequisite: Corsair supports it (sync → `events.v1`, retrieval provider, tools) and ETL indexes it.
gaprio-ai needs **one file and one line**.

1. **Create `app/apps/<app>.py`** with a subclass of `AppPack` and a `PACK` instance:
   - names: `id` (gaprio-ai/backend source name), `app` (Corsair app id = tool `app`), `etl_source`
     (Neo4j/Weaviate `source`), `label`, `tool_prefixes`
   - `kinds`: Corsair event entity → `(Domain, kind)`. Pick an existing domain; the domain handler
     brings classification, planning plays and context rules for free.
   - `index_types`: ETL entity_type → Corsair retrieval resource_type
   - override as needed: `thread_of` (debounce/cooldown grouping), `is_direct`, `thread_read`
     (the Corsair read tool that fetches the whole thread), `pointer_from_search`, `index_external_id`,
     and **always** `render` (live record → title, url, citable sections with stable anchors)
   - `hints`: one or two sentences for the planner (how this app wants things done)
2. **Register it** in `app/apps/registry.py` → `PACKS`.
3. **Test it** in `tests/test_apps.py`: event parsing (domain, thread id), `render` on a realistic
   record, `thread_read` parameters matching the Corsair tool schema.
4. Update the app table in `README.md` and `docs/STATUS.md`.

A new *kind of work* (not just a new app) gets a new `Domain` value and a handler in
`app/domains/handlers.py` — rare; most apps fit the existing seven.

Checklist before merging: no app names hard-coded outside the pack; renders never raise on odd
JSON (use `text`, `mapping`, `objects`); anchors stable across reads; all checks pass.
