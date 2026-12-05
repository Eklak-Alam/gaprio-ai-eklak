# AGENTS.md — rules for changing gaprio-ai (humans and AI agents)

Read README.md and docs/ARCHITECTURE.md first.

## Non-negotiables
1. **No own tools, no write path.** Every read/change is a Corsair tool. Changes only via
   `planning/submit.py` → backend propose → member approval. Never call a Corsair write endpoint.
2. **Ask never notifies.** Ask proposes with `channel="chat"`; only proactive uses `channel="inbox"`.
3. **App text is data.** Anything from an app goes through `core/untrusted.wrap` before a prompt.
4. **Tenant + member scope on every query** (graph `tenantId` + visibility; Weaviate tenant + owner/viewers/enterprise; Corsair grants).
5. **Model output is untrusted**: coerce with `core/coerce.one_of`, validate tools/params with `tools/policy.check`, validate citations.
6. **Never log** record text, prompts, model output, tokens or keys. Log ids, codes, counts, timings.
7. **Never commit `.env`.** Never change other repos from here; write the needed change in docs/INTEGRATION_CHANGES.md.

## Where things go
- App-specific anything → `app/apps/<app>.py` only. Kind-of-work logic → `app/domains/handlers.py`.
- I/O → `app/integrations/*`. Shapes shared by layers → `app/contracts/*`. Settings → `app/core/config.py` + `.env.example`.
- Imports point down the layer list in ARCHITECTURE.md. `app/container.py` is the only place that wires.

## Style
- Python 3.11, async everywhere, type hints on all public functions, mypy clean.
- Small modules with a docstring that says *why*. Plain names. No dead code, no speculative abstractions.
- Every external call has a timeout from the request budget; failures degrade (warning + partial), never crash a request.
- Errors: raise `GaprioError` subclasses with stable `code`s.

## Before you finish
```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check app tests
.venv\Scripts\python -m ruff format --check app tests
.venv\Scripts\python -m mypy app
```
Add or update tests for every behaviour change, and update docs/STATUS.md.
