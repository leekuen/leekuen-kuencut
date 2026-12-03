"""剪輯清單（共用格式，LK-04 寫、LK-05／06／07 讀）。

存在專案資料夾根目錄的 `edit_list.json`。欄位定義與範例見 `docs/FORMATS.md`；
範例檔：`kuencut/formats/samples/edit_list.json`。改格式要 bump VERSION 並通知其他條開發線。

時間一律用「格」（整數），不用秒，避免小數誤差；所有格數都用本檔 fps_num/fps_den 這個時間軸格率算：
- source_in／source_out：從素材開頭算第幾格到第幾格（含頭不含尾）；素材格率不同也換算成時間軸格數。
- timeline_in、字幕 start／end：時間軸上的第幾格。
- 照片沒有格可言：source_in 寫 0，source_out 寫它在時間軸上要停留的格數。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any

from kuencut import jsonfile
from kuencut.formats import _schema as s
from kuencut.formats.script_sheet import SHOT_TYPES, ScriptSheet

FORMAT_ID = "kuencut.edit_list"
VERSION = 1
FILENAME = "edit_list.json"

TRACKS = SHOT_TYPES  # 口播（narration）／B-roll（broll）／照片（photo）

_HEADER_KEYS = ("format", "version", "fps_num", "fps_den", "width", "height", "clips")
_CLIP_KEYS = (
    "id", "track", "source", "source_in", "source_out", "timeline_in", "script_row", "subtitles",
)
_SUB_KEYS = ("text", "start", "end")


@dataclass
class Subtitle:
    text: str
    start: int  # 時間軸格數（含）
    end: int  # 時間軸格數（不含）


@dataclass
class Clip:
    id: str  # 這一段的代號，整份清單不重複
    track: str  # TRACKS 其中之一
    source: str  # 素材檔，相對專案資料夾的路徑，用 / 分隔
    source_in: int
    source_out: int
    timeline_in: int
    script_row: int | None  # 對應腳本表第幾列；沒有對應寫 null
    subtitles: list[Subtitle] = field(default_factory=list)

    @property
    def length(self) -> int:
        return self.source_out - self.source_in

    @property
    def timeline_out(self) -> int:
        return self.timeline_in + self.length


@dataclass
class EditList:
    fps_num: int
    fps_den: int
    width: int
    height: int
    clips: list[Clip] = field(default_factory=list)

    @property
    def fps(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    def frames_to_seconds(self, frames: int) -> float:
        return float(frames / self.fps)

    def seconds_to_frames(self, seconds: float) -> int:
        return round(Fraction(seconds).limit_denominator(1_000_000) * self.fps)


def _check_source(value: Any, where: str) -> str:
    src = s.expect_str(value, where)
    p = PurePosixPath(src)
    if not src or "\\" in src or p.is_absolute() or ":" in src or ".." in p.parts:
        raise FormatError(f"{where} 要寫專案資料夾裡的相對路徑、用 / 分隔（例：footage/A001.mp4），現在是 {src!r}")
    return src


def from_dict(data: Any) -> EditList:
    obj = s.expect_header(data, FORMAT_ID, VERSION, _HEADER_KEYS)
    el = EditList(
        fps_num=s.expect_int(obj["fps_num"], "格率分子（fps_num）", minimum=1),
        fps_den=s.expect_int(obj["fps_den"], "格率分母（fps_den）", minimum=1),
        width=s.expect_int(obj["width"], "畫面寬（width）", minimum=1),
        height=s.expect_int(obj["height"], "畫面高（height）", minimum=1),
    )
    seen: set[str] = set()
    for i, raw in enumerate(s.expect_list(obj["clips"], "clips"), start=1):
        where = f"剪輯清單第 {i} 段"
        c = s.expect_object(raw, where, _CLIP_KEYS)
        clip_id = s.expect_str(c["id"], f"{where} 的代號（id）")
        if not clip_id:
            raise FormatError(f"{where} 的代號（id）不能是空的")
        if clip_id in seen:
            raise FormatError(f"{where} 的代號 {clip_id!r} 重複了")
        seen.add(clip_id)
        where = f"剪輯清單第 {i} 段（{clip_id}）"
        source_in = s.expect_int(c["source_in"], f"{where} 的素材起點（source_in）", minimum=0)
        source_out = s.expect_int(c["source_out"], f"{where} 的素材終點（source_out）", minimum=0)
        if source_out <= source_in:
            raise FormatError(f"{where} 的素材終點要大於起點")
        script_row = c["script_row"]
        if script_row is not None:
            script_row = s.expect_int(script_row, f"{where} 的腳本列（script_row）", minimum=1)
        clip = Clip(
            id=clip_id,
            track=s.expect_choice(c["track"], f"{where} 的軌道（track）", TRACKS),
            source=_check_source(c["source"], f"{where} 的素材（source）"),
            source_in=source_in,
            source_out=source_out,
            timeline_in=s.expect_int(c["timeline_in"], f"{where} 的時間軸位置（timeline_in）", minimum=0),
            script_row=script_row,
        )
        for j, sraw in enumerate(s.expect_list(c["subtitles"], f"{where} 的字幕"), start=1):
            swhere = f"{where} 的第 {j} 句字幕"
            sub = s.expect_object(sraw, swhere, _SUB_KEYS)
            start = s.expect_int(sub["start"], f"{swhere} 的開始（start）", minimum=0)
            end = s.expect_int(sub["end"], f"{swhere} 的結束（end）", minimum=0)
            if end <= start:
                raise FormatError(f"{swhere} 的結束要晚於開始")
            if start < clip.timeline_in or end > clip.timeline_out:
                raise FormatError(f"{swhere} 超出這一段在時間軸上的範圍（{clip.timeline_in}～{clip.timeline_out} 格）")
            clip.subtitles.append(Subtitle(text=s.expect_str(sub["text"], f"{swhere} 的文字"), start=start, end=end))
        el.clips.append(clip)
    return el


def to_dict(el: EditList) -> dict:
    data = {
        "format": FORMAT_ID,
        "version": VERSION,
        "fps_num": el.fps_num,
        "fps_den": el.fps_den,
        "width": el.width,
        "height": el.height,
        "clips": [
            {
                **{k: getattr(c, k) for k in _CLIP_KEYS if k != "subtitles"},
                "subtitles": [{k: getattr(sub, k) for k in _SUB_KEYS} for sub in c.subtitles],
            }
            for c in el.clips
        ],
    }
    from_dict(data)
    return data


def missing_script_rows(el: EditList, sheet: ScriptSheet) -> list[int]:
    """剪輯清單引用了、但腳本表沒有的列號（給驗證步驟用）。"""
    existing = {r.row for r in sheet.rows}
    return sorted({c.script_row for c in el.clips if c.script_row is not None and c.script_row not in existing})


def load(path: Path) -> EditList:
    return from_dict(jsonfile.read_json(path))


def save(el: EditList, path: Path) -> None:
    jsonfile.write_json(path, to_dict(el))


FormatError = jsonfile.FormatError
