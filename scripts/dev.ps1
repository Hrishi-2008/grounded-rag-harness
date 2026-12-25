# Windows equivalent of the Makefile (make is not installed on most Windows machines).
# Usage: ./scripts/dev.ps1 install | lint | test | schemas | fixtures | eval
param([Parameter(Mandatory = $true)][ValidateSet("install", "lint", "test", "schemas", "fixtures", "eval")][string]$Task)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

switch ($Task) {
    "install" { uv venv --python 3.11; uv pip install -e ".[dev]" }
    "lint" { uv run ruff check .; uv run ruff format --check . }
    "test" { uv run pytest }
    "schemas" { uv run python scripts/export_schemas.py }
    "fixtures" { uv run python scripts/make_fixtures.py }
    "eval" { uv run python eval/run_eval.py }
}
exit $LASTEXITCODE
