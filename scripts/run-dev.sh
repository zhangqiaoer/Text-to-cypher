#!/bin/bash
# Start the FastAPI backend with automatic reload.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

PORT="${PORT:-8000}"
exec uv run uvicorn src.api_server:app \
    --host 127.0.0.1 \
    --port "$PORT" \
    --reload
