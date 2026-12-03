"""匯入→齊全檢查→粗剪→預覽，用 ffmpeg 現做的小素材走一遍（轉逐字稿用假的，不跑模型）。

聲音是「有字的地方才有聲」的嗶聲，假逐字稿的每個字對到一段嗶聲，剪點與停頓判斷因此有真的聲音可以量。
"""

import shutil
from datetime import date
from pathlib import Path

import pytest

from kuencut import cutting, footage, media, projects, transcribe
from kuencut.formats import edit_list, script_sheet
from kuencut.transcribe import Word

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")

CH = 0.2  # 每個字 0.2 秒
# （字, 開始秒）：第 2 句先講一次沒講完，再完整講一次，中間停了 0.8 秒
SPOKEN = [("大家好", 1.0), ("今天介紹一家店", 3.0), ("今天介紹一家", 6.0), ("有趣的店", 8.0), ("拜拜", 11.0)]
SCRIPT = [("大家好", "narration", "對鏡頭打招呼"), ("今天介紹一家有趣的店", "narration", "對鏡頭"),
          ("拜拜", "narration", "揮手"), ("", "broll", "店門口外觀")]


def fake_words():
    out = []
    for text, start in SPOKEN:
        for i, ch in enumerate(text):
            out.append(Word(ch, start + i * CH, start + (i + 1) * CH))
    return out


def beep_expr():
    spans = [(s, s + len(t) * CH) for t, s in SPOKEN]
    return "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("KUENCUT_HOME", str(home))
    monkeypatch.setenv("KUENCUT_SENSEVOICE_DIR", str(tmp_path / "no-model"))  # 用音量對時
    monkeypatch.setattr(transcribe, "transcribe", lambda path, prompt="", on_progress=None: fake_words())
    shoot = tmp_path / "拍好的素材"
    shoot.mkdir()
    media.run(["ffmpeg", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=14",
               "-f", "lavfi", "-i", "sine=f=330:sample_rate=48000:d=14",
               "-af", f"volume='if({beep_expr()},1,0)':eval=frame", "-shortest",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(shoot / "口播.mp4")])
    media.run(["ffmpeg", "-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=3", "-c:v", "libx264", "-preset", "ultrafast",
               str(shoot / "店門口.mov")])
    media.run(["ffmpeg", "-f", "lavfi", "-i", "color=c=orange:s=200x300", "-frames:v", "1", str(shoot / "照片.png")])
    (shoot / "筆記.txt").write_text("不是素材", encoding="utf-8")
    monkeypatch.setattr(footage, "NARRATION_MIN_SECONDS", 10.0)
    parent = tmp_path / "videos"
    parent.mkdir()
    proj = projects.create_project("測試片", str(parent), home, today=date(2026, 12, 3)).path
    rows = [script_sheet.ScriptRow(i + 1, "段", line, kind, tip, 2, "") for i, (line, kind, tip) in enumerate(SCRIPT)]
    script_sheet.save(script_sheet.ScriptSheet("測試片", rows), proj / script_sheet.FILENAME)
    return home, shoot, proj


def snapshot(folder: Path) -> dict:
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.iterdir()}


