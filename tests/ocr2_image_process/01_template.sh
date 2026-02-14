# shellcheck shell=bash

CASE_ID="01"
CASE_NAME="ocr2图片识别并末层结构化"
CASE_DESC="使用 General_Order(含 deepseek-ocr-2 + final_llm_structuring) 对真实图片执行 /api/v1/process。"
CASE_EXPECT="HTTP 200 且 status=success；result.model=deepseek/deepseek-ocr-2；subtask_details包含 extract/final_structure；output包含 response_format 键。"
CASE_CURL=""

run_case() {
  local image_file="${IMAGE_FILE:-/Users/wonder/doc/invoice/pic/INV_2025_00112.png}"
  local api_key="${API_KEY:-${APP_MODEL_API_KEY:-}}"

  CASE_CURL=$(cat <<CURLTXT
curl -sS -X POST "$BASE_URL" \
  -H "Accept: application/json" \
  ${api_key:+-H "X-API-Key: ****"} \
  -F "file=@${image_file}" \
  -F "sync=true" \
  -F "config_name=General_Order"
CURLTXT
)

  local args=(
    -sS -X POST "$BASE_URL"
    -H "Accept: application/json"
    -F "file=@${image_file}"
    -F "sync=true"
    -F "config_name=General_Order"
  )
  if [ -n "$api_key" ]; then
    args+=(-H "X-API-Key: ${api_key}")
  fi
  curl "${args[@]}"
}

check_case() {
  local resp="$1"
  local py="${PYTHON_BIN:-python3}"

  printf '%s' "$resp" | "$py" -c '
import json, sys

try:
    j = json.load(sys.stdin)
except Exception:
    sys.exit(1)

if j.get("status") != "success":
    sys.exit(1)

result = j.get("result") or {}
if result.get("model") != "deepseek/deepseek-ocr-2":
    sys.exit(1)

details = j.get("subtask_details") or []
stages = [d.get("stage") for d in details if isinstance(d, dict)]
if "extract" not in stages or "final_structure" not in stages:
    sys.exit(1)

output = result.get("output")
if not isinstance(output, dict):
    sys.exit(1)
for key in ("order_no", "buyer_name", "seller_name"):
    if key not in output:
        sys.exit(1)

sys.exit(0)
'
}
