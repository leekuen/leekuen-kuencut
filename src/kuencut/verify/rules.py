"""Reels 節奏與敘事規則（只看剪輯清單、腳本表與量到的數字，不用 Claude）。

規則與門檻（使用者 2026-12-03 拍板的項目）：
- 開頭：第 1 秒內要有人開口、前 3 秒要有字幕（「開場不能沒聲音沒字幕」）。
- 靜止畫面：畫面完全沒變超過 2 秒。
- 字幕一行太長：超過 16 個字寬（直式 1080 寬、@kuenatwork 字幕字級約 58，一行約放 16 個中文字；英數算半個）。
- 結構：開頭吸引 → 主體 → 結尾行動；結尾最後幾句要請觀眾做一件事（留言、收藏、追蹤…）。
- 全長：建議 15～90 秒。
"""

from __future__ import annotations

import unicodedata

from kuencut.formats.edit_list import EditList, missing_script_rows
from kuencut.formats.script_sheet import ScriptSheet
from kuencut.verify.report import Issue

HOOK_SPEECH_BY = 1.0  # 秒
HOOK_WINDOW = 3.0
STATIC_SECONDS = 2.0
LINE_MAX_WIDTH = 16
LENGTH_RANGE = (15.0, 90.0)
CTA_WINDOW = 6.0  # 最後幾秒內要有請觀眾行動的話
CTA_WORDS = ("留言", "追蹤", "關注", "訂閱", "分享", "收藏", "存起來", "按讚", "點讚", "私訊", "連結", "告訴我", "試試", "試三天",
             "試一次", "tag", "標記", "傳給", "下一集", "跟我說")

HOOK = "hook"
STATIC = "static_frame"
BLACK = "black_gap"
LINE = "line_too_long"
CTA = "no_cta"
ORDER = "script_order"
LENGTH = "length"
MISSING_ROW = "missing_script_row"

_PRIORITY = {"photo": 3, "broll": 2, "narration": 1}  # 疊在最上面、觀眾看得到的那一軌


def text_width(text: str) -> float:
    width = 0.0
    for ch in text:
        if ch.isspace():
            width += 0.5
        elif unicodedata.east_asian_width(ch) in ("W", "F"):
            width += 1
        else:
            width += 0.5
    return width


def visible_segments(el: EditList) -> list[tuple[int, int, object]]:
    """時間軸上每一段「觀眾看得到的是哪一段素材」：(開始格, 結束格, 那一段 Clip 或 None＝沒有畫面)。"""
    total = max((c.timeline_out for c in el.clips), default=0)
    cuts = sorted({0, total, *(c.timeline_in for c in el.clips), *(c.timeline_out for c in el.clips)})
    segs: list[tuple[int, int, object]] = []
    for a, b in zip(cuts, cuts[1:], strict=False):
        if b <= a:
            continue
        on = [c for c in el.clips if c.timeline_in <= a and c.timeline_out >= b]
        top = max(on, key=lambda c: (_PRIORITY[c.track], c.timeline_in), default=None)
        if segs and segs[-1][2] is top and segs[-1][1] == a:
            segs[-1] = (segs[-1][0], b, top)
        else:
            segs.append((a, b, top))
    return segs


def _sec(el: EditList, frames: int) -> float:
    return round(el.frames_to_seconds(frames), 2)


