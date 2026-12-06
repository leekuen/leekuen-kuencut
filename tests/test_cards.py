"""動畫圖卡（LK-10）：照呈現建議放、跟著句子走、可改可拿掉、不壓到字幕、mp4 與 Resolve 都帶得走。"""

import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from kuencut import cards, claude_cli, render, resolve_export
from kuencut.formats import edit_list as elf
from kuencut.formats.edit_list import Clip, EditList, Subtitle
from kuencut.formats.script_sheet import ScriptRow, ScriptSheet
from kuencut.jsonfile import FormatError
from kuencut.verify import engine

HAS_FFMPEG = bool(shutil.which("ffmpeg"))
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="需要 ffmpeg")


def sheet(*pres: str) -> ScriptSheet:
    lines = ["今天介紹一家店", "門票只要20美金", "三個重點：便宜、好玩、很快", "推薦給大家", "拜拜"]
    return ScriptSheet(title="測試", rows=[
        ScriptRow(row=i + 1, section="", line=lines[i], shot_type="narration", shooting_tip="", est_seconds=3,
                  presentation=pres[i] if i < len(pres) else "")
        for i in range(5)])


def el_for(order=(1, 2, 3, 4, 5), length=90) -> EditList:
    el = EditList(fps_num=30, fps_den=1, width=1080, height=1920)
    t = 0
    for row in order:
        subs = []
        if row == 3:
            subs = [Subtitle("三個重點", t, t + 30), Subtitle("便宜", t + 30, t + 50),
                    Subtitle("好玩", t + 50, t + 70), Subtitle("很快", t + 70, t + length)]
        el.clips.append(Clip(id=f"n{row}", track="narration", source="footage/a.mp4", source_in=t, source_out=t + length,
                             timeline_in=t, script_row=row, subtitles=subs))
        t += length
    return el


CARD_ROWS = ("關鍵字字卡「新發現」", "圖卡：「$20」放大", "圖卡：三點清單", "跳剪", "字幕")


def stub_asker(calls):
    def ask(prompt, **kw):
        calls.append(prompt)
        return {"cards": [
            {"row": 1, "style": "title", "lines": ["新發現"]},
            {"row": 2, "style": "number", "lines": ["$20", "一張黑膠"]},
            {"row": 3, "style": "list", "lines": ["便宜", "好玩", "很快"]},
            {"row": 4, "style": "title", "lines": ["不該有"]},  # 呈現建議沒寫圖卡的列：不放
        ]}
    return ask


# ── 產生建議 ──


def test_rows_without_card_in_presentation_get_nothing_and_claude_is_not_asked(tmp_path):
    calls = []
    cs = cards.ensure(tmp_path, sheet("跳剪", "字幕"), stub_asker(calls))
    assert cs.cards == [] and calls == []


def test_claude_picks_style_and_text_only_for_card_rows(tmp_path):
    calls = []
    cs = cards.ensure(tmp_path, sheet(*CARD_ROWS), stub_asker(calls))
    assert [(c.row, c.style, c.lines) for c in cs.cards] == [
        (1, "title", ["新發現"]), (2, "number", ["$20", "一張黑膠"]), (3, "list", ["便宜", "好玩", "很快"])]
    assert len(calls) == 1 and "第 4 列" not in calls[0]
    # 三種樣式各出現一次
    assert {c.style for c in cs.cards} == set(cards.STYLES)


def test_without_claude_uses_quoted_words_from_presentation(tmp_path):
    def broken(prompt, **kw):
        raise claude_cli.ClaudeError(claude_cli.Status(claude_cli.NOT_LOGGED_IN, "還沒登入", ""))

    cs = cards.ensure(tmp_path, sheet(*CARD_ROWS), broken)
    assert [(c.row, c.style, c.lines) for c in cs.cards] == [
        (1, "title", ["新發現"]), (2, "number", ["$20", ""]), (3, "title", ["三個重點：便宜、好玩、很快"[:12]])]
    assert "沒連上 Claude" in cs.note


def test_recut_keeps_user_edits_until_card_rows_change(tmp_path):
    calls = []
    sh = sheet(*CARD_ROWS)
    cards.ensure(tmp_path, sh, stub_asker(calls))
    cards.update(tmp_path, [{"id": "c1", "lines": ["紐約新發現"]}], sh)
    assert cards.ensure(tmp_path, sh, stub_asker(calls)).cards[0].lines == ["紐約新發現"]
    assert len(calls) == 1  # 沒改腳本，不重問
    sh.rows[3].presentation = "還是跳剪"  # 改沒放圖卡的列：不影響
    assert cards.ensure(tmp_path, sh, stub_asker(calls)).cards[0].lines == ["紐約新發現"]
    sh.rows[1].presentation = "圖卡：「$25」"
    cs = cards.ensure(tmp_path, sh, stub_asker(calls))
    assert len(calls) == 2 and "重新建議" in cs.note


# ── 使用者的修改 ──


