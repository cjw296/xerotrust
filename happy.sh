#!/bin/bash
set -ex

echo "=== Syncing dependencies ==="
uv sync --all-extras --all-groups

echo "=== Formatting ==="
uv run ruff format .

echo "=== Tests + Coverage ==="
uv run -m pytest --cov --cov-report=term-missing:skip-covered --cov-fail-under=100

echo "=== Type Checking ==="
uv run mypy src tests

echo "=== Docs Build ==="
make -C docs clean html SPHINXOPTS=--fail-on-warning

echo "=== All checks passed! ==="
