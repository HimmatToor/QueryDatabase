# Optional overrides for ports and passwords, shared with docker compose.
-include .env
export

.PHONY: setup up down reset check lint format typecheck test test-integration doctor load load-tpch pilot

setup:  ## Install Python and dependencies
	uv sync

up: setup  ## Build and start both databases, then verify them
	docker compose up -d --build --wait
	uv run querydatabase doctor

down:  ## Stop the databases, keeping data
	docker compose down

reset:  ## Stop the databases and delete their data
	docker compose down -v

check: lint typecheck test  ## Everything CI runs without a database

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

test:
	uv run pytest -m "not integration"

test-integration:  ## Needs `make up`
	uv run pytest -m integration

doctor:
	uv run querydatabase doctor

SF ?= 0.1
load: load-tpch  ## Load every dataset the tests and A/A test need
	uv run querydatabase load fixtures

load-tpch:  ## Generate and load TPC-H into the sandbox, e.g. make load-tpch SF=1
	uv run querydatabase load tpch --sf $(SF)

PILOT_SCHEMAS = syn_clinic syn_banking syn_commerce syn_energy syn_telemetry
pilot:  ## Label the 200-query pilot (2-3 hours; keep the Mac plugged in and idle)
	caffeinate -i sh -c 'for s in $(PILOT_SCHEMAS); do uv run querydatabase label --schema $$s --limit 30 || exit 1; done; uv run querydatabase label --schema tpch_sf1 --limit 50'
	uv run querydatabase datagen report $(PILOT_SCHEMAS) tpch_sf1
