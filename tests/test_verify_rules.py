"""Reels 規則：用 LK-01 的範例剪輯清單＋腳本表。"""

from pathlib import Path

from kuencut.formats import edit_list, script_sheet
from kuencut.verify import rules

SAMPLES = Path(edit_list.__file__).parent / "samples"


def sample():
    return edit_list.load(SAMPLES / "edit_list.json"), script_sheet.load(SAMPLES / "script_sheet.json")


def kinds(issues):
    return sorted(i.kind for i in issues)


def test_sample_only_flags_length():
    el, sheet = sample()
    issues = rules.check_structure(el, sheet)
    # 範例片 13 秒：比建議的 15 秒短；結尾有「留言」、字幕都短、沒有黑畫面、順序照腳本
    assert kinds(issues) == [rules.LENGTH]
    assert "13.0 秒" in issues[0].problem


def test_long_line_is_flagged_at_its_second():
    el, sheet = sample()
    el.clips[2].subtitles[1].text = "每天只留一樣東西在桌上其他全部都收進抽屜裡面"
    issues = [i for i in rules.check_structure(el, sheet) if i.kind == rules.LINE]
    assert len(issues) == 1 and issues[0].seconds == 4.2


def test_text_width_counts_latin_as_half():
    assert rules.text_width("每天") == 2
    assert rules.text_width("ABCD") == 2


def test_missing_cta_and_late_subtitle_and_black_gap():
    el, sheet = sample()
    el.clips[4].subtitles[0].text = "這三個習慣"  # 原本的「試三天」「留言告訴我」都算請觀眾行動
    el.clips[4].subtitles[1].text = "就是今天的內容"
    el.clips[0].subtitles = []
    el.clips[3].timeline_in = 220  # 照片往後挪，210～220 格沒有畫面
    el.clips[4].timeline_in = 295
    for s in el.clips[4].subtitles:
        s.start += 10
        s.end += 10
    got = kinds(rules.check_structure(el, sheet))
    assert rules.CTA in got and rules.HOOK in got and rules.BLACK in got


def test_order_different_from_script_is_flagged():
    el, sheet = sample()
    el.clips[0].script_row, el.clips[2].script_row = 3, 1
    assert rules.ORDER in kinds(rules.check_structure(el, sheet))


def test_visible_segments_put_broll_and_photo_on_top():
    el, _ = sample()
    segs = [(a, b, c.id if c else None) for a, b, c in rules.visible_segments(el)]
    assert segs == [(0, 60, "c1"), (60, 120, "c2"), (120, 210, "c3"), (210, 285, "c4"), (285, 390, "c5")]


def test_hook_speech():
    el, _ = sample()
    assert rules.check_hook_speech(el, 0.4) == []
    assert "1.6 秒" in rules.check_hook_speech(el, 1.6)[0].problem
    assert "聽不到" in rules.check_hook_speech(el, None)[0].problem