def check_structure(el: EditList, sheet: ScriptSheet | None) -> list[Issue]:
    issues: list[Issue] = []
    total_s = el.frames_to_seconds(max((c.timeline_out for c in el.clips), default=0))

    # 開頭：字幕
    subs = sorted((s for c in el.clips for s in c.subtitles), key=lambda s: s.start)
    if not subs or el.frames_to_seconds(subs[0].start) >= HOOK_WINDOW:
        issues.append(Issue(
            id="hook:no-subtitle", kind=HOOK, seconds=0.0,
            problem="前 3 秒沒有字幕，靜音滑過的人不知道這支在講什麼",
            suggestion="讓第一句話的字幕在 0.5 秒內出現",
        ))

    # 字幕一行太長
    for c in el.clips:
        for i, s in enumerate(c.subtitles):
            w = text_width(s.text)
            if w > LINE_MAX_WIDTH:
                issues.append(Issue(
                    id=f"line:{c.id}:{i}", kind=LINE, seconds=_sec(el, s.start),
                    problem=f"字幕一行太長（約 {w:g} 個字）：「{s.text}」，手機上會太擠或被切成兩行",
                    suggestion=f"拆成兩句，每句 {LINE_MAX_WIDTH} 個字以內",
                ))

    # 黑畫面（時間軸上沒有任何畫面）
    for a, b, top in visible_segments(el):
        if top is None:
            issues.append(Issue(
                id=f"black:{a}", kind=BLACK, seconds=_sec(el, a),
                problem=f"{_sec(el, a):g}～{_sec(el, b):g} 秒沒有任何畫面，會是黑的",
                suggestion="補一段 B-roll，或把前後接起來",
            ))

    # 結尾行動
    if subs:
        tail = [s.text for s in subs if el.frames_to_seconds(s.end) > total_s - CTA_WINDOW]
        if not any(w in t.lower() for t in tail for w in CTA_WORDS):
            issues.append(Issue(
                id="cta:none", kind=CTA, seconds=round(max(total_s - CTA_WINDOW, 0), 2),
                problem="結尾沒有請觀眾做一件事，看完就滑走了",
                suggestion="最後一句加上一個行動，例如「留言告訴我…」「先收藏起來」「追蹤看下一集」",
            ))

    # 全長
    lo, hi = LENGTH_RANGE
    if total_s < lo or total_s > hi:
        issues.append(Issue(
            id="length", kind=LENGTH, seconds=0.0,
            problem=(f"全片 {total_s:.1f} 秒，比建議的 {lo:g}～{hi:g} 秒短" if total_s < lo
                     else f"全片 {total_s:.1f} 秒，超過建議的 {lo:g}～{hi:g} 秒"),
            suggestion="補一個重點或例子讓內容完整" if total_s < lo else "砍掉最弱的一段，或拆成兩支",
        ))

    if sheet is not None:
        rows = {r.row: r for r in sheet.rows}
        for n in missing_script_rows(el, sheet):
            clip = next(c for c in el.clips if c.script_row == n)
            issues.append(Issue(
                id=f"row:{n}", kind=MISSING_ROW, seconds=_sec(el, clip.timeline_in),
                problem=f"這段對應的是腳本表第 {n} 列，但腳本表沒有這一列",
                suggestion="重新產生剪輯，或回腳本表確認",
            ))
        # 段落順序要照腳本表（開頭吸引 → 主體 → 結尾）
        seen = []
        for c in sorted(el.clips, key=lambda c: c.timeline_in):
            if c.track == "narration" and c.script_row in rows:
                seen.append(c)
        for prev, cur in zip(seen, seen[1:], strict=False):
            if cur.script_row < prev.script_row:
                issues.append(Issue(
                    id=f"order:{cur.id}", kind=ORDER, seconds=_sec(el, cur.timeline_in),
                    problem=(f"這裡講的是腳本表第 {cur.script_row} 列（{rows[cur.script_row].section}），"
                             f"卻排在第 {prev.script_row} 列（{rows[prev.script_row].section}）後面，順序和腳本不同"),
                    suggestion="確認是不是故意調換；不是的話照腳本順序排回來",
                ))
                break
    return issues


def check_hook_speech(el: EditList, onset: float | None) -> list[Issue]:
    """第一句話太晚開口。onset＝成品聲音裡第一次開口的秒數（None＝整支沒聲音）。"""
    if onset is not None and onset <= HOOK_SPEECH_BY:
        return []
    when = "整支都聽不到人聲" if onset is None else f"開頭 {onset:.1f} 秒都沒人說話"
    return [Issue(
        id="hook:silent", kind=HOOK, seconds=0.0,
        problem=f"{when}，前 3 秒抓不住人",
        suggestion="把開頭的空白剪掉，讓第一句話在 1 秒內開口",
    )]


def static_issue(el: EditList, start_s: float, end_s: float, what: str = "") -> Issue:
    return Issue(
        id=f"static:{round(start_s * 10)}", kind=STATIC, seconds=round(start_s, 2),
        problem=f"{start_s:.1f}～{end_s:.1f} 秒畫面完全沒變（{end_s - start_s:.1f} 秒）{what}",
        suggestion="縮到 2 秒內，或換一個 B-roll、加慢慢推近的效果",
    )
