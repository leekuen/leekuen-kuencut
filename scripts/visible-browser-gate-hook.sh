#!/usr/bin/env bash
# PreToolUse hook（matcher: 會出現在使用者螢幕上的瀏覽器與桌面操作工具）：「看畫面用背景瀏覽器」的機制化閘門（v6.1.0）。
#
# 為什麼：agent 走查時用 Claude app 內建的瀏覽器窗格點畫面，窗格出現在使用者的視窗裡、每一步都在動，
# 使用者在做自己的事時被接管畫面（2026-12-04 LK-08）。看畫面一律改用背景無頭瀏覽器
# （scripts/headless_app.py，Playwright＋電腦上已有的 Chrome），截圖存起來自己看。
#
# 擋的工具（工具名含這幾段就擋，前面可以有遠端裝置之類的前綴）：
#   Claude_Browser      Claude app 內建的瀏覽器窗格（讀頁面、截圖也算：窗格一叫出來就佔畫面）
#   claude-in-chrome    使用者自己的 Chrome
#   computer-use        直接操作桌面（DaVinci Resolve、kuencut 視窗這類背景瀏覽器做不到的，要使用者同意才用）
#
# 逃生門（只對這一個 session 有效）：使用者在對話裡**明講**同意這次用看得到的瀏覽器或操作桌面程式時，
#   mkdir -p cache && printf '%s' '<session id>' > cache/visible-browser-override
# session id 印在擋下的訊息裡。檔案內容對不上目前的 session 就不算——忘了刪也只影響當時那個 session，
# 不會讓之後每一條 session 的閘門都悄悄失效；開場簡報也會提醒這個檔還在。
# agent 不可自己判斷要用就建這個檔——這道閘門擋的正是「agent 覺得用一下沒關係」。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# 先把 stdin 讀完再判斷（不讀完就結束，送資料的那一端會 broken pipe）
read -r -d '' PAYLOAD <<'PYEOF' || true
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
print(d.get("tool_name") or "")
print(d.get("cwd") or "")
print((d.get("session_id") or "").strip())
PYEOF
MAPPED=$(python3 -c "$PAYLOAD" 2>/dev/null | tr -d '\r' || true)
TOOL=$(printf '%s\n' "$MAPPED" | sed -n '1p')
CWD=$(printf '%s\n' "$MAPPED" | sed -n '2p')
SID=$(printf '%s\n' "$MAPPED" | sed -n '3p')

case "$TOOL" in
  mcp__*Claude_Browser__*|mcp__*claude-in-chrome__*|mcp__*computer-use__*) ;;
  *) exit 0 ;;   # 別的工具不歸這道閘門管
esac

override_ok() {  # override_ok <檔案>：存在，而且內容是目前的 session id
  [ -f "$1" ] || return 1
  [ -n "$SID" ] || return 1
  [ "$(tr -d ' \r\n' < "$1")" = "$SID" ]
}

# 逃生門：主目錄或 session 所在的工作區（cwd 往上找到 repo 根那一層）
override_ok "$ROOT/cache/visible-browser-override" && exit 0
if [ -n "$CWD" ]; then
  command -v cygpath >/dev/null 2>&1 && CWD="$(cygpath -u "$CWD" 2>/dev/null || printf '%s' "$CWD")"
  d="$CWD"
  while [ -n "$d" ] && [ "$d" != "/" ] && [ "$d" != "." ]; do
    override_ok "$d/cache/visible-browser-override" && exit 0
    if [ -d "$d/.git" ] || [ -f "$d/.git" ]; then break; fi
    d="$(dirname "$d")"
  done
fi

cat >&2 <<EOF
🖥️ [visible-browser-gate] 不要佔用使用者的螢幕：${TOOL} 會出現在使用者的畫面上。
  看網頁畫面改用背景瀏覽器（不開任何視窗）：
    python scripts/headless_app.py --shot <截圖.png>          # 起服務＋背景 Chrome，截首頁
    （要點按鈕、換頁：照 user-walkthrough〈看畫面用背景瀏覽器〉寫一支小腳本，用 headless_app.open_app()）
  截圖存到 scratchpad 或 cache/（不進版控），用 Read 工具自己看。
  第一次用要先裝：python -m pip install --user playwright（用電腦上已有的 Chrome，不另外下載瀏覽器；裝之前先問使用者）
  背景瀏覽器做不到的（操作 DaVinci Resolve、kuencut 視窗裡選檔／拖放），或使用者不同意裝套件：
  先問使用者能不能這次接管畫面；他在對話裡明講同意，才建只對這個 session 有效的逃生門：
    mkdir -p cache && printf '%s' '${SID:-<session id>}' > cache/visible-browser-override   # 用完 rm cache/visible-browser-override
EOF
exit 2
