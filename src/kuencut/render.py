"""產生預覽影片（直式 9:16）與給使用者聽的片段。

做法（video-use 硬規則＋kuen-video-editing 的坑）：
- 畫面每一段各自精準剪出來（重新壓縮，剪點不會跳到最近的完整畫面），再無損接起來。
- 人聲做成一條連續的音軌（以取樣點為單位剪，接點加 30 毫秒淡入淡出），最後才跟畫面合併——
  每段各自帶聲音接起來，每接一段會差幾十毫秒，越後面越不同步。
- B-roll 疊在口播上面，動畫圖卡（LK-10）再疊上去，字幕最後才燒上去（不會被 B-roll、圖卡蓋住）。
- 字幕樣式預設 @kuenatwork：Chiron GoRound Bold 58、白字黑邊、離底 470（字型放在 kuencut 設定資料夾的
  fonts\\ 裡；沒有就用 Noto Sans TC）。
"""

from __future__ import annotations

import math
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from kuencut import cards, media, projects
from kuencut.formats import edit_list

PREVIEW = "cut/preview.mp4"
REVIEW_DIR = "cut/review"
PREVIEW_W, PREVIEW_H = 720, 1280
HOUSE_FONT = "Chiron GoRound Bold"
FALLBACK_FONT = "Noto Sans TC"
SUB_SIZE = 58
SUB_MARGIN_V = 470
AUDIO_RATE = 48000

# 字幕樣式（LK-06 的版本可以換）。數字以 1080×1920 的畫面為準，輸出大小不同會等比例縮放。
STYLES = {
    # @kuenatwork：白字黑邊
    "house": {"size": SUB_SIZE, "primary": "&H00FFFFFF", "outline_colour": "&H00000000", "back": "&H64000000",
              "border_style": 1, "outline": 5, "shadow": 2, "margin_v": SUB_MARGIN_V},
    # 黃字、半透明黑底框，位置高一點
    "box": {"size": 62, "primary": "&H0000E6FF", "outline_colour": "&H59000000", "back": "&H00000000",
            "border_style": 3, "outline": 14, "shadow": 0, "margin_v": 560},
}
STYLE_NAMES = {"house": "白字黑邊（@kuenatwork）", "box": "黃字黑底框、位置高一點"}


def fonts_dir() -> Path:
    d = projects.app_home() / "fonts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def subtitle_font() -> str:
    return HOUSE_FONT if any(fonts_dir().glob("ChironGoRoundBold*.ttf")) else FALLBACK_FONT


def _ts(frames: int, fps) -> str:
    # 取「這一格前半格」的那一刻、往下取整到百分之一秒：ASS 只到百分之一秒，而字幕濾鏡拿每格時間比的時候
    # 會有小數誤差；直接用格的時間（或四捨五入）常常差一點點沒到，字幕就晚一格出現、跟 Resolve 的 SRT 差一格
    cs = max(0, math.floor((Fraction(frames) - Fraction(1, 2)) * 100 / Fraction(fps)))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_text(el: edit_list.EditList, style: str = "house") -> str:
    font = subtitle_font()
    st = STYLES.get(style, STYLES["house"])
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {el.width}", f"PlayResY: {el.height}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font},{st['size']},{st['primary']},{st['primary']},{st['outline_colour']},{st['back']},"
        f"{0 if font == HOUSE_FONT else -1},0,0,0,100,100,2,0,{st['border_style']},{st['outline']},{st['shadow']},"
        f"2,70,70,{st['margin_v']},1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for c in el.clips:
        for s in c.subtitles:
            text = s.text.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", " ")
            lines.append(f"Dialogue: 0,{_ts(s.start, el.fps)},{_ts(s.end, el.fps)},Default,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"


def _cover(w: int, h: int) -> str:
    """縮放到蓋滿畫面再裁切。"""
    return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"


def _encode_args() -> list[list[str]]:
    return [["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"], ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]]