def test_import_check_and_cut(env):
    home, shoot, proj = env
    before = snapshot(shoot)
    sheet_before = (proj / script_sheet.FILENAME).read_bytes()
    seen = []
    res = footage.import_files(proj, [str(shoot)], progress=lambda m, f: seen.append(f))
    assert res["added"] == 3
    assert seen and seen[-1] == 1.0 and seen == sorted(seen)

    # 原始檔不搬、不改名、不改內容；腳本表一字不差（LK-03 W1）
    assert snapshot(shoot) == before
    assert (proj / script_sheet.FILENAME).read_bytes() == sheet_before
    st = footage.state(proj)
    kinds = {i["name"]: i["kind"] for i in st["items"]}
    assert kinds == {"口播.mp4": "narration", "店門口.mov": "broll", "照片.png": "photo"}
    narr = next(i for i in st["items"] if i["kind"] == "narration")
    assert media.probe(proj / narr["working"]).avg_fps == "30"  # 工作檔固定 30 格／秒

    # 齊全檢查：三句都拍到、B-roll 那列還沒放素材
    status = {r["row"]: r["status"] for r in st["rows"]}
    assert status == {1: "shot", 2: "shot", 3: "shot", 4: "missing"}
    row4 = next(r for r in st["rows"] if r["row"] == 4)
    assert row4["shooting_tip"] == "店門口外觀" and row4["lacks"] == ["B-roll"]
    assert len(next(r for r in st["rows"] if r["row"] == 2)["takes"]) == 2
    assert projects.read_project(proj).stage == "edit"  # 清單顯示素材已匯入（LK-03 W2）

    broll = next(i for i in st["items"] if i["kind"] == "broll")
    footage.set_row(proj, broll["id"], 2)
    assert {r["row"]: r["status"] for r in footage.state(proj)["rows"]}[4] == "missing"
    photo = next(i for i in st["items"] if i["kind"] == "photo")
    footage.set_row(proj, photo["id"], 4)
    assert {r["row"]: r["status"] for r in footage.state(proj)["rows"]}[4] == "shot"

    # 粗剪
    check_before = footage.state(proj)
    result = cutting.build(proj, home=home)
    el = edit_list.load(proj / edit_list.FILENAME)
    narr_clips = [c for c in el.clips if c.track == "narration"]
    assert [c.script_row for c in narr_clips] == [1, 2, 2, 3]  # 照腳本順序；第 2 句中間 0.8 秒的停頓剪掉
    assert narr_clips[1].source_in == pytest.approx((6.0 - cutting.PRE_PAD) * 30, abs=1)  # 用最後一次完整的
    gap = narr_clips[2].source_in - narr_clips[1].source_out
    assert gap > 0.4 * 30  # 停頓真的被剪掉了
    assert result["takes"]["rows_with_retakes"] == 1
    for c in narr_clips:  # 字幕都在自己那一段裡、不重疊
        for s in c.subtitles:
            assert c.timeline_in <= s.start < s.end <= c.timeline_out
    subs = sorted((s for c in narr_clips for s in c.subtitles), key=lambda s: s.start)
    assert "".join(s.text for s in subs) == "大家好今天介紹一家有趣的店拜拜"
    assert all(a.end <= b.start for a, b in zip(subs, subs[1:], strict=False))
    assert any(c.track == "broll" and c.script_row == 2 for c in el.clips)

    total = max(c.timeline_out for c in el.clips)
    probe = media.probe(proj / result["preview"])
    assert probe.duration == pytest.approx(total / 30, abs=0.05)
    assert (probe.width, probe.height) == (720, 1280)

    # 剪輯只產生新檔：原始檔、齊全檢查都不變（LK-04 W1、W2）
    assert snapshot(shoot) == before
    assert footage.state(proj) == check_before
    assert projects.read_project(proj).stage == "verify"

    # 換回另一次錄的 → 重新產生後換成功
    cutting.update_choices(proj, {"takes": {"2": 0}}, home)
    cutting.build(proj, home=home, render_preview=False)
    el2 = edit_list.load(proj / edit_list.FILENAME)
    row2 = [c for c in el2.clips if c.track == "narration" and c.script_row == 2]
    assert row2[0].source_in == pytest.approx((3.0 - cutting.PRE_PAD) * 30, abs=1)


def test_moved_footage_is_reported_and_relinked(env):
    home, shoot, proj = env
    footage.import_files(proj, [str(shoot / "店門口.mov")])
    item = footage.state(proj)["items"][0]
    moved = shoot / "搬走了"
    moved.mkdir()
    shutil.move(str(shoot / "店門口.mov"), moved / "店門口.mov")
    assert footage.state(proj)["items"][0]["status"] == "missing"
    with pytest.raises(footage.FootageError):
        footage.relink(proj, item["id"], str(shoot / "照片.png"))  # 不是同一個檔
    footage.relink(proj, item["id"], str(moved / "店門口.mov"))
    assert footage.state(proj)["items"][0]["status"] == "ok"


def test_import_rejects_nothing_useful(env):
    home, shoot, proj = env
    with pytest.raises(footage.FootageError):
        footage.import_files(proj, [str(shoot / "筆記.txt")])


def test_reimport_is_skipped(env):
    home, shoot, proj = env
    footage.import_files(proj, [str(shoot / "照片.png")])
    res = footage.import_files(proj, [str(shoot / "照片.png")])
    assert res["added"] == 0 and "已經匯入過" in res["skipped"][0]


def test_changed_script_is_matched_again(env):
    # 匯入之後腳本又改了、重新定稿（LK-02）：齊全檢查照新的台詞重對
    home, shoot, proj = env
    footage.import_files(proj, [str(shoot / "口播.mp4")])
    assert {r["row"]: r["status"] for r in footage.state(proj)["rows"]}[3] == "shot"
    sheet = script_sheet.load(proj / script_sheet.FILENAME)
    sheet.rows[2].line = "這句其實完全沒有講過喔"
    script_sheet.save(sheet, proj / script_sheet.FILENAME)
    assert {r["row"]: r["status"] for r in footage.state(proj)["rows"]}[3] == "missing"
