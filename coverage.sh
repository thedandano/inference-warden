#!/usr/bin/env bash
# Runs every test and fails below the coverage limit in pyproject.toml.
set -euo pipefail
cd "$(dirname "$0")"
uv run coverage erase
uv run coverage run -m behave --format progress &
behave_pid=$!
uv run coverage run -m pytest -q
wait "$behave_pid"
uv run coverage combine -q
uv run coverage report
