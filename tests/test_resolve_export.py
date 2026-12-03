"""輸出到 Resolve：時間軸檔的剪點、順序、軌道與字幕要和剪輯清單一致；只產生新檔，不動既有檔案。"""

import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from fractions import Fraction

import pytest

from kuencut import resolve_export
from kuencut.formats import edit_list as elf
from kuencut.formats.edit_list import Clip, EditList, Subtitle

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg")

NOW = datetime(2026, 12, 3, 15, 30, 0)


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
                   check=True, stdin=subprocess.DEVNULL)


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "三個讓桌面不再亂的小習慣"
    (proj / "footage").mkdir(parents=True)
    (proj / "photos").mkdir()
    for name in ("A001", "A002", "A003"):
        ff("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=6", "-f", "lavfi", "-i", "sine=d=6",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
           str(proj / "footage" / f"{name}.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
       "-timecode", "01:00:00:00", str(proj / "footage" / "B001.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=s=180x320:d=1", "-frames:v", "1", str(proj / "photos" / "before-after.jpg"))
    shutil.copy(elf.__file__.replace("edit_list.py", "samples/edit_list.json"), proj / "edit_list.json")
    return proj


def secs(t: str) -> Fraction:
    return Fraction(t.rstrip("s"))


def test_export_writes_new_folder_with_four_files(project):
    before = {p: p.stat().st_mtime_ns for p in project.rglob("*") if p.is_file()}
    out = resolve_export.export(project, title="三個讓桌面不再亂的小習慣", now=NOW)
    folder = project / "export" / "resolve" / "三個讓桌面不再亂的小習慣_2026-12-03_153000"
    assert out["folder"] == str(folder)
    name = "三個讓桌面不再亂的小習慣"
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [f"{name}.fcpxml", f"{name}.otio", f"{name}.srt", "怎麼匯入 Resolve.html"])
    # 說明照 Resolve 21 實測的步驟寫：字幕不會跟時間軸一起進來，要另加字幕軌再拖上去；不提 mp4
    guide = (folder / "怎麼匯入 Resolve.html").read_text(encoding="utf-8")
    assert "File → Import → Timeline" in guide and "Add Subtitle Track" in guide
    assert "mp4" not in guide
    # 既有檔案（剪輯清單、素材）一個都沒動
    assert {p: p.stat().st_mtime_ns for p in before} == before
    # 再輸出一次：另開新資料夾，不覆蓋
    out2 = resolve_export.export(project, title="三個讓桌面不再亂的小習慣", now=NOW)
    assert out2["folder"] != out["folder"]


def test_fcpxml_matches_edit_list(project):
    el = elf.load(project / "edit_list.json")
    out = resolve_export.export(project, title="片", now=NOW)
    root = ET.parse(f'{out["folder"]}/片.fcpxml').getroot()
    assert root.tag == "fcpxml"
    fmt = root.find("resources/format[@id='r0']")
    assert (fmt.get("width"), fmt.get("height"), fmt.get("frameDuration")) == ("1080", "1920", "1/30s")
    assets = {a.get("id"): a for a in root.iter("asset")}
    spine = root.find(".//spine")
    narr = [c for c in el.clips if c.track == "narration"]
    clips = [e for e in spine if e.tag == "asset-clip"]
    assert len(clips) == len(narr)
    for e, c in zip(clips, narr, strict=True):
        # 剪點：素材起點、長度、時間軸位置（格 → 秒）
        assert secs(e.get("start")) == Fraction(c.source_in, 30)
        assert secs(e.get("duration")) == Fraction(c.length, 30)
        assert secs(e.get("offset")) == Fraction(c.timeline_in, 30)
        assert assets[e.get("ref")].find("media-rep").get("src").endswith(c.source.split("/")[-1])
    # 照片放在 210～285 格：主軌在那裡補一段空白，照片接在空白上（上面兩層）
    gap = next(e for e in spine if e.tag == "gap")
    assert (secs(gap.get("offset")), secs(gap.get("duration"))) == (Fraction(210, 30), Fraction(75, 30))
    photo = gap.find("video")
    assert photo.get("lane") == "2" and secs(photo.get("duration")) == Fraction(75, 30)
    # B-roll：接在第一段口播上（60 格起），內嵌時間碼 01:00:00:00 要加進素材起點，只用畫面
    broll = clips[0].find("asset-clip")
    assert broll.get("lane") == "1" and broll.get("srcEnable") == "video"
    assert secs(broll.get("offset")) == Fraction(48 + 60, 30)  # 母片段內的時間＝母片段素材起點＋相對位置
    assert secs(broll.get("start")) == 3600
    # 字幕軌：6 句，文字一致
    caps = [c.get("name") for c in root.iter("caption")]
    assert caps == [s.text for c in el.clips for s in c.subtitles]


def test_srt_matches_subtitles(project):
    out = resolve_export.export(project, title="片", now=NOW)
    raw = (project / out["folder"] / "片.srt").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    assert text.startswith("1\n00:00:00,000 --> 00:00:01,500\n你的桌面是不是\n")
    assert "6\n00:00:10,500 --> 00:00:13,000\n留言告訴我你的桌面變怎樣\n" in text


def test_otio_tracks(project):
    out = resolve_export.export(project, title="片", now=NOW)
    doc = json.loads((project / out["folder"] / "片.otio").read_text(encoding="utf-8"))
    tracks = doc["tracks"]["children"]
    assert [t["name"] for t in tracks] == ["口播", "B-roll", "照片", "口播聲音"]
    narr = [c for c in tracks[0]["children"] if c["OTIO_SCHEMA"] == "Clip.2"]
    assert [c["source_range"]["start_time"]["value"] for c in narr] == [48, 12, 30]
    photo_track = tracks[2]["children"]
    assert photo_track[0]["OTIO_SCHEMA"] == "Gap.1" and photo_track[0]["source_range"]["duration"]["value"] == 210


def test_missing_source_is_explained(project):
    (project / "footage" / "A002.mp4").unlink()
    with pytest.raises(resolve_export.ExportError, match="footage/A002.mp4"):
        resolve_export.export(project, now=NOW)
    assert not (project / "export").exists()


def test_29_97_times_are_exact():
    el = EditList(fps_num=30000, fps_den=1001, width=1080, height=1920, clips=[
        Clip("c1", "narration", "a.mp4", 0, 30, 0, None, [Subtitle("一", 0, 30)])])
    assert resolve_export._t(resolve_export._secs(el, 30)) == "1001/1000s"
    assert "00:00:01,001" in resolve_export.build_srt(el)
