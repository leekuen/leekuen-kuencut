"""燒進 mp4 的字幕（ASS）時間要落在格上：第 N 格開始的字幕，第 N 格就要出現，不能晚一格。

ASS 的時間只到百分之一秒，30 格/秒的格不一定剛好是整數百分秒；四捨五入會進位到格的後面，
字幕就晚一格出現，跟 Resolve 的 SRT／時間軸檔差一格（LK-07 對照真實片時抓到：94 句裡約 1/3 晚一格）。
"""
from fractions import Fraction

from kuencut import render

FPS = Fraction(30)


def _cs(ts: str) -> int:
    h, m, rest = ts.split(":")
    s, cs = rest.split(".")
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 100 + int(cs)


def test_subtitle_time_never_lands_after_its_frame():
    for frame in range(0, 3000):
        t = Fraction(_cs(render._ts(frame, FPS)), 100)
        frame_time = Fraction(frame) / FPS
        if frame:  # 留至少 5 毫秒：字幕濾鏡比時間有小數誤差，剛好壓在格上會被當成還沒到
            assert t <= frame_time - Fraction(5, 1000), frame  # 那一格就看得到
        assert t > frame_time - 1 / FPS, frame            # 前一格還看不到


def test_subtitle_time_for_ntsc_rate():
    fps = Fraction(30000, 1001)
    for frame in range(0, 3000):
        t = Fraction(_cs(render._ts(frame, fps)), 100)
        assert Fraction(frame) / fps - 1 / fps < t <= max(Fraction(0), Fraction(frame) / fps - Fraction(5, 1000)), frame