def test_edit_text_style_move_and_remove(tmp_path):
    sh = sheet(*CARD_ROWS)
    cards.ensure(tmp_path, sh, stub_asker([]))
    cs = cards.update(tmp_path, [
        {"id": "c1", "style": "number", "lines": ["2026", "新發現"]},
        {"id": "c2", "remove": True},
        {"id": "c3", "row": 5},
    ], sh)
    assert [(c.id, c.row, c.style, c.lines) for c in cs.cards] == [
        ("c1", 1, "number", ["2026", "新發現"]), ("c3", 5, "list", ["便宜", "好玩", "很快"])]
    assert cards.load(tmp_path).cards == cs.cards


@pytest.mark.parametrize("edit, msg", [
    ({"id": "c1", "row": 3}, "已經有一張圖卡"),
    ({"id": "c1", "row": 99}, "沒有第 99 列"),
    ({"id": "c1", "lines": ["一二三四五六七八九十十一十二"]}, "太長"),
    ({"id": "c3", "lines": ["只有一點"]}, "2～4 點"),
    ({"id": "c1", "lines": [""]}, "不能空白"),
    ({"id": "c1", "style": "spin"}, "樣式"),
    ({"id": "zz", "remove": True}, "找不到"),
])
def test_bad_edits_are_refused_and_nothing_is_saved(tmp_path, edit, msg):
    sh = sheet(*CARD_ROWS)
    cards.ensure(tmp_path, sh, stub_asker([]))
    before = (tmp_path / cards.FILENAME).read_bytes()
    with pytest.raises(cards.CardError, match=msg):
        cards.update(tmp_path, [{"id": "c2", "remove": True}, edit], sh)
    assert (tmp_path / cards.FILENAME).read_bytes() == before


def test_file_round_trips_and_rejects_two_cards_on_one_row(tmp_path):
    cards.ensure(tmp_path, sheet(*CARD_ROWS), stub_asker([]))
    raw = (tmp_path / cards.FILENAME).read_text(encoding="utf-8")
    cards.save(tmp_path, cards.load(tmp_path))
    assert (tmp_path / cards.FILENAME).read_text(encoding="utf-8") == raw
    data = json.loads(raw)
    data["cards"][1]["row"] = 1
    with pytest.raises(FormatError, match="兩張圖卡"):
        cards.from_dict(data)


# ── 放在哪裡 ──


def cs_all():
    return cards.CardSet(sheet_hash="x", cards=[
        cards.Card("c1", 1, "title", ["新發現"]), cards.Card("c2", 2, "number", ["$20", "一張黑膠"]),
        cards.Card("c3", 3, "list", ["便宜", "好玩", "很快"])])


def test_cards_follow_the_sentence_when_version_b_moves_the_hook():
    a = {p.card.id: (p.start, p.end) for p in cards.place(el_for(), cs_all())}
    b = {p.card.id: (p.start, p.end) for p in cards.place(el_for(order=(3, 1, 2, 4, 5)), cs_all())}
    assert a == {"c1": (0, 90), "c2": (90, 180), "c3": (180, 270)}
    assert b == {"c3": (0, 90), "c1": (90, 180), "c2": (180, 270)}


def test_skipped_sentence_has_no_card_and_list_items_follow_subtitles():
    placed = cards.place(el_for(order=(1, 3, 4, 5)), cs_all())
    assert [p.card.id for p in placed] == ["c1", "c3"]
    lst = placed[1]
    assert lst.items == [0, 50, 70]  # 第一點跟圖卡一起出現；講到「好玩」「很快」才出現下一點


def test_short_sentence_card_stays_one_second_but_not_into_next_card():
    el = el_for(length=12)  # 每句 0.4 秒
    placed = cards.place(el, cs_all())
    assert [(p.start, p.end) for p in placed] == [(0, 12), (12, 24), (24, 54)]
    alone = cards.place(el, cards.CardSet("x", cards=[cards.Card("c1", 1, "title", ["新發現"])]))
    assert (alone[0].start, alone[0].end) == (0, 30)


def longest(style):
    if style == "number":
        return ["一二三四五六七八", "一二三四五六七八九十一二"]
    n = cards.LINE_COUNTS[style][1]
    return ["一" * cards.MAX_CHARS[style]] * n


@pytest.mark.parametrize("style", cards.STYLES)
@pytest.mark.parametrize("words", ["short", "long"])
def test_cards_stay_in_upper_half_clear_of_subtitles(style, words):
    lines = longest(style) if words == "long" else {"title": ["好"], "list": ["好", "壞"], "number": ["1", "個"]}[style]
    p = cards.Placed(cards.Card("c1", 1, style, lines), 0, 90, [0, 10, 20, 30][: len(lines)])
    for e in cards.layout(p, el_for().fps):
        assert e.cy - e.h / 2 >= 250, "太靠上會被 IG 上方的帳號名蓋住"
        assert e.bottom + 30 <= cards.SAFE_BOTTOM
        assert e.cx - e.w / 2 >= 0 and e.cx + e.w / 2 <= cards.CANVAS[0]
    # 字幕最高的樣式（黃字黑底框）離底 560、字級 62：圖卡最下緣離它還遠
    assert cards.SAFE_BOTTOM < cards.CANVAS[1] - render.STYLES["box"]["margin_v"] - 3 * render.STYLES["box"]["size"]


