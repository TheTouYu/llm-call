# shellcheck shell=bash

CASE_ID="01"
CASE_NAME="真实 X-Api-Key 调用成功"
CASE_DESC="使用真实模型 Key 调用 /api/v1/process，验证请求可成功透传至上游模型。"
CASE_EXPECT="HTTP 200 且 status=success。"
CASE_CURL=""
REQUIRES_VARS="REAL_API_KEY"

run_case() {
  local file_path="${TEST_FILE:-/Users/wonder/doc/invoice/pic/INV_2025_00112.png}"
  local config_name="${TEST_CONFIG:-page1}"

  CASE_CURL=$(cat <<CURLTXT
curl -sS -X POST "$BASE_URL" \\
  -H "Accept: application/json" \\
  -H "X-Api-Key: ****" \\
  -F "file=@${file_path}" \\
  -F "sync=true" \\
  -F "config_name=${config_name}"
CURLTXT
)

  curl -sS -X POST "$BASE_URL" \
    -H "Accept: application/json" \
    -H "X-Api-Key: ${REAL_API_KEY}" \
    -F "file=@${file_path}" \
    -F "sync=true" \
    -F "config_name=${config_name}"
}

check_case() {
  local resp="$1"
  local py="${PYTHON_BIN:-python3}"

  printf '%s' "$resp" | "$py" -c '
import json,sys
try:
    j=json.load(sys.stdin)
except Exception:
    sys.exit(1)
if j.get("status")!="success":
    sys.exit(1)
if not j.get("task_id"):
    sys.exit(1)
sys.exit(0)
'
}
