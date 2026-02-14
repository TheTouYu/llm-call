# shellcheck shell=bash

CASE_ID="01"
CASE_NAME="General_Order 基线验证"
CASE_DESC="使用 General_Order 处理劳动合同 PDF，验证输出不再全部为 null。"
CASE_EXPECT="HTTP 200 且 status=success；result.output 在 order_no/buyer_name/seller_name 中至少 1 个非 null。"
CASE_CURL=""

run_case() {
  local service="${BASE_URL%/}"
  local doc="${DOC_FILE:-/Users/wonder/doc/invoice/《劳动合同》 (3).pdf}"
  local process_url="$service/api/v1/process"
  local api_key="${API_KEY:-${APP_MODEL_API_KEY:-}}"

  if [ -z "$api_key" ]; then
    printf '{"error":"MISSING_API_KEY","message":"set API_KEY or APP_MODEL_API_KEY"}'
    return 0
  fi

  CASE_CURL=$(cat <<CURLTXT
curl -sS -X POST "$process_url" \\
  -H "X-Api-Key: ****" \\
  -F "file=@$doc" \\
  -F "config_name=General_Order" \\
  -F "sync=true"
CURLTXT
)

  if [ ! -f "$doc" ]; then
    printf '{"error":"DOC_FILE_NOT_FOUND","doc":"%s"}' "$doc"
    return 0
  fi

  local resp=""
  local attempt
  for attempt in 1 2; do
    resp="$(curl -sS -X POST "$process_url" \
      -H "X-Api-Key: $api_key" \
      -F "file=@$doc" \
      -F "config_name=General_Order" \
      -F "sync=true")"
    if printf '%s' "$resp" | rg -q '"error_code":"MODEL_CALL_FAILED"' && printf '%s' "$resp" | rg -q 'timed out'; then
      [ "$attempt" -lt 2 ] && sleep 1 && continue
    fi
    break
  done
  printf '%s' "$resp"
}

check_case() {
  local resp="$1"
  local py="${PYTHON_BIN:-python3}"

  printf '%s' "$resp" | "$py" -c '
import json,sys
j=json.load(sys.stdin)
if j.get("status") != "success":
    print("status is not success", file=sys.stderr)
    sys.exit(1)
out=((j.get("result") or {}).get("output") or {})
def has_non_null(node):
    if isinstance(node, dict):
        for v in node.values():
            if has_non_null(v):
                return True
        return False
    if isinstance(node, list):
        return any(has_non_null(i) for i in node)
    return node not in (None, "", "null")
if not has_non_null(out):
    print("output has no non-null values", file=sys.stderr)
    sys.exit(1)
sys.exit(0)
'
}
