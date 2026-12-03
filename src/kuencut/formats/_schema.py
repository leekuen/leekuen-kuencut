"""共用格式的欄位檢查小工具：錯誤訊息講清楚是哪一列、哪一欄。"""

from __future__ import annotations

from typing import Any

from kuencut.jsonfile import FormatError


def expect_object(value: Any, where: str, keys: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise FormatError(f"{where} 應該是一組欄位")
    missing = [k for k in keys if k not in value]
    if missing:
        raise FormatError(f"{where} 少了欄位：{'、'.join(missing)}")
    extra = [k for k in value if k not in keys]
    if extra:
        raise FormatError(f"{where} 有不認得的欄位：{'、'.join(extra)}（格式要改，先改程式與文件）")
    return value


def expect_str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise FormatError(f"{where} 應該是文字")
    return value


def expect_int(value: Any, where: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FormatError(f"{where} 應該是整數")
    if minimum is not None and value < minimum:
        raise FormatError(f"{where} 不能小於 {minimum}")
    return value


def expect_number(value: Any, where: str, *, minimum: float | None = None) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FormatError(f"{where} 應該是數字")
    if minimum is not None and value < minimum:
        raise FormatError(f"{where} 不能小於 {minimum}")
    return value


def expect_choice(value: Any, where: str, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise FormatError(f"{where} 只能是 {'、'.join(choices)} 其中之一")
    return value


def expect_list(value: Any, where: str) -> list:
    if not isinstance(value, list):
        raise FormatError(f"{where} 應該是一個清單")
    return value


def expect_header(data: Any, format_id: str, version: int, keys: tuple[str, ...]) -> dict:
    obj = expect_object(data, "檔案", keys)
    if obj["format"] != format_id:
        raise FormatError(f"這不是 {format_id} 檔（format 寫的是 {obj['format']!r}）")
    if obj["version"] != version:
        raise FormatError(f"{format_id} 第 {obj['version']} 版看不懂，這個程式只認第 {version} 版")
    return obj
