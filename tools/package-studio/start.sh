#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

uv sync --project .
exec uv run --project . python app.py "$@"
