"""驗證用的影音小工具：找 ffmpeg、抽聲音、從剪輯清單拼回成品的聲音、找靜止畫面。

ffmpeg 一律 -nostdin、stdin 接空、加逾時：在背景跑時它會等鍵盤輸入卡死。
"""

from __future__ import annotations

import array
import json
import os
import re
import shutil
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

from kuencut.formats.edit_list import EditList

SAMPLE_RATE = 16000


class MediaError(Exception):
    """給使用者看的白話錯誤。"""


def _tool(name: str) -> str:
    env = os.environ.get(f"KUENCUT_{name.upper()}")
    if env and Path(env).exists():
        return env
    found = shutil.which(name)
    if not found:
        raise MediaError(f"這台電腦找不到 {name}（處理影音用的工具）。"
                         "請在 PowerShell 執行 winget install Gyan.FFmpeg 安裝後再試。")
    return found


def run(args: list[str], *, timeout: float = 600) -> subprocess.CompletedProcess:
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(args, **kwargs)


def ffmpeg(*args: str, timeout: float = 600) -> subprocess.CompletedProcess:
    return run([_tool("ffmpeg"), "-nostdin", "-hide_banner", "-y", *args], timeout=timeout)


@dataclass
class Probe:
    duration: float  # 秒
    has_video: bool
    has_audio: bool
    timecode: str  # 素材內嵌的起始時間碼（沒有就是空字串），例：01:00:00:00
    fps: float  # 影像格率（沒有影像就是 0）
    width: int
    height: int


def probe(path: Path) -> Probe:
    proc = run(
        [_tool("ffprobe"), "-v", "error", "-show_entries",
         "format=duration:format_tags=timecode:stream=codec_type,avg_frame_rate,width,height:stream_tags=timecode",
         "-of", "json", str(path)],
        timeout=60,
    )
    if proc.returncode != 0:
        raise MediaError(f"讀不了這個檔案：{path.name}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    timecode = (data.get("format", {}).get("tags", {}) or {}).get("timecode", "")
    for s in streams:
        timecode = timecode or (s.get("tags", {}) or {}).get("timecode", "")
    fps = 0.0
    if video and video.get("avg_frame_rate", "0/0") not in ("0/0", ""):
        num, _, den = video["avg_frame_rate"].partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return Probe(
        duration=float(data.get("format", {}).get("duration") or 0),
        has_video=video is not None,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        timecode=timecode,
        fps=fps,
        width=int(video.get("width", 0)) if video else 0,
        height=int(video.get("height", 0)) if video else 0,
    )


def extract_audio(media: Path, out_wav: Path) -> None:
    proc = ffmpeg("-i", str(media), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(out_wav))
    if proc.returncode != 0 or not out_wav.exists():
        raise MediaError(f"抽不出 {media.name} 的聲音")


def build_cut_audio(project: Path, el: EditList, out_wav: Path) -> list[str]:
    """照剪輯清單把口播段的聲音拼回時間軸位置，存成 16kHz 單聲道 wav（＝成品的人聲）。

    回傳找不到或沒有聲音的素材（白話），讓驗證列出來；全都沒有就丟 MediaError。
    """
    total = max((c.timeline_out for c in el.clips), default=0)
    if total <= 0:
        raise MediaError("剪輯清單是空的，沒有東西可以驗證")
    problems: list[str] = []
    inputs: list[str] = []
    filters: list[str] = []
    n = 0
    for c in el.clips:
        if c.track != "narration":
            continue
        src = project / c.source
        if not src.exists():
            problems.append(f"找不到素材 {c.source}")
            continue
        if not probe(src).has_audio:
            problems.append(f"素材 {c.source} 沒有聲音")
            continue
        start = el.frames_to_seconds(c.source_in)
        dur = el.frames_to_seconds(c.length)
        delay = round(el.frames_to_seconds(c.timeline_in) * 1000)
        inputs += ["-ss", f"{start:.6f}", "-t", f"{dur:.6f}", "-i", str(src)]
        filters.append(f"[{n}:a]aresample={SAMPLE_RATE},pan=mono|c0=c0,adelay={delay}:all=1[a{n}]")
        n += 1
    if n == 0:
        if problems:
            raise MediaError("、".join(problems) + "。請確認素材還在專案資料夾裡，再重新驗證。")
        raise MediaError("剪輯清單裡沒有口播段，沒辦法對字幕")
    total_s = el.frames_to_seconds(total)
    mix = "".join(f"[a{i}]" for i in range(n))
    filters.append(f"{mix}amix=inputs={n}:normalize=0:duration=longest,apad,atrim=0:{total_s:.6f}[out]")
    proc = ffmpeg(*inputs, "-filter_complex", ";".join(filters), "-map", "[out]",
                  "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(out_wav))
    if proc.returncode != 0 or not out_wav.exists():
        raise MediaError("拼不出成品的聲音：" + (proc.stderr.strip().splitlines() or ["ffmpeg 沒有回應"])[-1][:160])
    return problems


def energy_envelope(wav_path: Path, hop: float = 0.01) -> list[float]:
    """每 hop 秒一格的音量（RMS，0～1）。"""
    with wave.open(str(wav_path), "rb") as w:
        if w.getsampwidth() != 2:
            raise MediaError("聲音格式不對（要 16-bit）")
        rate = w.getframerate()
        channels = w.getnchannels()
        raw = w.readframes(w.getnframes())
    samples = array.array("h", raw)
    if sys.byteorder == "big":
        samples.byteswap()
    if channels > 1:
        samples = array.array("h", samples[::channels])
    step = max(1, int(rate * hop))
    out = []
    for i in range(0, len(samples), step):
        chunk = samples[i:i + step]
        if not chunk:
            break
        out.append((sum(v * v for v in chunk) / len(chunk)) ** 0.5 / 32768)
    return out


_FREEZE_START = re.compile(r"freeze_start:\s*([\d.]+)")
_FREEZE_END = re.compile(r"freeze_end:\s*([\d.]+)")


def freeze_spans(media: Path, *, start: float = 0.0, duration: float | None = None,
                 min_seconds: float = 2.0) -> list[tuple[float, float]]:
    """找畫面完全沒變超過 min_seconds 的區間（相對 start 的秒數）。"""
    args = ["-ss", f"{start:.6f}"]
    if duration is not None:
        args += ["-t", f"{duration:.6f}"]
    args += ["-i", str(media), "-an", "-vf", f"freezedetect=n=0.003:d={min_seconds}", "-f", "null", "-"]
    proc = ffmpeg(*args)
    if proc.returncode != 0:
        raise MediaError(f"讀不了 {media.name} 的畫面")
    starts = [float(m) for m in _FREEZE_START.findall(proc.stderr)]
    ends = [float(m) for m in _FREEZE_END.findall(proc.stderr)]
    if duration is None:
        duration = probe(media).duration - start
    spans = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else duration
        spans.append((s, min(e, duration)))
    return spans
