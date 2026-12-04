"""專案頁上方步驟條的打勾（LK-08）。

看每一步的實際狀態，不看 `kuencut-project.json` 的進度欄（那一欄只會往前走，跟步驟條的五格也不是同一組）：

- 腳本：已定稿，而且定稿之後沒改過
- 素材：有腳本表、有素材，而且每一列都不缺（「還缺 0」）
- 剪輯：有剪好的一版
- 驗證與輸出：驗證跑過，而且是最新的剪輯
- 版本與 mp4：輸出過 mp4

另外回傳 `has_footage`：剪輯頁要有素材才能開始（被擋時畫面帶去素材頁）。
只讀不改；某一步讀不出來就當作還沒做完，不讓整個清單壞掉。
"""

from __future__ import annotations

from pathlib import Path

from kuencut import cutting, footage, projects, script_room
from kuencut.formats import edit_list as edit_list_fmt
from kuencut.verify import report

STEPS = ("script", "footage", "cut", "verify", "versions")


def _safe(fn, default=False):
    try:
        return fn()
    except Exception:  # noqa: BLE001 — 步驟條只是顯示，任何一步讀不出來都當作還沒做完
        return default


def _script_done(folder: Path) -> bool:
    st = script_room.state(folder)
    return bool(st["finalized"] and not st["changed_since_final"])


def _footage(folder: Path) -> tuple[bool, bool]:
    st = footage.state(folder)
    has = bool(st["items"])
    done = st["has_sheet"] and has and bool(st["rows"]) and st["counts"]["missing"] == 0
    return done, has


def _cut_done(folder: Path) -> bool:
    return bool(cutting.load_cut(folder).get("result"))


def _verify_done(folder: Path) -> bool:
    name = edit_list_fmt.FILENAME
    if not (folder / name).exists():
        return False
    r = report.load_report(folder, name)
    return r is not None and not report.is_stale(folder, r)


def steps(folder: Path) -> dict:
    """{"script": bool, "footage": bool, "cut": bool, "verify": bool, "versions": bool, "has_footage": bool}"""
    folder = Path(folder)
    footage_done, has_footage = _safe(lambda: _footage(folder), (False, False))
    return {
        "script": _safe(lambda: _script_done(folder)),
        "footage": footage_done,
        "cut": _safe(lambda: _cut_done(folder)),
        "verify": _safe(lambda: _verify_done(folder)),
        "versions": _safe(lambda: projects.read_project(folder).stage == "export"),
        "has_footage": has_footage,
    }
