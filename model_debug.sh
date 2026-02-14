#!/usr/bin/env bash
set -uo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
API_KEY="${API_KEY:-${APP_MODEL_API_KEY:-${APP_API_KEY_VALUE:-}}}"
CONFIG_ADMIN_KEY="${CONFIG_ADMIN_KEY:-${APP_CONFIG_ADMIN_KEY:-}}"
LOG_DIR_BASE="${LOG_DIR_BASE:-tmp/model_debug}"
POLL_INTERVAL_SECONDS="${POLL_INTERVAL_SECONDS:-2}"
POLL_TIMEOUT_SECONDS="${POLL_TIMEOUT_SECONDS:-180}"

RUN_ID="$(date '+%Y%m%d_%H%M%S')"
RUN_DIR="${LOG_DIR_BASE}/${RUN_ID}"
mkdir -p "${RUN_DIR}"
LOG_FILE="${RUN_DIR}/session.log"
touch "${LOG_FILE}"

COMMON_HEADERS=(-H "Accept: application/json")
if [[ -n "${API_KEY}" ]]; then
  COMMON_HEADERS+=(-H "X-API-Key: ${API_KEY}")
fi
if [[ -n "${CONFIG_ADMIN_KEY}" ]]; then
  COMMON_HEADERS+=(-H "X-Config-Admin-Key: ${CONFIG_ADMIN_KEY}")
fi

log() {
  printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "${LOG_FILE}"
}

require_model_api_key() {
  if [[ -z "${API_KEY}" ]]; then
    echo "Missing API_KEY (or APP_MODEL_API_KEY). X-Api-Key is required by /api/v1/process and /api/v1/models."
    return 2
  fi
}

usage() {
  cat <<'EOF'
Usage:
  ./model_debug.sh health
  ./model_debug.sh models [--prefer-multimodal true|false]
  ./model_debug.sh validate-config --name <config_name>
  ./model_debug.sh validate-config-file --file <config.json>
  ./model_debug.sh run --file <path> [--config <name>] [--sync true|false]
  ./model_debug.sh batch --dir <dir> [--config <name>] [--sync true|false] [--limit <n>]

Environment:
  BASE_URL                default: http://127.0.0.1:8000
  API_KEY                 required for /api/v1/process and /api/v1/models, mapped to X-API-Key
  CONFIG_ADMIN_KEY        optional, mapped to X-Config-Admin-Key
  LOG_DIR_BASE            default: tmp/model_debug
  POLL_INTERVAL_SECONDS   default: 2
  POLL_TIMEOUT_SECONDS    default: 180

Examples:
  BASE_URL=http://127.0.0.1:8000 ./model_debug.sh health
  ./model_debug.sh validate-config --name General_Order
  ./model_debug.sh run --file /Users/wonder/doc/invoice/pic/INV_2025_00112.png --config ocr_full_page
  ./model_debug.sh batch --dir /Users/wonder/doc/invoice/pdf --config General_Order --limit 5
EOF
}

http_call() {
  local outfile="$1"
  shift
  : > "${outfile}"
  curl -sS "${COMMON_HEADERS[@]}" -o "${outfile}" -w "%{http_code}" "$@" 2>>"${LOG_FILE}" || true
}

extract_json_value() {
  local file="$1"
  local key="$2"
  python3 - "$file" "$key" <<'PY'
import json, sys
path, key = sys.argv[1], sys.argv[2]
try:
    data = json.load(open(path, encoding="utf-8"))
except Exception:
    print("")
    raise SystemExit(0)
parts = key.split(".")
node = data
for p in parts:
    if isinstance(node, dict):
        node = node.get(p)
    else:
        node = None
        break
if node is None:
    print("")
elif isinstance(node, (dict, list)):
    print(json.dumps(node, ensure_ascii=False))
else:
    print(str(node))
PY
}

show_pretty_json() {
  local file="$1"
  if [[ ! -f "${file}" ]]; then
    log "Response file missing: ${file}"
    return 0
  fi
  python3 - "$file" <<'PY' | tee -a "${LOG_FILE}"
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print(json.dumps(data, ensure_ascii=False, indent=2))
except Exception:
    print(open(sys.argv[1], encoding="utf-8", errors="replace").read())
PY
}

cmd_health() {
  local out="${RUN_DIR}/health.json"
  local code
  code="$(http_call "${out}" -X GET "${BASE_URL}/health")"
  log "GET /health -> HTTP ${code}"
  show_pretty_json "${out}"
}

cmd_models() {
  require_model_api_key || return 2
  local prefer_multimodal="false"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --prefer-multimodal)
        prefer_multimodal="${2:-false}"
        shift 2
        ;;
      *)
        echo "Unknown argument: $1"
        return 2
        ;;
    esac
  done

  local out="${RUN_DIR}/models.json"
  local code
  code="$(http_call "${out}" -X GET "${BASE_URL}/api/v1/models?prefer_multimodal=${prefer_multimodal}")"
  log "GET /api/v1/models -> HTTP ${code}"
  local selected count
  selected="$(extract_json_value "${out}" "selected_free_model")"
  count="$(python3 - "${out}" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print(len(data.get("models", [])))
