"""字幕對齊：偏移超過 0.1 秒的那一句要在正確的秒數被標出，其他句不能誤報；字不一樣要另外標。"""

from kuencut.formats.edit_list import Clip, EditList, Subtitle
from kuencut.verify import subtitles
from kuencut.verify.transcribe import Word


def make_el(sub2_start=45):
    return EditList(fps_num=30, fps_den=1, width=1080, height=1920, clips=[
        Clip(id="c1", track="narration", source="footage/A001.mp4", source_in=0, source_out=120, timeline_in=0, script_row=1,
             subtitles=[Subtitle("你的桌面是不是", 3, sub2_start), Subtitle("每天下班都長這樣？", sub2_start, 120)]),
        Clip(id="c2", track="narration", source="footage/A002.mp4", source_in=0, source_out=90, timeline_in=120, script_row=2,
             subtitles=[Subtitle("試三天", 123, 150), Subtitle("留言告訴我", 150, 210)]),
    ])


def spoken():
    # 實際開口時間：0.1、1.5、4.1、5.0 秒（字幕在 3、45、123、150 格＝0.1、1.5、4.1、5.0 秒）
    return [
        Word("你的", 0.10, 0.40), Word("桌面", 0.40, 0.80), Word("是不是", 0.80, 1.30),
        Word("每天", 1.50, 1.80), Word("下班", 1.80, 2.20), Word("都長這樣", 2.20, 3.00),
        Word("試", 4.10, 4.30), Word("三天", 4.30, 4.80),
        Word("留言", 5.00, 5.40), Word("告訴我", 5.40, 6.00),
    ]


def test_aligned_subtitles_have_no_issues():
    assert subtitles.check(make_el(), spoken()) == []


def test_shifted_subtitle_is_flagged_at_its_second_with_fix():
    el = make_el(sub2_start=54)  # 往後偏 0.3 秒
    issues = subtitles.check(el, spoken())
    assert [i.id for i in issues] == ["sub-sync:c1:1"]
    issue = issues[0]
    assert issue.kind == subtitles.SYNC
    assert issue.seconds == 1.8
    assert "晚 0.30 秒" in issue.problem and "每天下班都長這樣" in issue.problem
    # 前一句結尾貼著這句：交界一起移回 45 格，前一句只縮結尾
    assert issue.fix == {"clip": "c1", "subtitle": 1, "start": 45, "end": 120,
                         "previous": {"clip": "c1", "subtitle": 0, "end": 45}}


def test_drift_within_threshold_is_ok():
    el = make_el(sub2_start=48)  # 0.1 秒剛好在門檻內
    assert subtitles.check(el, spoken()) == []


def test_early_subtitle_is_flagged_as_early():
    el = make_el(sub2_start=36)  # 早 0.3 秒
    issues = subtitles.check(el, spoken())
    assert len(issues) == 1 and "早 0.30 秒" in issues[0].problem
    assert issues[0].fix["start"] == 45


def test_text_mismatch_is_flagged_without_fix():
    el = make_el()
    el.clips[1].subtitles[1].text = "按讚分享出去"
    issues = subtitles.check(el, spoken())
    assert [i.kind for i in issues] == [subtitles.UNHEARD] or [i.kind for i in issues] == [subtitles.TEXT]
    assert all(i.fix is None for i in issues)


def test_traditional_and_simplified_and_punctuation_are_equal():
    assert subtitles.normalize("每天下班都長這樣？") == subtitles.normalize("每天下班都长这样")


def test_fix_shortens_previous_when_onset_is_inside_it_even_with_a_gap():
    # 真實片「就是蠻精緻的」：晚 0.33 秒，但前一句結尾和這句隔 2 格，舊做法只能提早 0.07 秒、修完還是被標。
    el = make_el(sub2_start=54)
    el.clips[0].subtitles[0].end = 50  # 前一句 50 格結束，和這句（54 格）中間有空檔；開口在 45 格
    issue = subtitles.check(el, spoken())[0]
    assert issue.fix == {"clip": "c1", "subtitle": 1, "start": 45, "end": 120,
                         "previous": {"clip": "c1", "subtitle": 0, "end": 45}}
    assert "提早 0.30 秒，對上開口的那一刻" in issue.suggestion


