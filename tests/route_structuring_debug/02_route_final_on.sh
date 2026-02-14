# shellcheck shell=bash

CASE_ID="02"
CASE_NAME="Route 模式（末层结构化开启）"
CASE_DESC="创建临时配置并开启 final_llm_structuring，验证最终 output + route_output 都符合预期。"
CASE_EXPECT="HTTP 200 且 status=success；subtask_details 包含 final_structure；output 至少 1 个非 null；route_output 含 page_1/page_2。"
CASE_CURL=""

run_case() {
  local service="${BASE_URL%/}"
  local doc="${DOC_FILE:-/Users/wonder/doc/invoice/《劳动合同》 (3).pdf}"
  local process_url="$service/api/v1/process"
  local base_cfg_url="$service/api/v1/configs/Invoice_Route_Demo"
  local temp_cfg_name="Invoice_Route_Demo_ON"
  local temp_cfg_url="$service/api/v1/configs/$temp_cfg_name"
  local api_key="${API_KEY:-${APP_MODEL_API_KEY:-}}"
  local admin_key="${CONFIG_ADMIN_KEY:-}"
  local py="${PYTHON_BIN:-python3}"
  local src_file payload_file upsert_resp

  if [ -z "$api_key" ]; then
    printf '{"error":"MISSING_API_KEY","message":"set API_KEY or APP_MODEL_API_KEY"}'
    return 0
  fi

  CASE_CURL=$(cat <<CURLTXT
curl -sS -X POST "$process_url" \\
  -H "X-Api-Key: ****" \\
  -F "file=@$doc" \\
  -F "config_name=$temp_cfg_name" \\
  -F "sync=true"
CURLTXT
)

  if [ ! -f "$doc" ]; then
    printf '{"error":"DOC_FILE_NOT_FOUND","doc":"%s"}' "$doc"
    return 0
  fi

  src_file="$(mktemp)"
  payload_file="$(mktemp)"
  upsert_resp="$(mktemp)"

  curl -sS "$base_cfg_url" > "$src_file"

  "$py" -c '
import json,sys
src=json.load(open(sys.argv[1],encoding="utf-8"))
cfg=src["config"]
cfg.setdefault("_args",{})
cfg["_args"].setdefault("final_llm_structuring",{})
cfg["_args"]["final_llm_structuring"]["enabled"]=True
cfg.setdefault("response_format",{"order_no":None,"buyer_name":None,"seller_name":None})
json.dump(cfg, open(sys.argv[2],"w",encoding="utf-8"), ensure_ascii=False)
' "$src_file" "$payload_file"

  if [ -n "$admin_key" ]; then
    curl -sS -X PUT "$temp_cfg_url" \
      -H "x-config-admin-key: $admin_key" \
      -H "Content-Type: application/json" \
      --data-binary "@$payload_file" > "$upsert_resp"
  else
    curl -sS -X PUT "$temp_cfg_url" \
      -H "Content-Type: application/json" \
      --data-binary "@$payload_file" > "$upsert_resp"
  fi

  local resp=""
  local attempt
  for attempt in 1 2; do
    resp="$(curl -sS -X POST "$process_url" \
      -H "X-Api-Key: $api_key" \
      -F "file=@$doc" \
      -F "config_name=$temp_cfg_name" \
      -F "sync=true")"
    if printf '%s' "$resp" | rg -q '"error_code":"MODEL_CALL_FAILED"' && printf '%s' "$resp" | rg -q 'timed out'; then
      [ "$attempt" -lt 2 ] && sleep 1 && continue
    fi
    break
  done

  rm -f "$src_file" "$payload_file" "$upsert_resp"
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
result=j.get("result") or {}
output=result.get("output") or {}
def has_non_null(node):
    if isinstance(node, dict):
        for v in node.values():
            if has_non_null(v):
                return True
        return False
    if isinstance(node, list):
        return any(has_non_null(i) for i in node)
    return node not in (None, "", "null")
if not has_non_null(output):
    print("output has no non-null values", file=sys.stderr)
    sys.exit(1)
route_output=result.get("route_output") or {}
if "page_1" not in route_output or "page_2" not in route_output:
    print("route_output missing page_1/page_2", file=sys.stderr)
    sys.exit(1)
subtasks=j.get("subtask_details") or []
if not any((s.get("stage")=="final_structure" and s.get("status")=="success") for s in subtasks):
    print("final_structure stage not found", file=sys.stderr)
    sys.exit(1)
sys.exit(0)
'
}
