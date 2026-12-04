#!/usr/bin/env bash
# visible-browser-gate-hook.sh 的自動化測試（v6.1.0）。守門工具自己也要有測試。
#
# 該擋的：會出現在使用者螢幕上的三組工具（含遠端裝置前綴、只讀頁面的動作）。
# 該放行的：其他所有工具（Bash、Read、別的 MCP）、名字只是「提到」的工具、逃生門。
# 全部在沙盒裡跑：把 hook 複製進 $TMP/repo/scripts/，逃生門檔建在沙盒裡。
set -uo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"

fail=0
err() { echo "[visible-browser-gate-test] ✗ $1" >&2; fail=1; }
ok() { echo "[visible-browser-gate-test] ✓ $1"; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
R="$TMP/repo"
mkdir -p "$R/scripts" "$R/.git" "$R/sub"
cp "$SRC/scripts/visible-browser-gate-hook.sh" "$R/scripts/"
HOOK="$R/scripts/visible-browser-gate-hook.sh"

SID_NOW="sess-123"
run() {  # run <工具名> [cwd] -> echo exit code（從檔案餵 stdin，不接管線，免得拿到別段的結束碼）
  python3 -c 'import json,sys;print(json.dumps({"tool_name":sys.argv[1],"cwd":sys.argv[2],"session_id":sys.argv[3],"tool_input":{}}))' "$1" "${2:-}" "$SID_NOW" > "$TMP/payload.json"
  bash "$HOOK" < "$TMP/payload.json" >/dev/null 2>"$TMP/stderr"
  echo $?
}
expect() {  # expect <期望 exit> <說明> <工具名> [cwd]
  local code; code=$(run "$3" "${4:-}")
  [ "$code" = "$1" ] && ok "$2" || err "$2（期望 exit $1，實際 ${code}）"
}

# ── 該擋的 ─────────────────────────────────────────────
expect 2 "內建瀏覽器窗格：點擊 → 擋"                 mcp__Claude_Browser__computer
expect 2 "內建瀏覽器窗格：打開網址 → 擋"             mcp__Claude_Browser__navigate
expect 2 "內建瀏覽器窗格：開窗格 → 擋"               mcp__Claude_Browser__preview_start
expect 2 "內建瀏覽器窗格：只讀頁面也擋（窗格會被叫出來）" mcp__Claude_Browser__read_page
expect 2 "遠端裝置前綴的內建瀏覽器 → 擋"             mcp__remote-devices__Claude_Browser__navigate
expect 2 "使用者的 Chrome → 擋"                      mcp__claude-in-chrome__navigate
expect 2 "桌面操作：截圖 → 擋"                       mcp__computer-use__screenshot
expect 2 "桌面操作：點擊 → 擋"                       mcp__computer-use__left_click

# 擋下時要講改用什麼
run mcp__Claude_Browser__navigate >/dev/null
grep -q "headless_app.py" "$TMP/stderr" && ok "擋下訊息指向背景瀏覽器工具" || err "擋下訊息沒講改用 headless_app.py"
grep -q "pip install --user playwright" "$TMP/stderr" && ok "擋下訊息附安裝指令" || err "擋下訊息沒附安裝指令"

# ── 該放行的 ───────────────────────────────────────────
expect 0 "Bash → 放行"                               Bash
expect 0 "Read → 放行"                               Read
expect 0 "別的 MCP 工具 → 放行"                      mcp__claude-artifacts__read_artifact
expect 0 "名字只是提到 browser 的工具 → 放行"        mcp__docs__browser_history_export
expect 0 "沒有 MCP 前綴的同名字串 → 放行"            Claude_Browser__navigate
printf 'not json' > "$TMP/bad.json"
bash "$HOOK" < "$TMP/bad.json" >/dev/null 2>&1; code=$?
[ "$code" = 0 ] && ok "讀不懂的輸入 → 放行（不卡住所有工具）" || err "讀不懂的輸入應放行（實際 ${code}）"

# 擋下訊息要印出目前的 session id，逃生門才寫得對
run mcp__computer-use__screenshot >/dev/null
grep -q "sess-123" "$TMP/stderr" && ok "擋下訊息印出目前的 session id" || err "擋下訊息沒印 session id"

# ── 逃生門（只對同一個 session 有效）────────────────────
mkdir -p "$R/cache"
printf 'sess-123' > "$R/cache/visible-browser-override"
expect 0 "逃生門寫的是目前的 session → 放行"         mcp__Claude_Browser__navigate
printf 'sess-123
' > "$R/cache/visible-browser-override"
expect 0 "逃生門內容帶換行（Windows 寫法）→ 照樣認得" mcp__Claude_Browser__navigate
printf 'sess-old' > "$R/cache/visible-browser-override"
expect 2 "逃生門是別的 session 留下的 → 擋（忘了刪不會永久失效）" mcp__Claude_Browser__navigate
: > "$R/cache/visible-browser-override"
expect 2 "空的逃生門檔（只 touch）→ 擋"               mcp__Claude_Browser__navigate
SID_NOW=""
printf '' > "$R/cache/visible-browser-override"
expect 2 "輸入沒有 session id → 逃生門不算、照擋"     mcp__Claude_Browser__navigate
SID_NOW="sess-123"
rm "$R/cache/visible-browser-override"
expect 2 "逃生門檔刪掉 → 擋"                         mcp__Claude_Browser__navigate

W="$TMP/wt"
mkdir -p "$W/cache" "$W/deep/er"
printf 'gitdir: x
' > "$W/.git"
printf 'sess-123' > "$W/cache/visible-browser-override"
expect 0 "session 所在工作區有逃生門（從子資料夾）→ 放行" mcp__Claude_Browser__navigate "$W/deep/er"
expect 2 "別的資料夾沒有逃生門 → 擋"                 mcp__Claude_Browser__navigate "$R/sub"

# ── 真的設定檔：matcher 要是正則寫法 ─────────────────────
# Claude Code 的 matcher 只含英數、_、-、| 時是「完全相同」比對：寫成 Claude_Browser__|computer-use__ 會什麼都攔不到，
# hooks-wiring-lint 只比字面字串看不出來，這裡補一條。
m=$(python3 -c 'import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8"))
for g in d["hooks"]["PreToolUse"]:
    if any("visible-browser-gate-hook.sh" in h.get("command","") for h in g["hooks"]): print(g.get("matcher",""))' "$SRC/.claude/settings.json" | tr -d '')
case "$m" in
  *'.*'*) ok "settings 裡的 matcher 是正則（${m}）" ;;
  *) err "settings 裡的 matcher 沒有 .*，會被當成完全相同比對、什麼都攔不到（${m:-找不到}）" ;;
esac
for t in mcp__Claude_Browser__navigate mcp__remote-devices__Claude_Browser__navigate mcp__claude-in-chrome__navigate mcp__computer-use__screenshot; do
  python3 -c 'import re,sys; sys.exit(0 if re.search(sys.argv[1], sys.argv[2]) else 1)' "$m" "$t"     && ok "matcher 攔得到 $t" || err "matcher 攔不到 $t"
done
python3 -c 'import re,sys; sys.exit(0 if re.search(sys.argv[1], "Bash") else 1)' "$m"   && err "matcher 連 Bash 都攔（會每個指令都跑這支 hook）" || ok "matcher 不攔 Bash"

if [ "$fail" = 0 ]; then echo "[visible-browser-gate-test] 全部通過"; else exit 1; fi
