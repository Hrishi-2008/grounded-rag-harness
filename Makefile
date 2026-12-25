.PHONY: install lint test schemas fixtures eval

install:
	uv venv --python 3.11
	uv pip install -e ".[dev]"

lint:
	uv run ruff check .
	uv run ruff format --check .

test:
	uv run pytest

schemas:
	uv run python scripts/export_schemas.py

fixtures:
	uv run python scripts/make_fixtures.py

eval:
	uv run python eval/run_eval.py
