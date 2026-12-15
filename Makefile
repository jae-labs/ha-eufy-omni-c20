.PHONY: ci lint test fmt

ci: lint test

lint:
	uv run --locked --no-build ruff check .

test:
	uv run --locked --no-build pytest -v

fmt:
	uv run --locked --no-build ruff format .
