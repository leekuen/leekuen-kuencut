"""ffmpeg／ffprobe 的小工具：查素材資訊、做固定格率的工作檔、把聲音讀成數字。

坑（沿用 kuen-video-editing）：ffmpeg 一律 -nostdin、stdin=DEVNULL、加 timeout，
不然在背景會等鍵盤輸入卡死。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

VIDEO_EXTS = {".mp4", ".mov", ".m4v"}
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic"}
SUPPORTED_EXTS = VIDEO_EXTS | PHOTO_EXTS

TIMELINE_FPS = Fraction(30, 1)  # Reels 時間軸格率（kuen-reels-editing：1080×1920、30fps）
SAMPLE_RATE = 16000  # 分析聲音用的取樣率（轉逐字稿、找停頓）

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(Exception):
    """給使用者看的白話錯誤。"""


def _tool(name: str) -> str:
    env = os.environ.get(f"KUENCUT_{name.upper()}")
    if env:
        return env
    found = shutil.which(name)
    if not found:
        raise MediaError(f"找不到 {name}。請先安裝 ffmpeg（PowerShell：winget install Gyan.FFmpeg），裝好後重開 kuencut")
    return found


def run(args: list[str], timeout: float = 3600, binary: bool = False) -> subprocess.CompletedProcess:
    """跑 ffmpeg／ffprobe；失敗時丟 MediaError（附最後幾行錯誤訊息給記錄檔）。"""
    exe = _tool(args[0])
    full = [exe, *args[1:]]
    if args[0] == "ffmpeg":
        full[1:1] = ["-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    try:
        proc = subprocess.run(
            full, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
            text=not binary, encoding=None if binary else "utf-8", errors=None if binary else "replace",
        )
    except subprocess.TimeoutExpired:
        raise MediaError(f"{args[0]} 跑太久（超過 {int(timeout)} 秒）被中止") from None
    if proc.returncode != 0:
        err = proc.stderr if isinstance(proc.stderr, str) else proc.stderr.decode("utf-8", "replace")
        tail = "\n".join(err.strip().splitlines()[-5:])
        raise MediaError(f"{args[0]} 處理失敗：{tail}")
    return proc


@dataclass
class Probe:
    kind: str  # video｜photo
    duration: float  # 秒；照片是 0
    width: int  # 已套用旋轉後的寬高
    height: int
    fps: str  # 宣告的格率，例 "30/1"；照片空字串
    avg_fps: str  # 實際平均格率
    vfr: bool  # 每秒張數會浮動
    has_audio: bool
    rotation: int

    def to_json(self) -> dict:
        return asdict(self)


def _frac(text: str) -> Fraction:
    try:
        f = Fraction(text)
    except (ValueError, ZeroDivisionError):
        return Fraction(0)
    return f


def probe(path: Path) -> Probe:
    path = Path(path)
    ext = path.suffix.lower()
    out = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], timeout=60).stdout
    data = json.loads(out)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = any(s.get("codec_type") == "audio" for s in streams)
    if video is None:
        raise MediaError(f"這個檔案沒有畫面，不是影片或照片：{path.name}")
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if not rotation and video.get("tags", {}).get("rotate"):
        rotation = -int(video["tags"]["rotate"])
    w, h = int(video.get("width", 0)), int(video.get("height", 0))
    if abs(rotation) % 180 == 90:
        w, h = h, w
    if ext in PHOTO_EXTS:
        return Probe("photo", 0.0, w, h, "", "", False, False, rotation)
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    r = _frac(video.get("r_frame_rate", "0/1"))
    avg = _frac(video.get("avg_frame_rate", "0/1"))
    # 手機錄影的每秒張數會浮動：宣告格率和實際平均差超過 0.1%，就當成浮動
    vfr = bool(r and avg and abs(float(r - avg)) / float(r) > 0.001)
    return Probe("video", duration, w, h, str(r), str(avg), vfr, audio, rotation)


def make_working_video(src: Path, dst: Path, on_progress=None, timeout: float = 3600) -> None:
    """做一份固定 30 格／秒的工作檔（套好旋轉），之後剪點才對得上畫面格。原始檔只讀不動。

    用 NVIDIA 顯卡編碼（有的話），沒有就用 CPU。畫質用接近無損的設定，給剪輯當素材用。
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    common = ["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"fps={TIMELINE_FPS},format=yuv420p",
              "-fps_mode", "cfr", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart"]
    encoders = [["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18", "-g", "30"],
                ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-g", "30"]]
    last: MediaError | None = None
    for enc in encoders:
        try:
            run(["ffmpeg", *common, *enc, str(tmp)], timeout=timeout)
            os.replace(tmp, dst)
            return
        except MediaError as exc:
            last = exc
            tmp.unlink(missing_ok=True)
    raise last or MediaError("做工作檔失敗")


def make_working_photo(src: Path, dst: Path) -> None:
    """照片轉成 jpg 工作檔（heic 也能用），套好旋轉，長邊最多 2160。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    run(["ffmpeg", "-i", str(src), "-frames:v", "1",
         "-vf", "scale='if(gt(iw,ih),min(2160,iw),-2)':'if(gt(iw,ih),-2,min(2160,ih))'", "-q:v", "2", str(tmp)],
        timeout=120)
    os.replace(tmp, dst)


def read_audio(path: Path, start: float = 0.0, duration: float | None = None) -> np.ndarray:
    """把聲音讀成 16k 單聲道 float32（-1～1）。"""
    args = ["ffmpeg"]
    if start > 0:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(path)]
    if duration is not None:
        args += ["-t", f"{duration:.3f}"]
    args += ["-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
    raw = run(args, timeout=600, binary=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def energy_db(samples: np.ndarray, hop: float = 0.01) -> np.ndarray:
    """每 10 毫秒一格的音量（dB）。"""
    n = int(SAMPLE_RATE * hop)
    if len(samples) < n:
        return np.full(1, -120.0)
    frames = samples[: len(samples) // n * n].reshape(-1, n)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    return 20 * np.log10(np.maximum(rms, 1e-6))


_SAFE = re.compile(r"[^0-9A-Za-z_\-]+")


def safe_stem(name: str) -> str:
    stem = _SAFE.sub("_", Path(name).stem).strip("_")
    return stem[:40] or "media"