def test_card_motion_breaks_a_still_shot():
    el = el_for()
    motion = cards.motion_spans(el, cards.place(el, cs_all()))
    # 0～3 秒同一張靜止畫面，但圖卡一直在動：不標
    assert engine._minus_motion(0.0, 3.0, motion) == []
    assert engine._minus_motion(7.0, 12.0, motion) == [(9.0, 12.0)]  # 圖卡收掉之後才算停住
    # 沒有圖卡的地方照樣標
    assert engine._minus_motion(9.0, 12.0, motion) == [(9.0, 12.0)]


# ── 做成影片、Resolve ──


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
                   check=True, stdin=subprocess.DEVNULL)


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=pix_fmt,width,height,nb_read_frames", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)["streams"][0]


@needs_ffmpeg
@pytest.mark.parametrize("style", cards.STYLES)
def test_card_video_is_transparent_and_exact_length(tmp_path, style):
    p = cards.place(el_for(), cs_all())[cards.STYLES.index(style)]
    out = cards.render(tmp_path, p, el_for().fps)
    info = probe(out)
    assert info["pix_fmt"].startswith("yuva") and (info["width"], info["height"]) == (1080, 1920)
    assert int(info["nb_read_frames"]) == p.length
    # 中間那一格：圖卡有畫出來（有不透明的地方），但大部分是透明的、下半部（字幕區）全透明
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(out), "-vf",
                          "select='eq(n\\,45)',alphaextract", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray",
                          "-"], capture_output=True, check=True).stdout
    alpha = np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080)
    assert alpha.max() > 200
    assert (alpha == 0).mean() > 0.7
    assert alpha[cards.SAFE_BOTTOM:].max() == 0
    assert cards.render(tmp_path, p, el_for().fps) == out  # 同樣內容不重做


@needs_ffmpeg
def test_resolve_export_puts_cards_on_their_own_layer(tmp_path):
    proj = tmp_path / "片"
    (proj / "footage").mkdir(parents=True)
    ff("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=16", "-f", "lavfi", "-i", "sine=d=16", "-c:v", "libx264",
       "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(proj / "footage" / "a.mp4"))
    el = el_for()
    elf.save(el, proj / elf.FILENAME)
    cards.save(proj, cs_all())
    out = resolve_export.export(proj, title="片", now=datetime(2026, 12, 4, 10, 0, 0))
    folder = Path(out["folder"])
    assert out["cards"] == 3
    movs = sorted((folder / resolve_export.CARDS_DIR).iterdir())
    assert [m.name for m in movs] == ["圖卡01_第1列.mov", "圖卡02_第2列.mov", "圖卡03_第3列.mov"]
    root = ET.fromstring((folder / "片.fcpxml").read_text(encoding="utf-8"))
    card_clips = [c for c in root.iter("asset-clip") if c.get("lane") == "3"]
    assert [c.get("offset") for c in card_clips] == ["0s", "3s", "6s"]
    assert [c.get("duration") for c in card_clips] == ["3s", "3s", "3s"]
    assert {c.get("lane") for c in root.iter("caption")} == {"4"}
    # 其他軌照舊：口播仍在主軌、位置不變
    spine = [c for c in root.find(".//spine")]
    assert [c.get("offset") for c in spine] == ["0s", "3s", "6s", "9s", "12s"]
    otio = json.loads((folder / "片.otio").read_text(encoding="utf-8"))
    names = [t["name"] for t in otio["tracks"]["children"]]
    assert names == ["口播", "B-roll", "照片", "圖卡", "口播聲音"]
    guide = (folder / resolve_export.GUIDE_NAME).read_text(encoding="utf-8")
    assert "最上面那一層" in guide and "回 kuencut" in guide


@needs_ffmpeg
def test_resolve_export_without_cards_is_unchanged(tmp_path):
    proj = tmp_path / "片"
    (proj / "footage").mkdir(parents=True)
    ff("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=16", "-f", "lavfi", "-i", "sine=d=16", "-c:v", "libx264",
       "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(proj / "footage" / "a.mp4"))
    elf.save(el_for(), proj / elf.FILENAME)
    cards.save(proj, cards.CardSet(sheet_hash="x"))
    now = datetime(2026, 12, 4, 10, 0, 0)
    with_empty = resolve_export.export(proj, title="片", now=now)
    (proj / cards.FILENAME).unlink()
    without = resolve_export.export(proj, title="片", now=datetime(2026, 12, 4, 11, 0, 0))
    a, b = Path(with_empty["folder"]), Path(without["folder"])
    assert not (a / resolve_export.CARDS_DIR).exists()
    for f in ("片.fcpxml", "片.otio", "片.srt", resolve_export.GUIDE_NAME):
        assert (a / f).read_text(encoding="utf-8") == (b / f).read_text(encoding="utf-8")
    assert "圖卡" not in (a / resolve_export.GUIDE_NAME).read_text(encoding="utf-8")
