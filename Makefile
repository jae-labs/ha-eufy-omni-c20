.DEFAULT_GOAL := help

.PHONY: help ci lint test fmt

help: ## Show available targets.
	@awk 'BEGIN {FS = ":.*##[[:space:]]*"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

ci: lint test ## Run lint checks and unit tests.

lint: ## Run Ruff linter.
	uv run --locked --no-build ruff check .

test: ## Run unit test suite with pytest.
	uv run --locked --no-build pytest -v

fmt: ## Format code with Ruff.
	uv run --locked --no-build ruff format .