except Exception:
    print("0")
PY
)"
  log "Selected free model: ${selected}"
  log "Model count: ${count}"
  show_pretty_json "${out}"
}

cmd_validate_config() {
  local name=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --name)
        name="${2:-}"
        shift 2
        ;;
      *)
        echo "Unknown argument: $1"
        return 2
        ;;
    esac
  done
  if [[ -z "${name}" ]]; then
    echo "Missing --name"
    return 2
  fi

  local out="${RUN_DIR}/config_${name}.json"
  local code
  code="$(http_call "${out}" -X GET "${BASE_URL}/api/v1/configs/${name}")"
  log "GET /api/v1/configs/${name} -> HTTP ${code}"
  if [[ "${code}" != "200" ]]; then
    show_pretty_json "${out}"
    return 1
  fi
  local model mode has_route
  model="$(extract_json_value "${out}" "config._args.model")"
  mode="$(extract_json_value "${out}" "config._args.use_pdf_mode")"
  has_route="$(extract_json_value "${out}" "config._args.route_rules")"
  log "Config validated: name=${name} model=${model} mode=${mode:-merge}"
  if [[ -n "${has_route}" ]]; then
    log "Route rules: ${has_route}"
  fi
}

cmd_validate_config_file() {
  local file=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --file)
        file="${2:-}"
        shift 2
        ;;
      *)
        echo "Unknown argument: $1"
        return 2
        ;;
    esac
  done
  if [[ -z "${file}" ]]; then
    echo "Missing --file"
    return 2
  fi
  if [[ ! -f "${file}" ]]; then
    echo "File not found: ${file}"
    return 2
  fi

  python3 - "${file}" <<'PY' | tee -a "${LOG_FILE}"
import json, sys
path = sys.argv[1]
obj = json.load(open(path, encoding="utf-8"))
errors = []
if not isinstance(obj, dict):
    errors.append("Root JSON must be an object")
else:
    if "_args" in obj:
        args = obj.get("_args")
        if not isinstance(args, dict):
            errors.append("_args must be an object")
        elif not args.get("model"):
            errors.append("_args.model is required")
    else:
        for name, cfg in obj.items():
            if not isinstance(cfg, dict):
                errors.append(f"{name}: config must be an object")
                continue
            args = cfg.get("_args")
            if not isinstance(args, dict):
                errors.append(f"{name}: missing _args")
                continue
            if not args.get("model"):
                errors.append(f"{name}: missing _args.model")
if errors:
    print("INVALID")
    for e in errors:
        print(f"- {e}")
    sys.exit(1)
print("VALID")
PY
}

submit_process_request() {
  local file="$1"
  local config_name="$2"
  local sync="$3"
  local out="$4"

  local args=(-X POST "${BASE_URL}/api/v1/process" -F "file=@${file}")
  if [[ -n "${config_name}" ]]; then
    args+=(-F "config_name=${config_name}")
  fi
  args+=(-F "sync=${sync}")

  http_call "${out}" "${args[@]}"
}

poll_task_until_done() {
  local task_id="$1"
  local out="$2"
  local elapsed=0
  while (( elapsed < POLL_TIMEOUT_SECONDS )); do
    local code
    code="$(http_call "${out}" -X GET "${BASE_URL}/api/v1/tasks/${task_id}")"
    local status
    status="$(extract_json_value "${out}" "status")"
    log "poll task_id=${task_id} status=${status} http=${code}"
    if [[ "${status}" == "success" || "${status}" == "failed" ]]; then
      return 0
    fi
    sleep "${POLL_INTERVAL_SECONDS}"
    elapsed=$((elapsed + POLL_INTERVAL_SECONDS))
  done
  log "poll timeout task_id=${task_id}"
  return 1
}

