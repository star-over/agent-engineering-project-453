ARGS ?=
.PHONY: install setup start test lint format run ingest
install:
	uv sync --frozen
setup: install
start:
	uv run --frozen python -m incident_agent.acceptance
test:
	uv run --frozen pytest
lint:
	uv run --frozen ruff check .
	uv run --frozen ruff format --check .
	uv run --frozen mypy
format:
	uv run --frozen ruff format .
	uv run --frozen ruff check --fix .
run:
	uv run --frozen python -m incident_agent.cli --command run $(ARGS)
ingest:
	uv run --frozen python -m incident_agent.cli --command ingest $(ARGS)
