# Optional overrides for ports and passwords, shared with docker compose.
-include .env
export

.PHONY: setup up down reset check lint format typecheck test test-integration doctor load load-tpch pilot dataset eval eval-full web-data web-install web-dev web-build web-test serve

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

# Splits from data/splits.manifest.json. Labels validation and train first, test last.
VALIDATION_SCHEMAS = syn_hotel syn_hr syn_insurance
TRAIN_SCHEMAS = syn_airline syn_banking syn_billing syn_clinic syn_commerce syn_crm \
	syn_education syn_energy syn_inventory syn_library syn_manufacturing syn_real_estate \
	syn_restaurant syn_social syn_sports syn_streaming syn_telemetry syn_ticketing
TEST_SCHEMAS = syn_agriculture syn_logistics syn_recruiting
dataset:  ## Label the full dataset (~25 h over several nights; resumable, rerun to continue)
	caffeinate -i sh -c 'for s in $(VALIDATION_SCHEMAS) $(TRAIN_SCHEMAS) $(TEST_SCHEMAS); do uv run querydatabase label --schema $$s --limit 165 || exit 1; done; uv run querydatabase label --schema tpch_sf1 --limit 300 && uv run querydatabase label --schema job && uv run querydatabase label --schema stackexchange --limit 150'
	uv run querydatabase datagen report $(VALIDATION_SCHEMAS) $(TRAIN_SCHEMAS) tpch_sf1 --out results/phase3/dataset_report.json

eval:  ## Validation report from cached labels, Dexter output and extra measurements (minutes)
	uv run querydatabase eval --split validation

eval-full:  ## Also run Dexter and measure unmeasured picks (1-3 h; machine idle, plugged in)
	caffeinate -i uv run querydatabase eval --split validation --dexter --measure-missing

web-data:  ## Re-export the site's JSON and TypeScript types (needs the sandbox for HypoPG)
	uv run querydatabase export web
	uv run querydatabase export schema
	cd web && npm run types

web-install:  ## Install the web app's pinned dependencies and the test browser
	cd web && npm ci && npx playwright install chromium

web-dev:  ## Site dev server on http://localhost:5173 (precomputed data; set VITE_API_URL for the API)
	cd web && npm run dev

web-build:  ## Typecheck and build the static site into web/dist
	cd web && npm run build

web-test:  ## Build the site and run its Playwright tests (no API, desktop and phone)
	cd web && npm test

serve:  ## API in local mode on http://127.0.0.1:8000, allowing the dev site's origin
	QD_MODE=local QD_CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173 uv run querydatabase serve
