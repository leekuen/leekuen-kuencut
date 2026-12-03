"""字幕文字：照實際講的、聽錯字照腳本校正、去贅字、斷句不切在詞中間、記住使用者的改法。"""

from kuencut import subtitles


def test_misheard_same_length_words_follow_script():
    assert subtitles.correct_with_script("自己專屬的黑角唱片", "自己專屬的黑膠唱片") == "自己專屬的黑膠唱片"
    assert subtitles.correct_with_script("這是一個講求客舉話的年代", "這是一個講求客製化的年代") == "這是一個講求客製化的年代"


def test_numbers_follow_script_writing():
    assert subtitles.correct_with_script("倒數三分鐘的時間", "倒數 3 分鐘的時間") == "倒數3分鐘的時間"


def test_real_ad_lib_is_kept():
    # 字數不一樣＝真的換了講法：照實際講的
    said = "我們倆就是擠這麼緊"
    assert subtitles.correct_with_script(said, "我們兩個就擠這麼緊") == said
    # 多講的字留著
    assert subtitles.correct_with_script("然後錄下你們自己的聲音", "錄下你們自己的聲音") == "然後錄下你們自己的聲音"


def test_fillers_and_stutters_are_dropped():
    assert subtitles.drop_fillers(["嗯", "就是", "就是", "這樣", "呃,"]) == [False, True, False, True, False]
    assert subtitles.drop_fillers(["拜", "拜"]) == [True, True]  # 一個字的重複不是口吃


def test_split_balanced_respects_max_and_words():
    text = "實際上它的這個黑膠的這個包裝做出來的樣子也蠻不錯的"
    parts = subtitles.split_balanced(text, set())
    assert all(b - a <= subtitles.MAX_CHARS for a, b in parts)
    assert "".join(text[a:b] for a, b in parts) == text
    cuts = [b for _, b in parts[:-1]]
    assert text.index("包裝") + 1 not in cuts  # 不切在「包｜裝」中間


def test_short_text_is_one_cue():
    assert subtitles.split_balanced("拜拜", set()) == [(0, 2)]


def test_tidy_punctuation():
    assert subtitles.tidy("嗨，大家好。") == "嗨　大家好"


def test_learn_single_char_keeps_context():
    assert subtitles.learn("他的那個廣告", "它的那個廣告") == {"他的": "它的"}
    assert subtitles.learn("黑角唱片", "黑膠唱片") == {"角唱": "膠唱"}


def test_word_map_applies_longest_first():
    assert subtitles.apply_word_map("錄黑角唱片", {"黑角": "黑膠", "角": "X"}) == "錄黑膠唱片"
