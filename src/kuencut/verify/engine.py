"""跑一次完整的二次驗證，以及輸出前的提醒。"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from kuencut import cards
from kuencut import transcribe as footage_transcribe
from kuencut.formats import edit_list as edit_list_fmt
from kuencut.formats import script_sheet as script_sheet_fmt
from kuencut.formats.edit_list import EditList
from kuencut.jsonfile import FormatError
from kuencut.verify import media, review, rules, subtitles
from kuencut.verify.report import DIRNAME, Report, file_hash, is_stale, load_report, save_report
from kuencut.verify.transcribe import Transcriber, cached_transcribe

Progress = Callable[[str], None]


class VerifyError(Exception):
    """給使用者看的白話錯誤（整個驗證跑不下去時）。"""


def _check_name(edit_list_name: str) -> str:
    p = Path(edit_list_name)
    if p.is_absolute() or ".." in p.parts or p.suffix != ".json" or "\\" in edit_list_name:
        raise VerifyError("剪輯清單的檔名不對")
    return p.as_posix()


def _minus_motion(a: float, b: float, motion: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """把畫面停住的區間扣掉圖卡在動的時間（LK-10：有圖卡在動就不算停住），留下還是超過 2 秒的。"""
    pieces = [(a, b)]
    for m0, m1 in motion:
        nxt = []
        for p0, p1 in pieces:
            if m1 <= p0 or m0 >= p1:
                nxt.append((p0, p1))
                continue
            if m0 > p0:
                nxt.append((p0, m0))
            if m1 < p1:
                nxt.append((m1, p1))
        pieces = nxt
    return [(p0, p1) for p0, p1 in pieces if p1 - p0 >= rules.STATIC_SECONDS]


def _static_from_clips(project: Path, el: EditList) -> tuple[list, list[str]]:
    """沒有成品影片時：看每一段觀眾看得到的素材範圍有沒有靜止超過 2 秒（圖卡在動的時間不算停住）。"""
    issues, notes = [], []
    motion = cards.motion_spans(el, cards.placed_for(project, el))
    for a, b, clip in rules.visible_segments(el):
        if clip is None or el.frames_to_seconds(b - a) < rules.STATIC_SECONDS:
            continue
        start_s, end_s = el.frames_to_seconds(a), el.frames_to_seconds(b)
        if clip.track == "photo":
            issues += [rules.static_issue(el, s, e, "：這段是照片") for s, e in _minus_motion(start_s, end_s, motion)]
            continue
        src = project / clip.source
        if not src.exists():
            notes.append(f"找不到素材 {clip.source}，這段沒檢查畫面")
            continue
        offset = el.frames_to_seconds(clip.source_in + (a - clip.timeline_in))
        try:
            spans = media.freeze_spans(src, start=offset, duration=end_s - start_s, min_seconds=rules.STATIC_SECONDS)
        except media.MediaError as exc:
            notes.append(str(exc))
            continue
        issues += [rules.static_issue(el, s2, e2) for s, e in spans
                   for s2, e2 in _minus_motion(start_s + s, start_s + e, motion)]
    return issues, notes


def run_verification(
    project: Path,
    edit_list_name: str = edit_list_fmt.FILENAME,
    *,
    media_file: str = "",
    transcriber: Transcriber | None = None,
    asker: review.Asker | None = None,
    progress: Progress | None = None,
    threshold: float = subtitles.DEFAULT_THRESHOLD,
) -> Report:
    """驗證一份剪輯清單。media_file（相對專案資料夾）有給就驗那支成品影片，沒給就照剪輯清單把素材拼回來驗。"""
    project = Path(project)
    say = progress or (lambda _msg: None)
    name = _check_name(edit_list_name)
    el_path = project / name
    try:
        el = edit_list_fmt.load(el_path)
    except FormatError as exc:
        raise VerifyError(f"剪輯清單讀不了：{exc}") from None
    if not el.clips:
        raise VerifyError("剪輯清單是空的，沒有東西可以驗證")
    sheet = None
    notes: list[str] = []
    sheet_path = project / script_sheet_fmt.FILENAME
    if sheet_path.exists():
        try:
            sheet = script_sheet_fmt.load(sheet_path)
        except FormatError as exc:
            notes.append(f"腳本表讀不了（{exc}），這次沒對照腳本")
    else:
        notes.append("還沒有腳本表，這次沒對照腳本")
    el_hash = file_hash(el_path)
    cache_dir = project / DIRNAME / "cache"
    total_s = el.frames_to_seconds(max(c.timeline_out for c in el.clips))

    issues = rules.check_structure(el, sheet)

    with tempfile.TemporaryDirectory(prefix="kuencut-verify-") as tmp:
        wav = Path(tmp) / "cut.wav"
        media_path = None
        if media_file:
            media_path = project / _check_media(media_file)
            if not media_path.exists():
                raise VerifyError(f"找不到要驗證的影片：{media_file}")
            say("抽出影片的聲音")
            try:
                media.extract_audio(media_path, wav)
            except media.MediaError as exc:
                raise VerifyError(str(exc)) from None
        else:
            say("照剪輯清單拼回成品的聲音")
            try:
                notes += media.build_cut_audio(project, el, wav)
            except media.MediaError as exc:
                raise VerifyError(str(exc)) from None

        say("重新轉一次逐字稿")
        # 提示詞跟素材轉逐字稿同一套：一句固定的繁體中文＋腳本裡的英文專有名詞。
        # 不能把腳本整段塞進去——實測真實的 2 分鐘成品只轉出 60 個字（模型以為講過了就跳過），9 成字幕被誤標「沒講到」。
        prompt = footage_transcribe.prompt_for([r.line for r in sheet.rows if r.line] if sheet else [])
        try:
            words = cached_transcribe(wav, prompt, cache_dir, transcriber)
        except Exception as exc:  # noqa: BLE001 — 轉逐字稿失敗也要把其他檢查交出去
            words = []
            hint = str(exc) if "pip install" in str(exc) else "可能少裝了元件，或電腦太忙，重新驗證一次看看"
            notes.append(f"字幕沒有對過：轉逐字稿失敗（{hint}）")
        envelope = media.energy_envelope(wav)

        if words:
            say("逐句對字幕")
            issues += subtitles.check(el, words, envelope, threshold)
            issues += rules.check_hook_speech(el, subtitles.first_sound(envelope))
        elif not any("轉逐字稿失敗" in n for n in notes):
            issues += rules.check_hook_speech(el, None)

        say("檢查畫面有沒有停住")
        if media_path is not None:
            try:
                motion = cards.motion_spans(el, cards.placed_for(project, el))
                issues += [rules.static_issue(el, s2, e2) for s, e in
                           media.freeze_spans(media_path, min_seconds=rules.STATIC_SECONDS)
                           for s2, e2 in _minus_motion(s, e, motion)]
            except media.MediaError as exc:
                notes.append(str(exc))
        else:
            more, n2 = _static_from_clips(project, el)
            issues += more
            notes += n2

    say("請 Claude 看內容")
    rv, claude_issues = review.review(el, sheet, words, issues, cache_dir=cache_dir, project=project, asker=asker)
    issues += claude_issues
    issues.sort(key=lambda i: (i.seconds, i.source != "rule"))

    report = Report(
        edit_list=name, edit_list_hash=el_hash, media=media_file, created=datetime.now().isoformat(timespec="seconds"),
        duration=round(total_s, 2), issues=issues, review=rv, notes=notes,
    )
    save_report(project, report)
    say("完成")
    return report


def _check_media(media_file: str) -> str:
    p = Path(media_file)
    if p.is_absolute() or ".." in p.parts or ":" in media_file:
        raise VerifyError("要驗證的影片要放在專案資料夾裡")
    return p.as_posix()


def export_reminder(project: Path, edit_list_name: str = edit_list_fmt.FILENAME) -> dict:
    """輸出前要不要提醒：有未處理的問題、或還沒驗證／改過之後沒重新驗證。只提醒，不擋。"""
    report = load_report(Path(project), _check_name(edit_list_name))
    if report is None:
        return {"remind": True, "state": "unverified", "count": 0,
                "message": "這個版本還沒做過二次驗證，字幕對不對得上、節奏有沒有問題都還不知道。"}
    if is_stale(Path(project), report):
        return {"remind": True, "state": "stale", "count": len(report.issues),
                "message": "剪輯在上次驗證之後改過了，上次的驗證結果可能不準。"}
    if report.issues or report.notes:
        rule = sum(1 for i in report.issues if i.source != "claude")
        claude = len(report.issues) - rule
        parts = ([f"{rule} 個問題"] if rule else []) + ([f"Claude 的 {claude} 點建議"] if claude else [])
        msg = f"上次驗證還有 {'、'.join(parts)}。" if parts else ""
        if report.notes:
            msg += f"另外有 {len(report.notes)} 項沒驗到（例如：{report.notes[0]}）。"
        return {"remind": True, "state": "issues", "count": len(report.issues), "message": msg}
    return {"remind": False, "state": "clean", "count": 0, "message": ""}
