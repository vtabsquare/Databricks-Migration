# Migration AI Studio 3.0.0 — Interactive AI Agent (Migration Co-Pilot)

The Stage 3 "Save & Run Full Autopilot" button is replaced by a conversational agent that starts on the Projects page and guides the user through Stages 1 to 9. The manual pages still work without it.

## Using it
1. Open **Projects** and click **Start AI Agent**.
2. Answer its questions with the cards or in your own words. It asks only for a project, a Databricks connection, a source and a database. It does the rest itself and moves the page behind the panel as it works.
3. Type at any time, also while it is working: `Only migrate customers and orders`, `Skip temp tables`, `Use catalog sales_dev`, `Go back and change source`, `Stop`, `Where are we?`. A change that rebuilds something is applied after you confirm it, as soon as the current step finishes.
4. Minimize the panel to a pill, or reload the browser. The conversation continues where it was.

| Stage | What the agent does |
|---|---|
| 1 Projects | Creates or selects the project |
| 2 Environment Setup | Trial account, your own credentials, or a new account; finds a free `<prefix>_dev` catalog and provisions Bronze, Silver and Gold |
| 3 Sources | Local and private sources: downloads the paired agent bundle, waits for it to come online, lists databases. Cloud sources: asks for credentials or detects them on this computer after you agree. Runs the 4 readiness checks |
| 4–7 | Discovers the schema, plans Bronze/Silver/Gold, generates SQL, validates it and approves DEV objects |
| 8 Deployments | Loads Bronze, deploys Silver/Gold, retries known SQL problems, compares row counts |
| 9 Lifecycle | Summary, then hands over to the TEST/UAT review page |

## Guardrails
- DEV only. The agent cannot approve or deploy TEST, UAT or PROD, and cannot drop or truncate. Such requests are refused before they reach the language model.
- Existing DEV data is replaced only when the user clicks **Replace DEV data & Retry** on the card that explains it. Typing is not enough.
- Passwords, tokens and key files go from the form to encrypted storage. They are not written to the conversation, the model prompt or browser storage. Secrets typed into the chat are hidden before the message is stored.
- The language model can choose only from a fixed list of tools, and every change it proposes needs confirmation. Without a configured model the agent uses built-in rules for the same commands.
- Starting the agent needs the ADMIN role, like the Databricks and Autopilot routes. Conversations are private to the user who started them.

## Setup
- `DATABRICKS_ENVIRONMENT_PROVISIONING_ENABLED=true` is required for Stage 2. The default in `.env.example` is `false`; the agent explains this if it is off.
- Optional model: the existing `LLM_PROVIDER` settings (Gemini or Ollama).
- New table `agent_session` is created at startup. Where the database role may not create tables, run `backend/migrations/0013_agent_session.sql`.
- `backend/app/bin/migration-agent.exe` must be on the server for the bundle download. It is unchanged from 2.5.0 remediation 1.

## API
| Route | Purpose |
|---|---|
| `POST /api/agent/sessions/start` | Start, or resume the open conversation |
| `GET /api/agent/sessions/{id}?since={version}` | Current state; short reply when nothing changed |
| `POST /api/agent/sessions/{id}/respond` | `{card_id, answer}`, `{message}` or `{stop: true}` |
| `POST /api/agent/sessions/{id}/backtrack` | `PROJECT`, `ENVIRONMENT`, `SOURCE` or `DISCOVERY` |
| `GET /api/projects/{id}/agent/latest` | The user's latest conversation in a project |
| `GET /api/projects/{id}/agent/download-bundle` | ZIP with the agent, its pairing key and a launcher. Each download cancels the previous key |

## Code map
- `backend/app/services/agent_copilot.py` conversation, stages, cards; `agent_brain.py` language, tools, redaction, refusals; `agent_advisor.py` error explanations; `backend/app/api/agent.py` routes
- `backend/app/services/autopilot.py` the Stage 4–9 engine, now pausable and filterable
- `frontend/src/AgentCoPilotDrawer.tsx`, `agent-copilot.css`
- Tests: `backend/tests/test_agent_copilot.py`, `frontend/tests/agent-copilot-contract.mjs`

## Also fixed
DEV objects that could not be traced to the source were reported as pruned but stayed in the plan. They, and everything built on them, are now left out and listed in the summary.

## Removed
`AutopilotDrawer.tsx`, the `autopilot-start` and `autopilot-reopen` buttons, and `autopilot-contract.mjs`. The `/autopilot` API routes remain.
