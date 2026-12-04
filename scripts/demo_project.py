"""在暫存資料夾做一個 kuencut 示範專案，給走查用（v6.1.0）。不碰使用者的真專案。

內容：腳本表（已定稿）＋ ffmpeg 現做的假素材（直式口播、一段 B-roll）＋假逐字稿（不跑模型）＋真的剪一版。
做法照 tests/test_pipeline.py：口播的聲音是「有字的地方才有聲」的嗶聲，剪點與停頓判斷量得到真的聲音。

    python scripts/demo_project.py <資料夾>      # 印出 KUENCUT 家目錄與專案路徑

在程式裡用：`build(root)` 回傳 (家目錄, 專案資料夾)。需要 ffmpeg。
注意：會把本行程裡的 `transcribe.transcribe` 換成假的（同一個行程之後再匯入素材也會用假逐字稿）。
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for p in (REPO / "src", REPO / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def build(root: Path, title: str = "示範片") -> tuple[Path, Path]:
    import test_pipeline as tp  # 共用假素材與假逐字稿的做法，兩邊不會各改各的

    from kuencut import cutting, footage, media, projects, transcribe
    from kuencut.formats import script_sheet

    root = Path(root)
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    transcribe.transcribe = lambda path, prompt="", on_progress=None: tp.fake_words()
    footage.NARRATION_MIN_SECONDS = 10.0
    shoot = root / "拍好的素材"
    shoot.mkdir(exist_ok=True)
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=14",
               "-f", "lavfi", "-i", "sine=f=330:sample_rate=48000:d=14",
               "-af", f"volume='if({tp.beep_expr()},1,0)':eval=frame", "-shortest",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(shoot / "口播.mp4")])
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=s=360x640:r=30:d=3",
               "-c:v", "libx264", "-preset", "ultrafast", str(shoot / "店門口.mov")])
    parent = root / "videos"
    parent.mkdir(exist_ok=True)
    proj = projects.create_project(title, str(parent), home, today=date.today()).path
    rows = [script_sheet.ScriptRow(i + 1, "開場" if i == 0 else "正文", line, kind, tip, 2, "字幕")
            for i, (line, kind, tip) in enumerate(tp.SCRIPT)]
    script_sheet.save(script_sheet.ScriptSheet(title, rows), proj / script_sheet.FILENAME)
    footage.import_files(proj, [str(shoot)])
    cutting.build(proj, home=home)
    return home, proj


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 主控台預設 cp950，中文路徑會變亂碼
    if len(sys.argv) != 2:
        sys.exit("用法：python scripts/demo_project.py <資料夾>")
    home, proj = build(Path(sys.argv[1]))
    print("KUENCUT 家目錄：", home)
    print("專案：", proj)
