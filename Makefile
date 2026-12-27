.PHONY: help setup up down db migrate ingest format lint types test eval-fast eval-smoke eval label judge-check audit audit-final secrets deps-audit check

help:            ## Show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:[^#]*## /\t/' | expand -t 16

setup:           ## Install the exact locked dependencies
	uv sync --locked

up:              ## Start the full system
	docker compose up --build --wait

down:            ## Stop it (data is kept)
	docker compose down

db:              ## Start only the database
	docker compose up --wait db

migrate: db      ## Bring the local database up to date
	uv run alembic upgrade head

ingest: migrate  ## Load the reports into the database, and refresh the cached vectors
	uv run python -m censei.ingest.load --rebuild

format:          ## Format and auto-fix
	uv run ruff format .
	uv run ruff check --fix .

lint:            ## Formatting and lint checks
	uv run ruff format --check .
	uv run ruff check .

types:           ## Type checks
	uv run mypy

test:            ## All tests (database tests need Docker)
	uv run pytest

eval-fast: migrate  ## Check ingestion and search against the golden set (free, no LLM)
	uv run python -m censei.ingest.load
	uv run python -m evals.fast

eval-smoke: migrate  ## Ask 8 golden questions for real (about a cent on Haiku)
	docker compose up --build --wait sandbox
	uv run python -m censei.ingest.load
	uv run python -m evals.live --smoke --name smoke

eval: migrate    ## Ask every golden question 3 times for real. Stops at MAX_USD
	docker compose up --build --wait sandbox
	uv run python -m censei.ingest.load
	uv run python -m evals.live --repeats 3 --name full

label:           ## Label the claims that have no label yet, to test the LLM judge
	PYTHONPATH=. uv run streamlit run evals/judge/label.py --server.port 8502

judge-check:     ## Compare the LLM judge with the labels
	uv run python -m evals.judge.judge --check

audit:           ## Run all tests, then check docs/REQUIREMENTS.md against its proof
	uv run python -m scripts.audit

audit-final:     ## Same, but fail if any requirement is still open
	uv run python -m scripts.audit --final

secrets:         ## Scan git history for keys
	docker run --rm -v "$(CURDIR):/repo:ro" zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f git --redact --no-banner /repo

deps-audit:      ## Check dependencies for known vulnerabilities
	uv audit --locked --preview-features audit-command --ignore-until-fixed GHSA-rr9w-vmjp-9cg9

check: lint types audit  ## Everything CI checks, except the scans
