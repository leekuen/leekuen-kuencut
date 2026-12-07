"""kuencut.bat 的 rem 註解只能寫英文（LK-12）。

為什麼：chcp 65001 之後，cmd 讀長的中文註解會讀錯位置，把半行註解當指令跑
（2026-12-07 使用者雙擊時出現「'升級），還是壞的…' is not recognized」）。echo 的中文訊息不受影響。
"""

from pathlib import Path

BAT = Path(__file__).resolve().parents[1] / "kuencut.bat"


def test_rem_lines_after_chcp_are_ascii():
    lines = BAT.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.lower().startswith("chcp"))
    bad = [line for line in lines[start:] if line.strip().lower().startswith(("rem", "::")) and not line.isascii()]
    assert bad == []


def test_crlf_line_endings():
    assert b"\r\n" in BAT.read_bytes() and b"\n" not in BAT.read_bytes().replace(b"\r\n", b"")
