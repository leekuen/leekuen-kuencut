"""整套驗證：用 ffmpeg 現做的小影片（嗶聲當講話、會動的口播畫面、3 秒靜止的 B-roll）跑一次，
再按「修正」，確認只改到那一句（W1），以及輸出前的提醒。轉逐字稿與 Claude 用假的（不必裝模型、不必登入）。
"""

import json
import shutil
import subprocess

import pytest

from kuencut.formats import edit_list as elf
from kuencut.formats.edit_list import Clip, EditList, Subtitle
from kuencut.verify import engine, fixes, report
from kuencut.verify.transcribe import Word

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg")

FPS = 30


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
                   check=True, stdin=subprocess.DEVNULL)


def beep_video(path, total, bursts):
    """會動的畫面＋只在 bursts [(開始, 結束)] 秒有聲音。"""
    expr = "+".join(f"between(t,{a},{b})" for a, b in bursts)
    ff("-f", "lavfi", "-i", f"testsrc2=s=180x320:r={FPS}:d={total}",
       "-f", "lavfi", "-i", f"sine=f=440:d={total}:sample_rate=48000",
       "-filter_complex", f"[1:a]volume='if({expr},1,0)':eval=frame[a]", "-map", "0:v", "-map", "[a]",
       "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path))


@pytest.fixture(scope="module")
def media_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    (d / "footage").mkdir()
    (d / "photos").mkdir()
    # 口播：素材第 1.0～2.0 秒、2.5～4.0 秒在講話
    beep_video(d / "footage" / "A001.mp4", 5, [(1.0, 2.0), (2.5, 4.0)])
    beep_video(d / "footage" / "A002.mp4", 5, [(1.0, 3.5)])
    ff("-f", "lavfi", "-i", f"color=c=gray:s=180x320:r={FPS}:d=4", "-c:v", "libx264", "-preset", "ultrafast",
       "-pix_fmt", "yuv420p", str(d / "footage" / "B001.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=s=180x320:d=1", "-frames:v", "1", str(d / "photos" / "p.jpg"))
    return d


def make_project(media_dir, tmp_path, sub2_start=60):
    proj = tmp_path / "proj"
    shutil.copytree(media_dir, proj)
    # 素材從 0.9 秒（27 格）起用：講話在時間軸 0.1～1.1、1.6～3.1 秒；A002 接在 3.3 秒，講話 3.4～5.9 秒
    el = EditList(fps_num=FPS, fps_den=1, width=1080, height=1920, clips=[
        Clip("c1", "narration", "footage/A001.mp4", 27, 126, 0, 1,
             [Subtitle("你的桌面是不是", 3, sub2_start), Subtitle("每天下班都長這樣", sub2_start, 99)]),
        Clip("c2", "broll", "footage/B001.mp4", 0, 90, 60, 2, []),
        Clip("c3", "narration", "footage/A002.mp4", 27, 120, 99, 3, [Subtitle("留言告訴我", 102, 192)]),
    ])
    elf.save(el, proj / "edit_list.json")
    return proj


PROMPTS: list[str] = []


def fake_transcriber(_wav, prompt):
    PROMPTS.append(prompt)
    # 逐字稿工具的習慣：把句前的停頓算進下一個詞（「每天」從 1.1 秒算起，實際 1.6 秒才開口）
    return [Word("你的桌面", 0.1, 0.6), Word("是不是", 0.6, 1.1), Word("每天下班", 1.1, 2.2), Word("都長這樣", 2.2, 3.1),
            Word("留言", 3.4, 4.2), Word("告訴我", 4.2, 5.9)]


def fake_asker(prompt, **_kw):
    assert "每天下班都長這樣" in prompt
    point = {"seconds": 3.4, "problem": "「留言告訴我」太突然", "suggestion": "先收一句"}
    return json.dumps({"summary": "開頭有抓住人。", "points": [point]}, ensure_ascii=False)


def run(proj, **kw):
    return engine.run_verification(proj, transcriber=fake_transcriber, asker=fake_asker, **kw)


def test_aligned_project_flags_only_static_and_length(media_dir, tmp_path):
    proj = make_project(media_dir, tmp_path, sub2_start=48)
    r = run(proj)
    got = {i.kind for i in r.issues if i.source == "rule"}
    assert got == {"static_frame", "length"}, [i.problem for i in r.issues]
    static = next(i for i in r.issues if i.kind == "static_frame")
    assert static.seconds == 2.0 and "3.0 秒" in static.problem  # 3 秒靜止的 B-roll 被標出
    assert r.review.summary == "開頭有抓住人。"
    assert any(i.source == "claude" and i.seconds == 3.4 for i in r.issues)
    assert report.load_report(proj, "edit_list.json") is not None


def test_shifted_subtitle_flagged_and_fix_changes_only_that_subtitle(media_dir, tmp_path):
    proj = make_project(media_dir, tmp_path, sub2_start=57)  # 第二句往後偏 0.3 秒（實際 1.6 秒開口＝48 格）
    r = run(proj)
    sync = [i for i in r.issues if i.kind == "subtitle_sync"]
    assert len(sync) == 1 and sync[0].seconds == 1.9 and "晚 0.30 秒" in sync[0].problem
    before = elf.load(proj / "edit_list.json")
    msg = fixes.apply_fix(proj, "edit_list.json", sync[0].id)
    assert "提早 0.30 秒" in msg
    after = elf.load(proj / "edit_list.json")
    # W1：被修的那句移回 48 格；前一句只縮結尾（原本貼著這句）；其他剪點與字幕和修正前一致
    assert after.clips[0].subtitles[1].start == 48 and after.clips[0].subtitles[1].end == 99
    assert after.clips[0].subtitles[0].text == before.clips[0].subtitles[0].text
    assert after.clips[0].subtitles[0].start == before.clips[0].subtitles[0].start
    for b, a in zip(before.clips, after.clips, strict=True):
        assert (a.id, a.track, a.source, a.source_in, a.source_out, a.timeline_in) == \
               (b.id, b.track, b.source, b.source_in, b.source_out, b.timeline_in)
    assert after.clips[2].subtitles == before.clips[2].subtitles
    # 重新驗證：這句不再被標
    r2 = run(proj)
    assert not [i for i in r2.issues if i.kind == "subtitle_sync"]


def test_fix_refused_when_edit_list_changed_after_verification(media_dir, tmp_path):
    proj = make_project(media_dir, tmp_path, sub2_start=57)
    r = run(proj)
    issue = next(i for i in r.issues if i.fix)
    el = elf.load(proj / "edit_list.json")
    el.clips[2].subtitles[0].text = "改過了"
    elf.save(el, proj / "edit_list.json")
    with pytest.raises(fixes.FixError, match="改過了"):
        fixes.apply_fix(proj, "edit_list.json", issue.id)


def test_export_reminder_states(media_dir, tmp_path):
    proj = make_project(media_dir, tmp_path, sub2_start=48)
    assert engine.export_reminder(proj)["state"] == "unverified"
    run(proj)
    rem = engine.export_reminder(proj)
    assert rem["remind"] and rem["state"] == "issues" and rem["count"] >= 1
    assert rem["message"].startswith("上次驗證還有 2 個問題、Claude 的 1 點建議。另外有 1 項沒驗到")  # 沒有腳本表
    el = elf.load(proj / "edit_list.json")
    el.clips[0].subtitles[0].text = "改一下"
    elf.save(el, proj / "edit_list.json")
    assert engine.export_reminder(proj)["state"] == "stale"


def test_rendered_video_is_verified_directly(media_dir, tmp_path):
    proj = make_project(media_dir, tmp_path, sub2_start=48)
    # 模擬 LK-06 的成品：前 2 秒會動、後 3 秒停住
    ff("-f", "lavfi", "-i", f"testsrc2=s=180x320:r={FPS}:d=2", "-f", "lavfi", "-i", f"color=c=gray:s=180x320:r={FPS}:d=3",
       "-f", "lavfi", "-i", "sine=f=440:d=5", "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2:a",
       "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(proj / "out.mp4"))
    r = run(proj, media_file="out.mp4")
    static = [i for i in r.issues if i.kind == "static_frame"]
    assert len(static) == 1 and static[0].seconds == 2.0
    assert r.media == "out.mp4"


def test_bad_names_are_refused(media_dir, tmp_path):
    proj = make_project(media_dir, tmp_path)
    with pytest.raises(engine.VerifyError):
        run(proj, edit_list_name="../x.json")
    with pytest.raises(engine.VerifyError):
        run(proj, media_file="C:/x.mp4")


def test_transcribe_prompt_is_short_not_the_whole_script(media_dir, tmp_path):
    # 把整段腳本當提示詞，真實成品只轉出 60 個字、9 成字幕被誤標「沒講到」：提示詞只放固定一句＋英文專有名詞
    PROMPTS.clear()
    run(make_project(media_dir, tmp_path, sub2_start=48))
    assert PROMPTS and all("每天下班都長這樣" not in p for p in PROMPTS)
    assert all(p.startswith("以下是繁體中文的內容。") for p in PROMPTS)
