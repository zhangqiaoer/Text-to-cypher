#!/bin/bash
# Build and start the backend, then wait for its readiness check.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

if ! command -v docker >/dev/null 2>&1; then
    echo "Error: Docker is not installed."
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "Error: Docker Compose v2 is not available."
    exit 1
fi

if [ ! -f .env ]; then
    echo "Error: .env not found. Copy .env.example to .env and configure it first."
    exit 1
fi

required_vars=(DB_URL DB_PASSWORD OPENAI_API_KEY OPENAI_API_MODEL)
for name in "${required_vars[@]}"; do
    if ! grep -Eq "^${name}=.+" .env; then
        echo "Error: ${name} is missing or empty in .env."
        exit 1
    fi
done

docker compose up -d --build --wait
docker compose ps

PORT="${PORT:-8000}"
echo "Deployment ready: http://127.0.0.1:${PORT}"
echo "API docs:         http://127.0.0.1:${PORT}/docs"
