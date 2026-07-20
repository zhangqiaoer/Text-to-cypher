#!/bin/bash
# Connectivity smoke test only. Production /api/ask always uses the fixed .env model.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

test_chat() {
    label="$1"
    base_url="$2"
    model="$3"
    thinking_mode="$4"
    extra=""
    if [ "$thinking_mode" = "disabled" ]; then
        extra=',"chat_template_kwargs":{"enable_thinking":false}'
    elif [ "$thinking_mode" = "enabled" ]; then
        extra=',"chat_template_kwargs":{"enable_thinking":true}'
    fi
    payload="{\"model\":\"${model}\",\"messages\":[{\"role\":\"user\",\"content\":\"只回复OK\"}],\"temperature\":0,\"max_tokens\":16${extra}}"
    status=$(curl -sS -o "/tmp/${label}.json" -w "%{http_code}" \
        -H "Authorization: Bearer sk-xxx" \
        -H "Content-Type: application/json" \
        -d "$payload" "${base_url}/chat/completions")
    echo "${label}: HTTP ${status}"
}

test_chat sqlcoder http://172.16.41.254:30075/v1 SQL-QwenCoder omit
test_chat qwen35 http://172.16.41.254:30119/v1 qwen3.5-27b omit
test_chat qwen32b-no-thinking http://172.16.41.254:30123/v1 Qwen3-32B disabled
test_chat qwen32b-thinking http://172.16.41.254:30123/v1 Qwen3-32B enabled

if [ -n "${BACKUP_OPENAI_API_BASE:-}" ] && [ -n "${BACKUP_OPENAI_API_NAME:-}" ]; then
    # Backup endpoint has its own key; perform the same minimal protocol check.
    payload="{\"model\":\"${BACKUP_OPENAI_API_NAME}\",\"messages\":[{\"role\":\"user\",\"content\":\"只回复OK\"}],\"max_tokens\":16}"
    status=$(curl -sS -o /tmp/backup-model.json -w "%{http_code}" \
        -H "Authorization: Bearer ${BACKUP_OPENAI_API_KEY}" \
        -H "Content-Type: application/json" \
        -d "$payload" "${BACKUP_OPENAI_API_BASE}/chat/completions")
    echo "backup-${BACKUP_OPENAI_API_NAME}: HTTP ${status}"
fi
