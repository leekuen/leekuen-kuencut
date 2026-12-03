"""驗證結果：每個問題一行（第幾秒、什麼問題、建議怎麼改、能不能自動修）。

存在專案資料夾 `verify/<剪輯清單檔名>.json`。這是 LK-05 自己的檔，不是共用格式；
LK-06 讀它時用 `load_report()`，不要直接讀 JSON。
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from kuencut import jsonfile

FORMAT_ID = "kuencut.verify_report"
VERSION = 1
DIRNAME = "verify"


@dataclass
class Issue:
    id: str  # 同一個問題每次驗證都是同一個代號（例：sub-sync:c3:2）
    kind: str  # 問題種類（見 rules／subtitles 裡的常數）
    seconds: float  # 在時間軸第幾秒
    problem: str  # 什麼問題（白話）
    suggestion: str  # 建議怎麼改（白話）
    source: str = "rule"  # rule：規則檢查；claude：Claude 評語
    fix: dict | None = None  # 能自動修的才有：{"clip": 段代號, "subtitle": 第幾句（0 起）, "start": 新開始格, "end": 新結束格}


@dataclass
class Review:
    summary: str = ""  # Claude 的白話評語
    error: str = ""  # 沒拿到評語時的白話原因


@dataclass
class Report:
    edit_list: str  # 剪輯清單檔名（相對專案資料夾）
    edit_list_hash: str  # 驗證當時剪輯清單內容的指紋；之後剪輯清單改了就是「過期」
    media: str  # 驗證的是哪支影片；空字串＝照剪輯清單把素材拼回來驗
    created: str
    duration: float
    issues: list[Issue] = field(default_factory=list)
    review: Review = field(default_factory=Review)
    notes: list[str] = field(default_factory=list)  # 沒驗到的部分（白話），例：找不到某個素材


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def report_path(project: Path, edit_list_name: str) -> Path:
    return Path(project) / DIRNAME / (Path(edit_list_name).stem + ".json")


def to_dict(r: Report) -> dict:
    return {"format": FORMAT_ID, "version": VERSION, **asdict(r)}


def save_report(project: Path, r: Report) -> None:
    jsonfile.write_json(report_path(project, r.edit_list), to_dict(r))


def load_report(project: Path, edit_list_name: str) -> Report | None:
    path = report_path(project, edit_list_name)
    if not path.exists():
        return None
    try:
        data = jsonfile.read_json(path)
        if data.get("format") != FORMAT_ID or data.get("version") != VERSION:
            return None
        return Report(
            edit_list=data["edit_list"],
            edit_list_hash=data["edit_list_hash"],
            media=data["media"],
            created=data["created"],
            duration=float(data["duration"]),
            issues=[Issue(**i) for i in data["issues"]],
            review=Review(**data["review"]),
            notes=list(data["notes"]),
        )
    except (jsonfile.FormatError, KeyError, TypeError, AttributeError):
        return None


def is_stale(project: Path, r: Report) -> bool:
    """剪輯清單在驗證之後被改過（或不見了）。"""
    path = Path(project) / r.edit_list
    return not path.exists() or file_hash(path) != r.edit_list_hash
