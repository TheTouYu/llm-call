#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MODULE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODULE_NAME="$(basename "$MODULE_DIR")"

# Service root, example: http://127.0.0.1:8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
BASE_URL="${BASE_URL%/}"

# Optional: common headers/ids; module case scripts may or may not use these.
BUSINESS_ID="${BUSINESS_ID:-}"
TABLE_ID="${TABLE_ID:-1}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
DOC_FILE="${DOC_FILE:-/Users/wonder/doc/invoice/《劳动合同》 (3).pdf}"
CONFIG_ADMIN_KEY="${CONFIG_ADMIN_KEY:-}"

OUT_MD="$MODULE_DIR/最终结果.md"

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Missing required command: $1" >&2
    exit 1
  }
}

need_cmd curl
need_cmd "$PYTHON_BIN"

http_ok() {
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' "$BASE_URL/health" || true)"
  [ "$code" != "000" ]
}

if ! http_ok; then
  echo "API server does not appear reachable (health: $BASE_URL/health)" >&2
  exit 1
fi

md_start() {
  cat >"$OUT_MD" <<EOF
# API 模块自动化测试结果：$MODULE_NAME

- 执行时间：$(date '+%Y-%m-%d %H:%M:%S')
- BASE_URL：$BASE_URL
- DOC_FILE：$DOC_FILE
EOF

  if [ -n "$BUSINESS_ID" ]; then
    echo "- BUSINESS_ID：$BUSINESS_ID" >>"$OUT_MD"
  fi
  if [ -n "$CONFIG_ADMIN_KEY" ]; then
    echo "- CONFIG_ADMIN_KEY：已设置" >>"$OUT_MD"
  else
    echo "- CONFIG_ADMIN_KEY：未设置" >>"$OUT_MD"
  fi

  cat >>"$OUT_MD" <<EOF
- TABLE_ID：$TABLE_ID

EOF
}

md_case() {
  local id="$1"
  local name="$2"
  local desc="$3"
  local expect="$4"
  local curl_txt="$5"
  local resp="$6"
  local verdict="$7"
  local notes="$8"

  {
    echo "## $id. $name"
    echo
    echo "**描述**：$desc"
    echo
    echo "**预期**：$expect"
    echo
    echo "**curl**："
    echo
    echo '```bash'
    echo "$curl_txt"
    echo '```'
    echo
    echo "**响应**："
    echo
    echo '```json'
    echo "$resp"
    echo '```'
    echo
    echo "**结果**：$verdict"
    if [ -n "$notes" ]; then
      echo
      echo "**备注**：$notes"
    fi
    echo
  } >>"$OUT_MD"
}

# Shared, mutable state between cases.
# Case scripts may set variables like RESOURCE_ID=... for later cases.
declare -g RESOURCE_ID
RESOURCE_ID=""

md_start

overall_pass=0
overall_fail=0
overall_skip=0

run_one() {
  local f="$1"
  # shellcheck disable=SC1090
  source "$f"

  local requires_vars="${REQUIRES_VARS:-}"
  local requires_qrcode_id="${REQUIRES_QRCODE_ID:-0}"

  local resp verdict notes=""

  if [ "$requires_qrcode_id" = "1" ]; then
    requires_vars="${requires_vars} QRCODE_ID"
  fi

  if [ -n "$requires_vars" ]; then
    for v in $requires_vars; do
      if [ -z "${!v:-}" ]; then
        resp="{}"
        verdict="SKIP"
        overall_skip=$((overall_skip+1))
        notes="missing required var: $v"
        md_case "$CASE_ID" "$CASE_NAME" "$CASE_DESC" "$CASE_EXPECT" "${CASE_CURL:-}" "$resp" "$verdict" "$notes"
        unset CASE_ID CASE_NAME CASE_DESC CASE_EXPECT CASE_CURL CASE_NOTES REQUIRES_VARS REQUIRES_QRCODE_ID
        unset -f run_case check_case
        return 0
      fi
    done
  fi

  local tmp_run_err tmp_check_err tmp_resp
  tmp_run_err="$MODULE_DIR/.tmp_run_err"
  tmp_check_err="$MODULE_DIR/.tmp_check_err"
  tmp_resp="$MODULE_DIR/.tmp_resp"
  : >"$tmp_run_err"
  : >"$tmp_check_err"
  : >"$tmp_resp"

  run_case >"$tmp_resp" 2>"$tmp_run_err" || true
  resp="$(cat "$tmp_resp")"

  if check_case "$resp" 2>"$tmp_check_err"; then
    verdict="PASS"
    overall_pass=$((overall_pass+1))
  else
    verdict="FAIL"
    overall_fail=$((overall_fail+1))
    notes="${CASE_NOTES:-}"
    if [ -s "$tmp_run_err" ] && [ -z "$notes" ]; then
      notes="$(head -n 1 "$tmp_run_err")"
    fi
    if [ -s "$tmp_check_err" ] && [ -z "$notes" ]; then
      notes="$(head -n 1 "$tmp_check_err")"
    fi
  fi

  md_case "$CASE_ID" "$CASE_NAME" "$CASE_DESC" "$CASE_EXPECT" "$CASE_CURL" "$resp" "$verdict" "$notes"

  rm -f "$tmp_run_err" "$tmp_check_err" "$tmp_resp" >/dev/null 2>&1 || true

  unset CASE_ID CASE_NAME CASE_DESC CASE_EXPECT CASE_CURL CASE_NOTES REQUIRES_VARS REQUIRES_QRCODE_ID
  unset -f run_case check_case
}

for f in "$MODULE_DIR"/[0-9][0-9]_*.sh; do
  run_one "$f"
done

{
  echo "## 总结"
  echo
  echo "- 通过：$overall_pass"
  echo "- 失败：$overall_fail"
  echo "- 跳过：$overall_skip"
  echo
  if [ "$overall_fail" -eq 0 ]; then
    echo "结论：本次测试无失败用例。"
  else
    echo "结论：本次测试存在失败用例，请逐条查看上面的 FAIL 记录。"
  fi
  echo
} >>"$OUT_MD"

echo "Wrote: $OUT_MD"