cmd_run() {
  require_model_api_key || return 2
  local file=""
  local config_name=""
  local sync="true"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --file)
        file="${2:-}"
        shift 2
        ;;
      --config)
        config_name="${2:-}"
        shift 2
        ;;
      --sync)
        sync="${2:-true}"
        shift 2
        ;;
      *)
        echo "Unknown argument: $1"
        return 2
        ;;
    esac
  done
  if [[ -z "${file}" || ! -f "${file}" ]]; then
    echo "Invalid --file: ${file}"
    return 2
  fi
  if [[ -n "${config_name}" ]]; then
    cmd_validate_config --name "${config_name}" || return 1
  fi

  local base file_safe out
  base="$(basename "${file}")"
  file_safe="${base//[^a-zA-Z0-9._-]/_}"
  out="${RUN_DIR}/run_${file_safe}.json"
  local code
  code="$(submit_process_request "${file}" "${config_name}" "${sync}" "${out}")"
  log "POST /api/v1/process file=${file} config=${config_name:-auto} sync=${sync} -> HTTP ${code}"
  if [[ "${code}" != "200" ]]; then
    show_pretty_json "${out}"
    return 1
  fi

  local status task_id
  status="$(extract_json_value "${out}" "status")"
  task_id="$(extract_json_value "${out}" "task_id")"
  log "task_id=${task_id} initial_status=${status}"

  if [[ "${status}" == "processing" ]]; then
    local poll_out="${RUN_DIR}/task_${task_id}.json"
    poll_task_until_done "${task_id}" "${poll_out}" || return 1
    show_pretty_json "${poll_out}"
    return 0
  fi

  show_pretty_json "${out}"
}

collect_batch_files() {
  local dir="$1"
  find "${dir}" -type f \
    \( -iname "*.jpg" -o -iname "*.jpeg" -o -iname "*.png" -o -iname "*.pdf" \) | sort
}

cmd_batch() {
  require_model_api_key || return 2
  local dir=""
  local config_name=""
  local sync="true"
  local limit=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --dir)
        dir="${2:-}"
        shift 2
        ;;
      --config)
        config_name="${2:-}"
        shift 2
        ;;
      --sync)
        sync="${2:-true}"
        shift 2
        ;;
      --limit)
        limit="${2:-0}"
        shift 2
        ;;
      *)
        echo "Unknown argument: $1"
        return 2
        ;;
    esac
  done
  if [[ -z "${dir}" || ! -d "${dir}" ]]; then
    echo "Invalid --dir: ${dir}"
    return 2
  fi
  if [[ -n "${config_name}" ]]; then
    cmd_validate_config --name "${config_name}" || return 1
  fi

  mapfile -t files < <(collect_batch_files "${dir}")
  if (( limit > 0 && ${#files[@]} > limit )); then
    files=("${files[@]:0:limit}")
  fi
  if (( ${#files[@]} == 0 )); then
    echo "No supported files found in ${dir}"
    return 1
  fi

  local summary="${RUN_DIR}/batch_summary.csv"
  echo "index,file,http_code,status,task_id,duration_ms,output_file" > "${summary}"
  local i=0 ok=0 failed=0
  for file in "${files[@]}"; do
    i=$((i + 1))
    local start_ms end_ms duration_ms
    start_ms="$(python3 - <<'PY'
import time
print(int(time.time()*1000))
PY
)"
    local base file_safe out code status task_id
    base="$(basename "${file}")"
    file_safe="${base//[^a-zA-Z0-9._-]/_}"
    out="${RUN_DIR}/batch_${i}_${file_safe}.json"

    code="$(submit_process_request "${file}" "${config_name}" "${sync}" "${out}")"
    status="$(extract_json_value "${out}" "status")"
    task_id="$(extract_json_value "${out}" "task_id")"

    if [[ "${code}" == "200" && "${status}" == "processing" && -n "${task_id}" ]]; then
      local poll_out="${RUN_DIR}/task_${task_id}.json"
      if poll_task_until_done "${task_id}" "${poll_out}"; then
        status="$(extract_json_value "${poll_out}" "status")"
        out="${poll_out}"
      else
        status="timeout"
      fi
    fi

    end_ms="$(python3 - <<'PY'
import time
print(int(time.time()*1000))
PY
)"
    duration_ms=$((end_ms - start_ms))

    if [[ "${code}" == "200" && "${status}" == "success" ]]; then
      ok=$((ok + 1))
    else
      failed=$((failed + 1))
    fi
    log "batch[${i}/${#files[@]}] file=${file} http=${code} status=${status} task_id=${task_id} duration_ms=${duration_ms}"
    echo "${i},\"${file}\",${code},${status:-unknown},${task_id:-},${duration_ms},\"${out}\"" >> "${summary}"
  done

  log "Batch complete: total=${#files[@]} success=${ok} failed=${failed}"
  log "Summary: ${summary}"
}

main() {
  local cmd="${1:-}"
  if [[ -z "${cmd}" || "${cmd}" == "--help" || "${cmd}" == "-h" ]]; then
    usage
    echo
    echo "Run directory: ${RUN_DIR}"
    exit 0
  fi
  shift || true

  log "BASE_URL=${BASE_URL}"
  log "Run directory: ${RUN_DIR}"
  case "${cmd}" in
    health) cmd_health "$@" ;;
    models) cmd_models "$@" ;;
    validate-config) cmd_validate_config "$@" ;;
    validate-config-file) cmd_validate_config_file "$@" ;;
    run) cmd_run "$@" ;;
    batch) cmd_batch "$@" ;;
    *)
      echo "Unknown command: ${cmd}"
      usage
      exit 2
      ;;
  esac
}

main "$@"
