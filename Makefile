# ServeWell IT Support Agent Suite - proof of concept.
# Run `make help` for the list of targets.

SHELL := /bin/bash
COMPOSE := docker compose
EXEC := $(COMPOSE) exec -T backend
RUN := $(COMPOSE) run --rm backend
BACKEND := cd backend &&
FRONTEND := cd frontend &&

.PHONY: help setup up down logs check-env test test-backend test-frontend lint index retrieval-check \
	scorecard run-tickets judge-test repeat-test stats demo-reset

help:
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

setup: ## Unpack the data pack, build images, download the embedding model, migrate, load and index
	@test -f .env || { cp .env.example .env; echo "Created .env from .env.example. Add ANTHROPIC_API_KEY to it."; }
	@python3 -I scripts/unpack_pack.py "$$(grep -E '^DATA_PACK_ZIP=' .env | cut -d= -f2- | tr -d '"')" data/pack
	$(COMPOSE) build
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --rm -e HF_HUB_OFFLINE=0 backend python scripts/download_model.py
	$(RUN) alembic upgrade head
	$(RUN) python scripts/load_data.py
	$(RUN) python scripts/build_index.py
	@echo "Setup done. Run make up."

up: ## Start the database, backend and frontend, with any new migration applied, and wait until all are healthy
	$(COMPOSE) build
	$(COMPOSE) up -d --wait db
	$(RUN) alembic upgrade head
	$(COMPOSE) up -d --wait
	@echo "Open http://localhost:$${FRONTEND_PORT:-8080}  (API docs: http://localhost:$${BACKEND_PORT:-8000}/docs)"

down: ## Stop everything (the database volume is kept)
	$(COMPOSE) down

logs: ## Follow the backend log
	$(COMPOSE) logs -f backend

check-env: ## Say what is set up and what is missing, without printing secrets
	$(EXEC) python scripts/check_env.py

test: test-backend test-frontend ## Run all tests (no paid model calls)

test-backend:
	$(BACKEND) uv run pytest -q

test-frontend:
	$(FRONTEND) { test -d node_modules || npm ci --no-audit --no-fund; } && npm test

lint: ## Lint and type-check backend and frontend
	$(BACKEND) uv run ruff check . && uv run ruff format --check . && uv run mypy
	$(FRONTEND) { test -d node_modules || npm ci --no-audit --no-fund; } && npm run lint && npm run typecheck

index: ## Re-read data/pack/kb and data/kb_extra and index new or changed files
	$(EXEC) python scripts/build_index.py

retrieval-check: ## Free check: how often a relevant runbook is the top result for each labelled ticket
	$(EXEC) python scripts/run_scorecard.py --retrieval-only

scorecard: ## Score a ticket set in one-pass mode. SET=dev|heldout|trick|pos_offline_first|pos_offline_rest HISTORY=hidden|shown
	$(EXEC) python scripts/run_scorecard.py --set $(or $(SET),dev) $(if $(filter shown,$(HISTORY)),--history,)

run-tickets: ## Run every ticket JSON in a folder in one-pass mode. DIR=<folder> [LABELS=<file>]
	@test -n "$(DIR)" || { echo "Usage: make run-tickets DIR=<folder> [LABELS=<file>]"; exit 1; }
	$(EXEC) python scripts/run_tickets.py "$(DIR)" $(if $(LABELS),--labels "$(LABELS)",)

judge-test: ## Run Check on the planted-error cases in tests/fixtures/judge_cases.json
	$(EXEC) python scripts/run_judge_test.py

repeat-test: ## Run 5 development tickets three times each and compare the answers
	$(EXEC) python scripts/run_repeat_test.py

stats: ## Write the numbers for one ticket and the comparison with the manual process
	$(EXEC) python scripts/write_stats.py

demo-reset: ## Reset the demo device status and reopen the demo's sample tickets (runs and spend are kept)
	$(EXEC) python scripts/reset_demo.py
