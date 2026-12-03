"""所有 kuencut 存檔共用的 JSON 讀寫：固定寫法，讀進來再存回去一字不差。

固定寫法：UTF-8（無 BOM）、中文原樣不跳脫、縮排 2 格、鍵照程式定義的順序、換行用 LF、檔尾一個換行。
寫檔先寫暫存檔再整個換上去，寫到一半當掉也不會留下半個檔。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


class FormatError(ValueError):
    """檔案內容不符合格式。訊息是給人看的白話中文。"""


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def read_json(path: Path) -> Any:
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        raise FormatError(f"找不到檔案：{path}") from None
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FormatError(f"檔案壞掉了，讀不出來：{path}（{exc}）") from None


def write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = dumps(data)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
