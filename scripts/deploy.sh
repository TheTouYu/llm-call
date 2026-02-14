#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

ENV_FILE="${ENV_FILE:-.env}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
SERVICE_NAME="${SERVICE_NAME:-llm-call}"

usage() {
  cat <<'EOF'
Usage:
  ./scripts/deploy.sh local-up
  ./scripts/deploy.sh docker-up
  ./scripts/deploy.sh docker-down
  ./scripts/deploy.sh docker-logs
  ./scripts/deploy.sh health

Environment:
  ENV_FILE     default: .env
  HOST         default: 0.0.0.0
  PORT         default: 8000
  SERVICE_NAME default: llm-call
EOF
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Missing command: $1" >&2
    exit 1
  }
}

load_env() {
  if [[ ! -f "${ENV_FILE}" ]]; then
    echo "Env file not found: ${ENV_FILE}" >&2
    exit 1
  fi
  # shellcheck disable=SC1090
  set -a && source "${ENV_FILE}" && set +a
}

cmd_local_up() {
  require_cmd uv
  ./scripts/check_env.sh "${ENV_FILE}"
  load_env
  if [[ "${APP_MODEL_BASE_URL:-}" == *"host.docker.internal"* ]]; then
    echo "INFO: local-up detected host.docker.internal, override APP_MODEL_BASE_URL -> http://localhost:3000"
    export APP_MODEL_BASE_URL="http://localhost:3000"
  fi
  uv sync
  exec uv run uvicorn app.main:app --host "${HOST}" --port "${PORT}"
}

cmd_docker_up() {
  require_cmd docker
  ./scripts/check_env.sh "${ENV_FILE}"
  docker compose --env-file "${ENV_FILE}" up -d --build
  docker compose ps
}

cmd_docker_down() {
  require_cmd docker
  docker compose --env-file "${ENV_FILE}" down
}

cmd_docker_logs() {
  require_cmd docker
  docker compose --env-file "${ENV_FILE}" logs -f "${SERVICE_NAME}"
}

cmd_health() {
  require_cmd curl
  curl -sS "http://127.0.0.1:${PORT}/health"
  echo
}

ACTION="${1:-}"
case "${ACTION}" in
  local-up) cmd_local_up ;;
  docker-up) cmd_docker_up ;;
  docker-down) cmd_docker_down ;;
  docker-logs) cmd_docker_logs ;;
  health) cmd_health ;;
  *)
    usage
    exit 2
    ;;
esac
