#!/bin/bash
# Start the production FastAPI backend.

set -e  # Exit on error

# Get the directory where the script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
# Move to the project root (parent of scripts directory)
cd "$SCRIPT_DIR/.."

PORT="${PORT:-8000}"

exec uv run uvicorn src.api_server:app \
    --host 0.0.0.0 \
    --port "$PORT" \
    --workers 1
