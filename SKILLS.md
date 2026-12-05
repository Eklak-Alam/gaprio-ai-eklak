# SKILLS.md — recipes for common changes

## Add an app
docs/ADDING_AN_APP.md. One pack file + one registry line + tests.

## Teach proactive a new kind of action for an app
1. Make sure the Corsair tool exists and is in the member's catalogue (`GET /api/v1/internal/actions/tools`).
2. Add words for it to the domain's `tool_words` and a phrase to its `plays` (`app/domains/handlers.py`).
3. If the app needs a rule ("reply in thread", "transitions only"), put it in the pack's `hints`.
4. Test: `tests/test_proactive.py` style — scripted model, assert the proposed tool/parameters.

## Make proactive quieter / louder
Settings, no code: `PROACTIVE_MIN_CONFIDENCE`, `PROACTIVE_CARDS_PER_MEMBER_DAY`,
`PROACTIVE_THREAD_COOLDOWN_MINUTES`, `PROACTIVE_CHAT_DEBOUNCE_SECONDS`. Per-domain rules: `rule()` in handlers.
Check the effect in `GET /api/v1/proactive/stats`.

## Add an Ask path
Add the path name to `AskPath` (contracts/api.py), teach `understanding.py` when to choose it,
implement `_<path>` in `ask/service.py` returning `AgentRunResponse`, add a test in `tests/test_ask.py`.

## Change a prompt
Prompts are `SYSTEM` strings beside their stage. Keep: the untrusted-data RULE, JSON-only output,
the member's clock. Add a test with a scripted model for any new field you parse, and coerce it with `one_of`.

## Switch model provider
`.env`: `MODEL_SMALL` / `MODEL_LARGE` (LiteLLM names, e.g. `anthropic/claude-sonnet-5-5`) + that provider's key.

## Debug "why didn't proactive make a card?"
`GET /api/v1/proactive/stats?tenant_id=…` shows outcome:reason counts (gate reason, classifier
category, cooldown, budget, policy drop). Worker logs `event <id> app/kind → outcome (reason)`.
