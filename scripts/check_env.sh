#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="${1:-.env}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: env file not found: ${ENV_FILE}"
  exit 1
fi

required_keys=(
  APP_MODEL_BASE_URL
  APP_CONFIG_DIR
  APP_UPLOAD_TEMP_DIR
  APP_TASK_STORE_BACKEND
)

missing=()
for key in "${required_keys[@]}"; do
  if ! grep -Eq "^${key}=" "${ENV_FILE}"; then
    missing+=("${key}")
  fi
done

api_key_enabled="$(grep -E '^APP_API_KEY_ENABLED=' "${ENV_FILE}" | head -n1 | cut -d= -f2- | tr '[:upper:]' '[:lower:]' || true)"
if [[ "${api_key_enabled}" == "true" ]]; then
  if ! grep -Eq '^APP_API_KEY_VALUE=' "${ENV_FILE}"; then
    missing+=("APP_API_KEY_VALUE")
  fi
fi

if [[ "${#missing[@]}" -gt 0 ]]; then
  echo "ERROR: missing required env keys in ${ENV_FILE}:"
  for key in "${missing[@]}"; do
    echo "  - ${key}"
  done
  exit 1
fi

echo "OK: env template check passed for ${ENV_FILE}"
if ! grep -Eq '^APP_MODEL_API_KEY=' "${ENV_FILE}"; then
  echo "WARN: APP_MODEL_API_KEY not set in ${ENV_FILE}; clients must provide X-Api-Key per request."
fi
