"""腳本表（共用格式，LK-02 寫、LK-03／04／05 讀）。

存在專案資料夾根目錄的 `script_sheet.json`。欄位定義與範例見 `docs/FORMATS.md`；
範例檔：`kuencut/formats/samples/script_sheet.json`。改格式要 bump VERSION 並通知其他條開發線。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kuencut import jsonfile
from kuencut.formats import _schema as s

FORMAT_ID = "kuencut.script_sheet"
VERSION = 1
FILENAME = "script_sheet.json"

# 畫面類型：口播／B-roll／照片（剪輯清單的軌道用同一組值）
SHOT_TYPES = ("narration", "broll", "photo")

_HEADER_KEYS = ("format", "version", "title", "rows")
_ROW_KEYS = ("row", "section", "line", "shot_type", "shooting_tip", "est_seconds", "presentation")


@dataclass
class ScriptRow:
    row: int  # 第幾列，從 1 開始連號；剪輯清單的 script_row 對應這個數字
    section: str  # 段落（例：開場、重點一、結尾）
    line: str  # 台詞；沒有台詞的畫面寫空字串
    shot_type: str  # 畫面類型，SHOT_TYPES 其中之一
    shooting_tip: str  # 拍攝建議
    est_seconds: int | float  # 預估秒數
    presentation: str  # 呈現建議（字幕強調、轉場、圖卡…）


@dataclass
class ScriptSheet:
    title: str
    rows: list[ScriptRow] = field(default_factory=list)

    def total_seconds(self) -> float:
        return float(sum(r.est_seconds for r in self.rows))


def from_dict(data: Any) -> ScriptSheet:
    obj = s.expect_header(data, FORMAT_ID, VERSION, _HEADER_KEYS)
    title = s.expect_str(obj["title"], "片名（title）")
    rows = []
    for i, raw in enumerate(s.expect_list(obj["rows"], "rows"), start=1):
        where = f"腳本表第 {i} 列"
        r = s.expect_object(raw, where, _ROW_KEYS)
        row_no = s.expect_int(r["row"], f"{where} 的列號（row）", minimum=1)
        if row_no != i:
            raise FormatError(f"{where} 的列號寫成 {row_no}，列號要從 1 開始連號")
        rows.append(
            ScriptRow(
                row=row_no,
                section=s.expect_str(r["section"], f"{where} 的段落（section）"),
                line=s.expect_str(r["line"], f"{where} 的台詞（line）"),
                shot_type=s.expect_choice(r["shot_type"], f"{where} 的畫面類型（shot_type）", SHOT_TYPES),
                shooting_tip=s.expect_str(r["shooting_tip"], f"{where} 的拍攝建議（shooting_tip）"),
                est_seconds=s.expect_number(r["est_seconds"], f"{where} 的預估秒數（est_seconds）", minimum=0),
                presentation=s.expect_str(r["presentation"], f"{where} 的呈現建議（presentation）"),
            )
        )
    return ScriptSheet(title=title, rows=rows)


def to_dict(sheet: ScriptSheet) -> dict:
    # 寫出前先走一次檢查，不讓壞資料落地
    data = {
        "format": FORMAT_ID,
        "version": VERSION,
        "title": sheet.title,
        "rows": [{k: getattr(r, k) for k in _ROW_KEYS} for r in sheet.rows],
    }
    from_dict(data)
    return data


def load(path: Path) -> ScriptSheet:
    return from_dict(jsonfile.read_json(path))


def save(sheet: ScriptSheet, path: Path) -> None:
    jsonfile.write_json(path, to_dict(sheet))


FormatError = jsonfile.FormatError
