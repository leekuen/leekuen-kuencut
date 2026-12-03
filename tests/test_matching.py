"""逐字稿對到腳本表：找得到每一句、找得到重錄、不同句不搶同一段話、看得出臨場改講法。"""

from kuencut import matching
from kuencut.transcribe import Word


def words_from(text_times):
    return [Word(t, s, e) for t, s, e in text_times]


def speech(*phrases, start=0.0, char=0.2, gap=1.0):
    """每個字 0.2 秒、句子之間停 1 秒的假逐字稿。"""
    out, t = [], start
    for p in phrases:
        for ch in p:
            out.append(Word(ch, t, t + char))
            t += char
        t += gap
    return out


def test_normalize_ignores_punctuation_space_and_variants():
    assert matching.normalize("3 分鍾，好！") == "3分鐘好"
    assert matching.normalize("IG 上") == "ig上"


def test_finds_each_line_and_retake_in_time_order():
    ws = speech("大家好", "今天介紹一家店", "今天介紹一家有趣的店", "拜拜")
    res = matching.match_rows({1: "大家好", 2: "今天介紹一家有趣的店", 3: "拜拜"}, {"m1": ws})
    assert [t.spoken for t in res[1]] == ["大家好"]
    assert [t.spoken for t in res[2]] == ["今天介紹一家店", "今天介紹一家有趣的店"]
    assert res[2][0].start < res[2][1].start
    assert res[2][1].coverage == 1.0 and res[2][0].coverage < 0.8
    assert matching.row_status(res[3]) == "shot"


def test_missing_line_has_no_takes():
    ws = speech("大家好", "拜拜")
    res = matching.match_rows({1: "大家好", 2: "這句完全沒有講到喔"}, {"m1": ws})
    assert res[2] == []
    assert matching.row_status(res[2]) == "missing"


def test_two_similar_lines_do_not_share_one_take():
    ws = speech("我覺得很好吃", "我覺得很好玩")
    res = matching.match_rows({1: "我覺得很好吃", 2: "我覺得很好玩"}, {"m1": ws})
    assert [t.spoken for t in res[1]] == ["我覺得很好吃"]
    assert [t.spoken for t in res[2]] == ["我覺得很好玩"]


def test_takes_from_two_sources_are_kept_apart():
    a = speech("大家好")
    b = speech("大家好")
    res = matching.match_rows({1: "大家好"}, {"m1": a, "m2": b})
    assert [t.source for t in res[1]] == ["m1", "m2"]


def test_extra_filler_words_still_count_as_shot():
    ws = speech("然後就是錄下你們自己的聲音")
    res = matching.match_rows({1: "錄下你們自己的聲音"}, {"m1": ws})
    assert matching.row_status(res[1]) == "shot"


def test_diff_marks_ad_lib():
    d = matching.diff("它是專門錄黑膠的店", "它是專門在錄黑膠的店")
    assert {"kind": "said", "text": "在"} in d
    assert "".join(x["text"] for x in d if x["kind"] != "said") == "它是專門錄黑膠的店"