def test_suggestion_says_how_far_the_fix_really_moves():
    el = make_el(sub2_start=54)
    el.clips[0].subtitles[0].start = 44  # 前一句從 44 格才開始：最多只能移到 45 格前一格以後
    el.clips[0].subtitles[0].end = 54
    issue = next(i for i in subtitles.check(el, spoken()) if i.id == "sub-sync:c1:1")
    assert issue.fix["start"] == 45 and "提早 0.30 秒" in issue.suggestion
    el.clips[0].subtitles[0].start = 47  # 前一句 47 格才開始：只能移到 48 格（提早 0.20 秒）
    issue = next(i for i in subtitles.check(el, spoken()) if i.id == "sub-sync:c1:1")
    assert issue.fix["start"] == 48 and "提早 0.20 秒，能移的最多就這樣" in issue.suggestion


def test_late_fix_with_gap_does_not_touch_previous():
    el = make_el(sub2_start=54)
    el.clips[0].subtitles[0].end = 40
    assert subtitles.check(el, spoken())[0].fix == {"clip": "c1", "subtitle": 1, "start": 45, "end": 120}


def test_refine_onset_snaps_to_sound_after_silence():
    env = [0.0] * 100 + [0.5] * 50  # 1.00 秒開始出聲
    assert abs(subtitles.refine_onset(env, 1.2) - 1.0) < 1e-9
    continuous = [0.5] * 150  # 連著講話：照原本的時間
    assert subtitles.refine_onset(continuous, 1.2) == 1.2


def envelope_with_onsets(*onsets, total=7.0):
    """安靜的背景，每個開口之後出聲 0.3 秒。"""
    env = [0.0] * int(total / subtitles.HOP)
    for t in onsets:
        for i in range(int(t / subtitles.HOP), int((t + 0.3) / subtitles.HOP)):
            env[i] = 1.0
    return env


def test_subtitle_on_a_real_onset_is_not_flagged_when_words_are_mistimed():
    # LK-06 真實口播實測：逐字稿把「每天」標晚了 0.5 秒，但字幕開始那一刻（1.5 秒）真的有開口 → 不算偏
    words = spoken()
    words[3] = Word("每天", 2.00, 2.20)
    env = envelope_with_onsets(0.1, 1.5, 2.0, 4.1, 5.0)
    assert [i for i in subtitles.check(make_el(), words, env) if i.kind == subtitles.SYNC] == []
    # 字幕開始那一刻沒有開口（字幕早了 0.3 秒）→ 照樣標出來
    issues = subtitles.check(make_el(sub2_start=36), words, env)
    assert [i.id for i in issues if i.kind == subtitles.SYNC] == ["sub-sync:c1:1"]


def test_onset_search_does_not_reach_into_the_previous_sentence():
    # 真實片「因為我們／看IG上有人推薦」：上一句前面停很久（1.0 秒開口），這句只停一下（1.45 秒開口），連著講。
    # 逐字稿把「看」標在 1.32 秒。不能因為「前面安靜最久」就把這句的開口抓成上一句的 1.0 秒。
    el = EditList(fps_num=30, fps_den=1, width=1080, height=1920, clips=[
        Clip(id="c1", track="narration", source="footage/A001.mp4", source_in=0, source_out=90, timeline_in=0, script_row=1,
             subtitles=[Subtitle("因為我們", 30, 50), Subtitle("看IG", 50, 90)]),
    ])
    env = [0.0] * 100 + [0.5] * 35 + [0.0] * 10 + [0.5] * 60  # 1.00～1.35 出聲、1.35～1.45 小停頓、1.45 再出聲
    words = [Word("因為", 1.0, 1.15), Word("我們", 1.15, 1.32), Word("看", 1.32, 1.6), Word("IG", 1.6, 1.9)]
    m = {r.ref.text: r for r in subtitles.align(el, words, env)}
    assert abs(m["看IG"].onset - 1.45) < 0.011
    assert abs(m["因為我們"].onset - 1.0) < 0.011
    # 字幕在 50 格＝1.67 秒：晚 0.2 秒（不是誤報成晚 0.67 秒）
    issue = next(i for i in subtitles.check(el, words, env) if i.id == "sub-sync:c1:1")
    assert "晚 0.20 秒" in issue.problem
