"""按「修正」：只改那一個問題對應的字幕時間，其他句子的剪點與字幕一律不動。"""

from __future__ import annotations

from pathlib import Path

from kuencut.formats import edit_list as edit_list_fmt
from kuencut.jsonfile import FormatError
from kuencut.verify.report import file_hash, load_report


class FixError(Exception):
    """給使用者看的白話錯誤。"""


def apply_fix(project: Path, edit_list_name: str, issue_id: str) -> str:
    """套用問題的修正，存回剪輯清單。回傳白話的「改了什麼」。"""
    project = Path(project)
    report = load_report(project, edit_list_name)
    if report is None:
        raise FixError("找不到驗證結果，請先重新驗證")
    el_path = project / report.edit_list
    if not el_path.exists() or file_hash(el_path) != report.edit_list_hash:
        raise FixError("剪輯在驗證之後改過了，請先重新驗證再修正")
    issue = next((i for i in report.issues if i.id == issue_id), None)
    if issue is None:
        raise FixError("這個問題已經不在了，請重新驗證")
    if not issue.fix:
        raise FixError("這個問題沒辦法自動修，要手動調整")
    try:
        el = edit_list_fmt.load(el_path)
    except FormatError as exc:
        raise FixError(f"剪輯清單讀不了：{exc}") from None
    fix = issue.fix
    clip = next((c for c in el.clips if c.id == fix["clip"]), None)
    if clip is None or not 0 <= fix["subtitle"] < len(clip.subtitles):
        raise FixError("找不到這句字幕，請重新驗證")
    sub = clip.subtitles[fix["subtitle"]]
    before = (sub.start, sub.end)
    sub.start, sub.end = int(fix["start"]), int(fix["end"])
    prev = fix.get("previous")
    if prev:
        pclip = next((c for c in el.clips if c.id == prev["clip"]), None)
        if pclip is None or not 0 <= prev["subtitle"] < len(pclip.subtitles):
            raise FixError("找不到前一句字幕，請重新驗證")
        pclip.subtitles[prev["subtitle"]].end = int(prev["end"])
    try:
        edit_list_fmt.save(el, el_path)  # save 會再檢查一次格式（字幕要在這一段範圍內、結束晚於開始）
    except FormatError as exc:
        raise FixError(f"這個修正放不進去：{exc}") from None
    moved = el.frames_to_seconds(sub.start - before[0])
    return f"「{sub.text}」{'提早' if moved < 0 else '延後'} {abs(moved):.2f} 秒"
