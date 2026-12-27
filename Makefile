# Optional overrides for ports and passwords, shared with docker compose.
-include .env
export

.PHONY: setup up down reset check lint format typecheck test test-integration doctor load-tpch

setup:  ## Install Python and dependencies
	uv sync

up: setup  ## Build and start both databases, then verify them
	docker compose up -d --build --wait
	uv run querypilot doctor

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
	uv run querypilot doctor

SF ?= 0.1
load-tpch:  ## Generate and load TPC-H into the sandbox, e.g. make load-tpch SF=1
	uv sync --group data
	uv run querypilot load tpch --sf $(SF)
