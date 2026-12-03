"""逐字對時與重錄選擇：字頭貼到真的聲音上、雜音不算講話、預設用最後一次完整講完的。"""

import numpy as np

from kuencut import cutting, transcribe
from kuencut.transcribe import Word


def db_with(voiced_spans, total=5.0):
    """每 10 毫秒一格：有聲 -20 dB、沒聲 -70 dB。"""
    db = np.full(int(total * 100), -70.0)
    for a, b in voiced_spans:
        db[int(a * 100):int(b * 100)] = -20.0
    return db


def test_short_clicks_are_not_speech():
    voice = transcribe.solid_voice(db_with([(1.0, 1.04), (2.0, 2.5)]))
    assert not voice[100:104].any()
    assert voice[200:250].all()


def test_word_marked_early_moves_to_its_own_voice():
    # 「好」在 1.0～1.2 有聲；「拜拜」被標在 1.15～1.7，真的聲音在 1.75～2.2（實測過的偏法）
    db = db_with([(1.0, 1.2), (1.75, 2.2)])
    out = transcribe.refine_words([Word("好", 1.0, 1.15), Word("拜拜", 1.15, 1.7)], db)
    assert abs(out[1].start - 1.75) <= 0.02
    assert out[0].end <= out[1].start


def test_word_start_in_silence_moves_forward():
    db = db_with([(1.3, 1.8)])
    out = transcribe.refine_words([Word("你好", 1.0, 1.8)], db)
    assert abs(out[0].start - 1.3) <= 0.02


def take(score, coverage, start):
    return {"score": score, "coverage": coverage, "start": start, "end": start + 1, "spoken": "", "source": "m1",
            "first": 0, "last": 0}


HABITS = {"take_switched_to_best": 0, "take_default_kept": 0}


def test_last_complete_take_is_default_and_sure():
    pick, sure = cutting.choose_take([take(0.9, 1.0, 1), take(0.4, 0.5, 5), take(0.92, 1.0, 9)], HABITS)
    assert (pick, sure) == (2, True)


def test_unsure_when_earlier_take_is_much_better():
    pick, sure = cutting.choose_take([take(1.0, 1.0, 1), take(0.7, 0.85, 5)], HABITS)
    assert (pick, sure) == (1, False)


def test_unsure_when_no_take_is_complete():
    pick, sure = cutting.choose_take([take(0.6, 0.7, 1), take(0.5, 0.6, 5)], HABITS)
    assert (pick, sure) == (0, False)


def test_habit_of_picking_best_take_changes_default():
    habits = {"take_switched_to_best": 4, "take_default_kept": 1}
    pick, _ = cutting.choose_take([take(1.0, 1.0, 1), take(0.8, 0.9, 5)], habits)
    assert pick == 0


def test_update_choices_learns_subtitle_words(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    proj = tmp_path / "p"
    proj.mkdir()
    cutting.update_choices(proj, {"subs": {"3": {"自己專屬的黑角唱片": "自己專屬的黑膠唱片"}}}, home)
    assert cutting.load_habits(home)["word_map"] == {"角唱": "膠唱"}
    assert cutting.load_cut(proj)["choices"]["subs"] == {"3": {"自己專屬的黑角唱片": "自己專屬的黑膠唱片"}}
    # 改回原樣＝取消修改
    cutting.update_choices(proj, {"subs": {"3": {"自己專屬的黑角唱片": "自己專屬的黑角唱片"}}}, home)
    assert cutting.load_cut(proj)["choices"]["subs"] == {"3": {}}
