# shellcheck shell=bash

CASE_ID="02"
CASE_NAME="伪造 X-Api-Key 调用失败"
CASE_DESC="使用伪造模型 Key 调用 /api/v1/process，验证上游鉴权失败会被服务正确返回。"
CASE_EXPECT="HTTP 502(MODEL_CALL_FAILED) 或 503(MODEL_CIRCUIT_OPEN)。"
CASE_CURL=""

run_case() {
  local file_path="${TEST_FILE:-/Users/wonder/doc/invoice/pic/INV_2025_00112.png}"
  local config_name="${TEST_CONFIG:-page1}"
  local fake_key="${FAKE_API_KEY:-fake-not-valid-key}"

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
    -H "X-Api-Key: ${fake_key}" \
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
detail=j.get("detail")
if not isinstance(detail, dict):
    sys.exit(1)
code=detail.get("error_code")
if code not in {"MODEL_CALL_FAILED", "MODEL_CIRCUIT_OPEN"}:
    sys.exit(1)
sys.exit(0)
'
}
