# Changes other repos need (NOT made — they were off-limits for this work)

gaprio-ai already does its half. These are the exact changes in the other repos that turn it on.

## 1. In-chat approval for Ask (no notification)

**Today:** `POST /internal/actions/propose` always (a) publishes to `gaprio:actions:{userId}` (live
notification) and (b) adds to `stream:{tenant}:actions.v1`. The chat SSE relays only `message`,
`citations`, `ui`. So Ask's drafts would show up as notifications, and the chat couldn't show
Approve / Reject.

**What gaprio-ai sends now:** `channel: "chat"` and `run_id: "ask:<request_id>"` on propose; the Ask
response carries `actions: ActionCard[]` (`action_id, step_id, tool, app, summary, reason, parameters,
targets, risk, reversible, status, channel, error`) and `needs_confirmation[]`.

### gaprio-backend
1. `actions.validation.js` (propose schema): accept `channel: z.enum(["inbox","chat"]).default("inbox")`
   (today zod strips unknown keys, so it's silently ignored — safe to deploy in any order).
2. Store it on the ProposedAction (`channel` column, default `inbox`; Prisma migration).
3. `actions.service.js` `announce('proposed', …)`: when `channel === "chat"`, **skip** the
   `redis.publish('gaprio:actions:{userId}')` notification. Keep the `actions.v1` stream entry
   (learning needs it). Approve/reject/execute stay exactly as they are.
4. `assistant/gaprioAi.client.js` + the chat SSE: relay `result.actions` and
   `result.needs_confirmation` (e.g. an `event: actions` SSE frame) and save them on the assistant
   message in the conversation history.
5. Actions list endpoint: optionally hide `channel=chat` actions from the inbox (or show them under "From chat").

### gaprio-frontend
1. Render `actions` under the assistant message: summary, target, risk badge, a collapsible
   parameter view, and **Approve / Reject** (and **Edit** → re-propose with edited parameters).
2. Approve/Reject call the existing backend endpoints with `action_id` (same as the Actions page).
3. `needs_confirmation` non-empty → the Approve button asks a second time ("This touches 12 items").
4. After approve, show the live status (`gaprio:actions:{userId}` events or polling `GET /actions/:id`).

Until these ship, set `ASK_ACTIONS_CHANNEL=inbox` if you want Ask drafts to appear in the Actions page.

## 2. Proactive digest (optional)
Backend: proxy `GET /api/v1/proactive/digest?tenant_id&user_id` for the signed-in member; frontend:
a quiet "Worth knowing" list. Without it, "notify" outcomes are only counted in stats.

## 3. Member time zone for proactive (optional)
Proactive uses `DEFAULT_TIMEZONE` because events carry no member zone. Corsair (or ETL) adding
`member_timezone` to each event field list makes "today/tomorrow" exact per member; the reader
would map it into `Clock.for_member` (one line in `pipeline.py`).

## 4. ETL `knowledge.changed.v1` (target design)
When ETL publishes after its graph write, set `PROACTIVE_SOURCE=knowledge.changed.v1`. Field mapping
lives in `app/proactive/sources.py::adapt_knowledge`.
