# ServeWell IT Support Agent Suite: proof of concept

This is a working proof of concept for one support workflow: a restaurant's receipt printer that is not working. A store manager raises a ticket, the assistant completes it (and asks a multiple-choice question when a fact is missing), finds the right runbook, guides the store through steps taken only from that runbook, offers one pre-approved fix that runs only after the store manager says yes, and hands the ticket to L1 with a checked note. L1 owns every ticket, and only an L1 person escalates to L2.

It runs on a laptop with Docker, on the synthetic data pack of the phData challenge. It is not a support platform. Every other ticket type runs through the same flow as a draft for L1, with no automation and no claims.

Built with FastAPI, LangGraph, Postgres with pgvector, React with Meta's Astryx design system, and the Claude API (Claude Opus 5.5 for the agent and judge steps, Claude Haiku 5.5 for reading a typed answer).

## What you need

1. Docker with Compose, `make` and Python 3 on your machine.
2. The data pack zip from the challenge. It is not included in this repository.
3. An Anthropic API key. Without it everything starts and the tests pass, but no model call can run.
4. About 3 GB of disk and a network connection for the first setup, which downloads the local embedding model.
5. For `make test` and `make lint` only: uv (https://docs.astral.sh/uv/) and Node.js 22, because the tests and linters run on your machine against the database container.

## Setup in three commands

```bash
cp .env.example .env
```

Open `.env` and set two values: `ANTHROPIC_API_KEY`, and `DATA_PACK_ZIP` with the path to the data pack zip (the default expects `phdata-ml-pc-india-7e93e7a8beac.zip` next to this folder).

```bash
make setup
```

This unpacks the data pack, builds the images, downloads the embedding model, creates the tables, loads the data and builds the search index.

```bash
make up
```

This starts the database, the backend and the frontend, applies any new database migration, and waits until all three are healthy. Then open http://localhost:8080. The API docs are at http://localhost:8000/docs.

The app opens on a landing page. The Role dropdown in the top bar switches between store manager, L1 support, L2 engineer and reviewer, and the Store dropdown next to it picks another store. The role switcher stands in for real sign-in; the API checks the role and the store on every request.

`make check-env` says what is set up and what is missing, without printing secrets. `make down` stops everything and keeps the database. `make help` lists every command.

## Trying the main flow

To follow one printer ticket from start to end:

1. Run `make demo-reset`.
2. On the landing page, press Raise a ticket. It opens the store manager's page for store `SW-0048`.
3. From Start from a sample ticket, pick `INC-00316` and send it unchanged.
4. Answer the self-test step, approve the fix, and say the test print came out.
5. Switch the role to L1 support and confirm the closure.

Run `make demo-reset` again before each new run. It also closes every ticket raised while testing and keeps it out of the stores' history, so earlier runs do not count as repeat reports of the same problem.

To see what happens when the model is down, open the Review page as reviewer, go to the Stats tab and turn the assistant off. Raise a ticket: the store sees the retry notice and then a plain not-working screen, and L1 sees a banner and the ticket in the assistant unavailable group. Turn it on again afterwards.

To run without a network connection, record a run first. Set `LLM_MODE=record` in `.env`, restart the backend (`docker compose up -d --force-recreate backend`), run `make demo-reset` and the flow above once, then set `LLM_MODE=replay` and restart the backend again. Replay serves the saved answers from `data/recordings` with no network call, and the store page shows a badge that says it is a replay. It matches the whole request, so it works only on the recorded path with the same answers.

## Feeding in new tickets

1. One ticket in the browser: as store manager, fill in the form on the Store page, or pick a sample ticket from Start from a sample ticket at the top to fill it. Nothing runs until you press Send to support. Six of the samples are ours, written in plain words the way a store manager would type them, with no device, priority or category (`data/seeds/plain_sample_tickets.json`, listed first as "In plain words"); they have no answer key and are never scored. A sample sent unchanged runs that sample ticket, with its priority, category and time opened from the data pack; change any field and it goes in as a new ticket.
2. One ticket in one pass: as reviewer, open Review, Test a ticket, and paste a ticket JSON in the data pack's format or type a title and a description. The result shows the decision, the routing and the questions the agent would have asked.
3. A folder of tickets: put the JSON files in a folder under `data/` and run `make run-tickets DIR=data/<folder>`. Add `LABELS=data/<file>.json` with labels in the answer key's format to get the scorecard measures. It prints the expected cost first and refuses to start if that would pass the spending cap. Each ticket is imported as a new ticket, so the samples never change.

## Tests, scorecard and stats

```bash
make test
```

All tests run on scripted model responses and cost nothing. They need the database container, so run them after `make setup`. `make lint` runs ruff, mypy, ESLint, Prettier and the TypeScript check.

`make scorecard SET=dev` (or `heldout`, `trick`, `pos_offline_first`, `pos_offline_rest`) scores a set in one pass with the ticket history hidden; add `HISTORY=shown` to show it. `make judge-test` and `make repeat-test` run the two extra checks. `make retrieval-check` is a free check of the search alone. Every scoring run shows on the Review page and writes its results to `docs/evaluation-results.md`. On a fresh setup the Review page has no scores until you run one.

`make stats` writes the numbers for one ticket and the comparison with the manual process to `docs/value-estimate.md`. The comparison's figures live in `backend/configs/value_assumptions.yaml`; they are our placeholders, each marked, and change with no code change.

## Money

Every model call is recorded with its tokens and cost. `MAX_SPEND_USD` in `.env` caps the total; the gateway refuses a call whose worst case would pass it, and `MAX_RUN_COST_USD` stops one run that costs too much. The cap counts everything spent in this database, so it starts at zero on a fresh setup. `.env.example` sets it to 40 US dollars; change it to suit you. The Stats tab shows how much is left. In our measurements a one-pass run averaged 39 cents on the development set and 49 cents on the held-out set, with single tickets up to 90 cents, and a full run in the browser with the closing pass cost 43 to 80 cents.

## What is real and what is simulated

| Part | In the POC | In production |
| --- | --- | --- |
| Workflow, agents, checks, guided steps, scorecard | Real | Same |
| Model calls | Real (Claude API) | Same, through the client's cloud |
| Knowledge search and IT data | Real code over local Postgres | The phData platform's blocks |
| Ticketing system | Simulated by local tables and an API (`/platform` routes) | The client's hosted system |
| Device status | Simulated, for the demo printer only, marked Simulated | Telemetry from the platform |
| Print service restart | Simulated endpoint, marked Simulated | A pre-approved automation |
| IT's approval of the automation | One sample policy record | A policy register |
| Sign-in and roles | A role switcher | Entra ID or similar |
| Figures for the manual process | Placeholders in a settings file, marked as placeholders | ServeWell's own figures |

## How it works

The browser talks only to the API. The API talks only to the workflow engine and to read-only views of the database. The engine reaches knowledge, data and actions only through one interface, `PlatformClient`, which stands in for the phData Intelligence Platform. Swapping the stand-in for the real platform means writing another implementation of that interface; the engine does not change. Model calls go only through one gateway.

1. Frontend (`frontend/src`): React pages for the store manager, L1, L2 and the reviewer. It sends the role and store in headers and reads server-sent events for the timeline.
2. API (`backend/src/agent_suite/api`): FastAPI routes under `/api/v1`. `api/deps.py` checks the role and store-level access on every request.
3. Workflow engine (`backend/src/agent_suite/engine`): the LangGraph graph, its nodes, the runner that starts and resumes runs, the guardrails and the tool permission map.
4. Services (`backend/src/agent_suite/services`): the model gateway with the spending caps and record and replay, prompts, costs, audit and governance.
5. Platform stand-in (`backend/src/agent_suite/services/platform`): `PlatformClient` and its local implementation over Postgres, also exposed as REST routes under `/platform`.
6. Database (`db`, with the SQLAlchemy models and Alembic migrations in `backend`): Postgres 16 with pgvector. LangGraph's checkpoints live in the same database.
7. Settings (`backend/configs`): `steps.yaml` sets the model, prompt version, limits and thresholds for each step, and the prompts live in `prompts/<step>/<version>.md`. Changing them needs no code change.

One ticket moves through the workflow like this. The paths are under `backend/src/agent_suite/engine`.

1. Receive: `nodes/receive.py` loads the ticket and notes what the model will not see. Every prompt is built from `views.py`, which keeps only the fields a model may see and masks phone numbers and email addresses.
2. Lookups: `nodes/lookups.py` runs the standard lookups as code through the tool gateway (`tools/registry.py`), which checks the permission map and records every call: the store, the asset and its check, the store's devices, the SLA, earlier tickets, known issues, the simulated device status and the priority.
3. Understand: `nodes/understand_turn.py` makes the model call that completes the ticket record. When a fact is missing, a question for the store manager pauses the run (`nodes/ask.py`) and resumes with the answer. The model only names the missing facts; code writes every question and its choices (`guardrails/question_check.py`), so no model text reaches a question screen. `guardrails/record_check.py` checks the four facts of the escalation SOP.
4. Diagnose: `nodes/diagnose.py` runs a keyword and vector search merged by reciprocal rank fusion, checks error codes against the knowledge base, and lets the agent read the runbook in full before it returns the diagnosis as structured output.
5. Decide and validate: `nodes/decide.py` applies ten fixed rules that can only make the move more careful. `guardrails/plan_validator.py` checks that every plan line quotes the runbook under the right heading, that store screens cite only store sections, that every path ends and that the store sees at most six screens.
6. Write and Check: `nodes/write.py` drafts the store reply, the L1 note and the handoff at once, and code fills the handoff's four fields (`handoff.py`). `nodes/check.py` runs the code checks in `guardrails/grounding.py`, then one judge call with the ticket, the record, the decision, the plan, the drafts and the whole runbook. A rejection sends the run back to Diagnose once.
7. Act and guided steps: `nodes/act.py` posts the checked first reply, and `nodes/guided.py` shows the store one screen at a time. Before the fix it checks the policy and the device status again and asks for approval. After a yes it runs the simulated restart with an idempotency key, reads the status again and asks whether the test print came out.
8. Handover: `nodes/handover.py` writes and checks the closing texts, puts the ticket in L1's queue and posts the checked summary to the store. `nodes/l1.py` waits for L1, and L1's Confirm the closure ends the run.

Each node is wrapped by `nodes/base.py`, which records the step with its time, tokens and cost, publishes it on the event stream, and turns any failure into the failure path (`nodes/failure.py`). Every model call, tool call and screen is stored, and the checkpoint after each node lets a paused run survive a restart.

## Known limits

1. Only receipt printer tickets are tested. Other types run as drafts for L1 and nothing is claimed for them.
2. The sets are small (17 development and 17 held-out tickets), so every score has a wide range.
3. The agent tends to escalate less than the answer key. Some of the key's escalations rest on L1 work recorded only in the ticket history, which the agent does not see.
4. The comparison with the manual process uses placeholder figures. With them the value per 1,000 tickets comes out negative unless downtime is counted, because the model cost is charged on every ticket. It is an illustration, not an estimate.
5. The solution design sends a change of path through L1 in the first pilot stage; the POC applies it directly, once per run.

## What production would add

1. Tenants: every table would carry a tenant id, the API would take it from the sign-in token, and the settings, prompts and policies would be looked up per tenant.
2. A queue: runs now execute in the backend process, at most four at a time. In production the API would put a run on a queue and workers would execute the graph; the Postgres checkpoints already let any worker resume any run.
3. A config store: settings now come from `backend/configs` and the environment, with a hash in every run's version stamp. A config service would hold the same values with versions and approvals.
4. Sign-in: the role switcher would become Entra ID or similar with role-based access; `api/deps.py` already checks the role and the store on every request.
5. Cloud hosting: the three containers would run as managed services (for example Azure Container Apps with Postgres Flexible Server and Key Vault for the model key), with the model reached through the client's cloud.