def _run_encode(args_before_codec: list[str], out: Path, timeout: float = 1800) -> None:
    last = None
    for enc in _encode_args():
        try:
            media.run(["ffmpeg", *args_before_codec, *enc, "-pix_fmt", "yuv420p", str(out)], timeout=timeout)
            return
        except media.MediaError as exc:
            last = exc
    raise last  # type: ignore[misc]


def preview(folder: Path, el: edit_list.EditList, progress=None, *, out: str = PREVIEW,
            size: tuple[int, int] = (PREVIEW_W, PREVIEW_H), style: str = "house") -> Path:
    """把剪輯清單做成影片。預設是剪輯頁的預覽（720×1280）；LK-06 用同一套做版本預覽與 1080×1920 的成品。"""
    folder = Path(folder)
    progress = progress or (lambda f: None)
    fps = el.fps
    out_path = folder / out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 暫存資料夾用英數字命名：字幕濾鏡的路徑不能有引號（片名可能有）
    tmp = folder / "cut" / "tmp" if out == PREVIEW else out_path.parent / f".render-{uuid.uuid4().hex[:8]}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    narr = sorted((c for c in el.clips if c.track == "narration"), key=lambda c: c.timeline_in)
    w, h = size

    # 1) 畫面：每一段精準剪出來
    def seg(i_c):
        i, c = i_c
        out = tmp / f"v{i:04d}.mp4"
        _run_encode(["-ss", f"{c.source_in / fps:.6f}", "-i", str(folder / c.source), "-frames:v", str(c.length),
                     "-an", "-vf", f"{_cover(w, h)},fps={fps}", "-r", str(fps)], out, timeout=600)
        return out

    done = 0
    outs: list[Path] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for seg_out in pool.map(seg, enumerate(narr)):
            outs.append(seg_out)
            done += 1
            progress(0.6 * done / len(narr))
    listing = tmp / "list.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in outs), encoding="utf-8", newline="\n")
    base = tmp / "base.mp4"
    media.run(["ffmpeg", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(base)], timeout=600)

    # 2) 人聲：一條連續音軌
    sources = list(dict.fromkeys(c.source for c in narr))
    args: list[str] = []
    for s in sources:
        args += ["-i", str(folder / s)]
    uses = {s: [i for i, c in enumerate(narr) if c.source == s] for s in sources}
    parts = []
    for k, s in enumerate(sources):
        n = len(uses[s])
        parts.append(f"[{k}:a]aresample={AUDIO_RATE},aformat=channel_layouts=mono,asplit={n}"
                     + "".join(f"[s{k}_{j}]" for j in range(n)))
    labels = []
    per = AUDIO_RATE / fps
    for i, c in enumerate(narr):
        k = sources.index(c.source)
        j = uses[c.source].index(i)
        a, b = round(c.source_in * per), round(c.source_out * per)
        dur = (b - a) / AUDIO_RATE
        joined_before = i > 0 and narr[i - 1].source == c.source and narr[i - 1].source_out == c.source_in
        joined_after = i + 1 < len(narr) and narr[i + 1].source == c.source and narr[i + 1].source_in == c.source_out
        fades = ""
        if not joined_before:
            fades += ",afade=t=in:st=0:d=0.03"
        if not joined_after:
            fades += f",afade=t=out:st={max(0.0, dur - 0.03):.4f}:d=0.03"
        parts.append(f"[s{k}_{j}]atrim=start_sample={a}:end_sample={b},asetpts=N/SR/TB{fades}[a{i}]")
        labels.append(f"[a{i}]")
    parts.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]")
    voice = tmp / "voice.wav"
    graph = tmp / "voice.txt"
    graph.write_text(";\n".join(parts), encoding="utf-8")
    media.run(["ffmpeg", *args, "-filter_complex_script", str(graph), "-map", "[aout]", "-c:a", "pcm_s16le",
               str(voice)], timeout=900)
    progress(0.75)

    # 3) 疊 B-roll、最後燒字幕、合併
    ass = tmp / "subs.ass"
    ass.write_text(ass_text(el, style), encoding="utf-8")
    inputs = ["-i", str(base), "-i", str(voice)]
    chain = ["[0:v]null[v0]"]
    cur = "v0"
    extra = [c for c in el.clips if c.track in ("broll", "photo")]
    for n, c in enumerate(extra):
        idx = n + 2
        t0 = c.timeline_in / fps
        t1 = (c.timeline_in + c.length) / fps
        if c.track == "photo":
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{c.length / fps:.4f}", "-i", str(folder / c.source)]
        else:
            inputs += ["-ss", f"{c.source_in / fps:.6f}", "-t", f"{c.length / fps:.4f}", "-i", str(folder / c.source)]
        # 橫的素材：模糊背景＋整張放中間；直的：蓋滿
        chain.append(
            f"[{idx}:v]fps={fps},split[bg{n}][fg{n}];"
            f"[bg{n}]{_cover(w, h)},boxblur=20:2[bgb{n}];"
            f"[fg{n}]scale='if(gt(iw,ih),{w},-2)':'if(gt(iw,ih),-2,{h})',"
            f"crop='min(iw,{w})':'min(ih,{h})'[fgs{n}];"
            f"[bgb{n}][fgs{n}]overlay=(W-w)/2:(H-h)/2,setpts=PTS-STARTPTS+{t0:.4f}/TB[ov{n}];"
            f"[{cur}][ov{n}]overlay=enable='between(t,{t0:.4f},{t1:.4f})':eof_action=pass[v{n + 1}]"
        )
        cur = f"v{n + 1}"
    # 動畫圖卡（LK-10）疊在 B-roll 上面、字幕下面；沒有圖卡就跟以前一模一樣
    placed = cards.placed_for(folder, el)
    for k, p in enumerate(placed):
        idx = len(extra) + 2 + k
        t0, t1 = p.start / fps, p.end / fps
        inputs += ["-i", str(cards.render(folder, p, fps))]
        chain.append(
            f"[{idx}:v]scale={w}:{h},setpts=PTS-STARTPTS+{float(t0):.4f}/TB[cd{k}];"
            f"[{cur}][cd{k}]overlay=enable='between(t,{float(t0):.4f},{float(t1):.4f})':eof_action=pass[c{k + 1}]"
        )
        cur = f"c{k + 1}"
    fdir =str(fonts_dir()).replace("\\", "/").replace(":", "\\:")
    sub_path = str(ass).replace("\\", "/").replace(":", "\\:")
    chain.append(f"[{cur}]subtitles=filename='{sub_path}':fontsdir='{fdir}'[vout]")
    graph = tmp / "final.txt"
    graph.write_text(";\n".join(chain), encoding="utf-8")
    part = out_path.with_name(out_path.stem + ".part.mp4")
    _run_encode([*inputs, "-filter_complex_script", str(graph), "-map", "[vout]", "-map", "1:a",
                 "-c:a", "aac", "-b:a", "160k", "-r", str(fps), "-movflags", "+faststart", "-shortest"], part)
    part.replace(out_path)
    progress(1.0)
    shutil.rmtree(tmp, ignore_errors=True)
    return out_path


def review_clips(folder: Path, sources: dict[str, str], reviews: list, limit: int = 60) -> None:
    """拿不準的地方各剪一小段（前後約 7 秒）給使用者聽。"""
    d = Path(folder) / REVIEW_DIR
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for rv in reviews[:limit]:
        spans = [(o["source"], o["span"]) for o in rv.options if "span" in o] or [(rv.source, rv.span)]
        for k, (src, (a, b)) in enumerate(spans):
            out = d / f"{review_file(rv.id, k)}"
            _run_encode(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(Path(folder) / sources[src]),
                         "-vf", "scale=360:-2", "-c:a", "aac", "-b:a", "96k"], out, timeout=120)


def review_file(review_id: str, option: int) -> str:
    return review_id.replace(":", "_") + f"_{option}.mp4"
