#!/usr/bin/env bash
# `make walkthrough-lint`／`make confirm-lint` 的本體：合流前先查這幾條分支（不給＝目前這條）。
#   bash scripts/premerge-lint.sh walkthrough [ref…]
#   bash scripts/premerge-lint.sh confirm [ref…]
#
# 為什麼不直接寫在 Makefile 裡（模板內補的，kuencut 框架 v6.0.2，Windows 實測）：
# Windows 的 make（ezwinports）把整段 recipe 交給 sh 時要自己替它加引號，
# 雙引號裡再包 $(…"…") 這種巢狀引號會被它弄壞，sh 報
# `unexpected EOF while looking for matching '"'`，兩項檢查一行都沒跑。放在腳本裡，引號由 bash 自己處理。
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2

kind=${1:-}
shift || true
case "$kind" in
  walkthrough) tag=walkthrough-lint ;;
  confirm) tag=confirm-lint ;;
  *) echo "[premerge-lint] 用法：bash scripts/premerge-lint.sh walkthrough|confirm [ref…]" >&2; exit 2 ;;
esac
[ "$#" -gt 0 ] || set -- HEAD

# 預設 python3（跟原本的 recipe 一樣）；環境變數 PYTHON 可以蓋掉（Makefile 裡的 PYTHON 沒有 export，傳不到這裡）
PY=${PYTHON:-python3}

if git remote get-url origin >/dev/null 2>&1; then
  git fetch -q origin stage 2>/dev/null || echo "[$tag] ⚠️ git fetch 失敗，對的是本機舊的 origin/stage"
  if [ "$kind" = walkthrough ]; then
    "$PY" scripts/walkthrough_record_lint.py --ref "$@"
  else
    bash scripts/unconfirmed-conditions.sh --stage-ref "$@"
  fi
  exit $?
fi

echo "[$tag] 沒有遠端：改跟本機的 stage 比（模板內補的）"
for r in "$@"; do
  b=$(git merge-base stage "$r") || { echo "[$tag] ❌ 算不出 $r 跟本機 stage 的共同祖先——沒有檢查"; exit 2; }
  tip=$(git rev-parse "$r") || exit 2
  if [ "$kind" = walkthrough ]; then
    "$PY" scripts/walkthrough_record_lint.py "$b" "$tip" || exit $?
  else
    bash scripts/unconfirmed-conditions.sh --stage-range "$b" "$tip" || exit $?
  fi
done
