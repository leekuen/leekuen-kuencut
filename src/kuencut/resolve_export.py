"""輸出到 DaVinci Resolve（LK-07）：把剪輯清單寫成 Resolve 免費版能匯入的時間軸檔，連同字幕檔與白話匯入說明。

- 時間軸檔兩種：FCPXML（`.fcpxml`）與 OpenTimelineIO（`.otio`）；都指向專案資料夾裡的原始素材，
  剪點、片段順序、B-roll／照片位置照剪輯清單（與 mp4 版本用同一份剪輯清單）。
- 字幕檔 SRT；FCPXML 另外帶一條字幕軌（Resolve 支援的話匯入時一起進來）。
- 每次輸出一個新資料夾 `export/resolve/<片名>_<日期時間>/`，不改任何既有剪輯或素材。
- 動畫圖卡（LK-10）：每張做成一段透明背景的影片（ProRes 4444），複製到輸出資料夾的 `圖卡/`，
  放在 B-roll、照片上面那一層；Resolve 裡不能改圖卡的字（要改回 kuencut 改了再輸出）。
- 不從程式遙控 Resolve（外部遙控是 Studio 付費版功能）。
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from kuencut import cards
from kuencut.formats import edit_list as edit_list_fmt
from kuencut.formats.edit_list import Clip, EditList
from kuencut.jsonfile import FormatError
from kuencut.verify import media

EXPORT_DIR = ("export", "resolve")
GUIDE_NAME = "怎麼匯入 Resolve.html"
CARDS_DIR = "圖卡"

# B-roll 疊在口播上面一層、照片再上面一層（與 mp4 一樣：上層蓋住下層）
_LANE = {"broll": 1, "photo": 2, "card": 3}  # 圖卡（LK-10）在最上面


class ExportError(Exception):
    """給使用者看的白話錯誤。"""


@dataclass
class Source:
    path: Path
    is_image: bool
    duration: Fraction  # 秒
    timecode: Fraction  # 素材內嵌的起始時間碼（秒）；沒有是 0
    fps: Fraction
    width: int
    height: int
    has_audio: bool


# ── 時間 ──

def _secs(el: EditList, frames: int) -> Fraction:
    return Fraction(frames * el.fps_den, el.fps_num)


def _t(value: Fraction) -> str:
    """FCPXML 的時間寫法：整數秒 `3s`，其他 `1001/30000s`。"""
    value = Fraction(value)
    return f"{value.numerator}s" if value.denominator == 1 else f"{value.numerator}/{value.denominator}s"


def _tc_seconds(tc: str, fps: Fraction) -> Fraction:
    try:
        hh, mm, ss, ff = (int(x) for x in tc.replace(";", ":").split(":"))
    except ValueError:
        return Fraction(0)
    nominal = round(fps) or 30
    return Fraction((hh * 3600 + mm * 60 + ss) * nominal + ff, 1) / fps


def _srt_time(sec: Fraction) -> str:
    ms = round(sec * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ── 素材 ──

_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".heic", ".webp"}


def _sources(project: Path, el: EditList) -> dict[str, Source]:
    out: dict[str, Source] = {}
    missing = []
    for c in el.clips:
        if c.source in out:
            continue
        path = (project / c.source).resolve()
        if not path.exists():
            missing.append(c.source)
            continue
        is_image = c.track == "photo" or path.suffix.lower() in _IMAGE_EXT
        try:
            info = media.probe(path)
        except media.MediaError as exc:
            raise ExportError(str(exc)) from None
        fps = Fraction(info.fps).limit_denominator(1001) if info.fps and not is_image else el.fps
        out[c.source] = Source(
            path=path, is_image=is_image,
            duration=Fraction(info.duration).limit_denominator(1_000_000) if not is_image else Fraction(0),
            timecode=_tc_seconds(info.timecode, fps) if info.timecode and not is_image else Fraction(0),
            fps=fps, width=info.width, height=info.height, has_audio=info.has_audio and not is_image,
        )
    if missing:
        raise ExportError("找不到這些素材，時間軸會接不上：" + "、".join(missing) + "。請確認素材還在專案資料夾裡。")
    return out


# ── SRT ──

def build_srt(el: EditList) -> str:
    subs = sorted((s for c in el.clips for s in c.subtitles), key=lambda s: (s.start, s.end))
    blocks = []
    for n, s in enumerate(subs, start=1):
        text = s.text.replace("\r", "").strip()
        blocks.append(f"{n}\n{_srt_time(_secs(el, s.start))} --> {_srt_time(_secs(el, s.end))}\n{text}\n")
    return "\n".join(blocks)


# ── FCPXML ──

def _spine(el: EditList) -> list[tuple[int, int, Clip | None]]:
    """主軌：口播依時間排好，中間沒有口播的地方補空白（gap）。"""
    total = max(c.timeline_out for c in el.clips)
    narr = sorted((c for c in el.clips if c.track == "narration"), key=lambda c: c.timeline_in)
    items: list[tuple[int, int, Clip | None]] = []
    pos = 0
    for c in narr:
        if c.timeline_in < pos:
            raise ExportError(f"口播段 {c.id} 和前一段在時間軸上重疊，Resolve 放不下")
        if c.timeline_in > pos:
            items.append((pos, c.timeline_in, None))
        items.append((c.timeline_in, c.timeline_out, c))
        pos = c.timeline_out
    if pos < total:
        items.append((pos, total, None))
    return items


def build_fcpxml(el: EditList, sources: dict[str, Source], title: str, card_clips: list[Clip] = ()) -> str:
    frame = _t(Fraction(el.fps_den, el.fps_num))
    res = [f'<format id="r0" name="kuencut {el.width}x{el.height}" frameDuration="{frame}" '
           f'width="{el.width}" height="{el.height}"/>']
    ids: dict[str, str] = {}
    for n, (rel, s) in enumerate(sources.items(), start=1):
        aid, fid = f"a{n}", f"f{n}"
        ids[rel] = aid
        uri = s.path.as_uri()
        if s.is_image:
            res.append(f'<format id="{fid}" width="{s.width}" height="{s.height}"/>')
            res.append(f'<asset id="{aid}" name={quoteattr(s.path.stem)} start="0s" duration="0s" hasVideo="1" '
                       f'format="{fid}" videoSources="1"><media-rep kind="original-media" src={quoteattr(uri)}/></asset>')
        else:
            res.append(f'<format id="{fid}" frameDuration="{_t(1 / s.fps)}" width="{s.width}" height="{s.height}"/>')
            audio = ' hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000"' if s.has_audio else ""
            res.append(f'<asset id="{aid}" name={quoteattr(s.path.stem)} start="{_t(s.timecode)}" duration="{_t(s.duration)}" '
                       f'hasVideo="1" format="{fid}" videoSources="1"{audio}>'
                       f'<media-rep kind="original-media" src={quoteattr(uri)}/></asset>')

    def clip_xml(c: Clip, offset: Fraction, lane: int | None = None, inner: str = "") -> str:
        s = sources[c.source]
        lane_attr = f' lane="{lane}"' if lane else ""
        name = quoteattr(f"{c.id} {s.path.stem}")
        dur = _t(_secs(el, c.length))
        if s.is_image:
            return (f'<video ref="{ids[c.source]}"{lane_attr} name={name} offset="{_t(offset)}" start="0s" '
                    f'duration="{dur}">{inner}</video>')
        start = s.timecode + _secs(el, c.source_in)
        # B-roll 只用畫面（與口播 Reels 的 mp4 一樣，聲音以口播為主）
        enable = ' srcEnable="video"' if c.track != "narration" else ""
        return (f'<asset-clip ref="{ids[c.source]}"{lane_attr} name={name} offset="{_t(offset)}" start="{_t(start)}" '
                f'duration="{dur}" tcFormat="NDF"{enable}>{inner}</asset-clip>')

    spine = _spine(el)
    overlays = sorted((c for c in [*el.clips, *card_clips] if c.track in _LANE), key=lambda c: c.timeline_in)
    cap_lane = 4 if card_clips else 3  # 字幕在所有畫面層的上面
    subs = sorted(((s, c) for c in el.clips for s in c.subtitles), key=lambda x: x[0].start)

    def parent_of(frame_no: int) -> int:
        return next(i for i, (a, b, _c) in enumerate(spine) if a <= frame_no < b)

    attached: dict[int, list[str]] = {i: [] for i in range(len(spine))}
    for c in overlays:
        i = parent_of(c.timeline_in)
        a, _b, parent = spine[i]
        local = (_secs(el, parent.source_in) + sources[parent.source].timecode) if parent else Fraction(0)
        attached[i].append(clip_xml(c, local + _secs(el, c.timeline_in - a), lane=_LANE[c.track]))
    for n, (s, _c) in enumerate(subs, start=1):
        i = parent_of(s.start)
        a, _b, parent = spine[i]
        local = (_secs(el, parent.source_in) + sources[parent.source].timecode) if parent else Fraction(0)
        attached[i].append(
            f'<caption lane="{cap_lane}" offset="{_t(local + _secs(el, s.start - a))}" name={quoteattr(s.text)} start="0s" '
            f'duration="{_t(_secs(el, s.end - s.start))}" role="SRT?captionFormat=SRT.zh-TW">'
            f'<text placement="bottom"><text-style ref="ts{n}">{escape(s.text)}</text-style></text>'
            f'<text-style-def id="ts{n}"><text-style font="Helvetica" fontSize="13" fontColor="1 1 1 1" '
            f'backgroundColor="0 0 0 1"/></text-style-def></caption>'
        )

    body = []
    for i, (a, b, c) in enumerate(spine):
        inner = "".join(attached[i])
        if c is None:
            body.append(f'<gap name="空白" offset="{_t(_secs(el, a))}" start="0s" '
                        f'duration="{_t(_secs(el, b - a))}">{inner}</gap>')
        else:
            body.append(clip_xml(c, _secs(el, a), inner=inner))
    total = _t(_secs(el, spine[-1][1]))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.10">\n'
        f'<resources>{"".join(res)}</resources>\n'
        f'<library><event name="kuencut"><project name={quoteattr(title)}>'
        f'<sequence format="r0" duration="{total}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">'
        f'<spine>\n{chr(10).join(body)}\n</spine></sequence></project></event></library>\n</fcpxml>\n'
    )


# ── OTIO ──

def _rt(value: Fraction, rate: Fraction) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate), "value": float(value * rate)}


def _range(start: Fraction, dur: Fraction, rate: Fraction) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(start, rate), "duration": _rt(dur, rate)}


def build_otio(el: EditList, sources: dict[str, Source], title: str, card_clips: list[Clip] = ()) -> str:
    rate = el.fps
    total = max(c.timeline_out for c in el.clips)

    def track(name: str, kind: str, clips: list[Clip]) -> dict:
        children, pos = [], 0
        for c in sorted(clips, key=lambda c: c.timeline_in):
            if c.timeline_in < pos:
                raise ExportError(f"{c.id} 和同一軌的前一段重疊，Resolve 放不下")
            if c.timeline_in > pos:
                children.append({"OTIO_SCHEMA": "Gap.1", "name": "", "metadata": {}, "effects": [], "markers": [],
                                 "source_range": _range(Fraction(0), _secs(el, c.timeline_in - pos), rate)})
            s = sources[c.source]
            start = Fraction(0) if s.is_image else s.timecode + _secs(el, c.source_in)
            avail = None if s.is_image else _range(s.timecode, s.duration, rate)
            children.append({
                "OTIO_SCHEMA": "Clip.2", "name": f"{c.id} {s.path.stem}", "metadata": {}, "effects": [], "markers": [],
                "enabled": True,
                "source_range": _range(start, _secs(el, c.length), rate),
                "media_references": {"DEFAULT_MEDIA": {
                    "OTIO_SCHEMA": "ExternalReference.1", "name": s.path.name, "metadata": {},
                    "available_range": avail, "available_image_bounds": None, "target_url": s.path.as_uri(),
                }},
                "active_media_reference_key": "DEFAULT_MEDIA",
            })
            pos = c.timeline_out
        return {"OTIO_SCHEMA": "Track.1", "name": name, "kind": kind, "metadata": {}, "effects": [], "markers": [],
                "enabled": True, "source_range": None, "children": children}

    narr = [c for c in el.clips if c.track == "narration"]
    tracks = [
        track("口播", "Video", narr),
        track("B-roll", "Video", [c for c in el.clips if c.track == "broll"]),
        track("照片", "Video", [c for c in el.clips if c.track == "photo"]),
        *([track("圖卡", "Video", list(card_clips))] if card_clips else []),
        track("口播聲音", "Audio", [c for c in narr if sources[c.source].has_audio]),
    ]
    doc = {
        "OTIO_SCHEMA": "Timeline.1", "name": title, "metadata": {"kuencut": {"width": el.width, "height": el.height}},
        "global_start_time": _rt(Fraction(0), rate),
        "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "effects": [], "markers": [],
                   "enabled": True, "source_range": None, "children": tracks},
    }
    del total
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


# ── 說明 ──

def build_guide(title: str, files: dict[str, str], el: EditList, n_cards: int = 0) -> str:
    fps = float(el.fps)
    fps_text = f"{fps:g}" if fps == int(fps) else f"{fps:.3f}"
    card_li = card_layer = card_note = ""
    if n_cards:
        card_li = (f'<li><code>{CARDS_DIR}</code> 資料夾：{n_cards} 張動畫圖卡，每張是一段透明背景的小影片'
                   '（時間軸會自動用到，不用另外匯入）</li>\n')
        # Resolve 匯入時會省掉空的層：片子沒有 B-roll／照片時圖卡會排在 V2，不一定是 V4（W3 實測）
        card_layer = "；動畫圖卡在最上面那一層（背景是透明的，看得到下面的畫面）"
        card_note = ('<li class="note">圖卡在 Resolve 裡是影片，<b>不能直接改上面的字</b>。'
                     '要改字、換樣式或拿掉，回 kuencut 的「剪輯」頁改好、套用，再重新輸出一次。</li>')
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8"><title>怎麼匯入 Resolve</title>
<style>body{{font-family:"Microsoft JhengHei",sans-serif;max-width:720px;margin:32px auto;padding:0 20px;
line-height:1.7;color:#222}}
h1{{font-size:24px}}h2{{font-size:18px;margin-top:28px}}code{{background:#f2f2f2;padding:1px 6px;border-radius:4px}}
li{{margin:6px 0}}.note{{background:#fff7e0;border-left:4px solid #e0a800;padding:8px 12px}}</style></head>
<body>
<h1>把「{escape(title)}」匯入 DaVinci Resolve</h1>
<p>這個資料夾裡有：</p>
<ul>
<li><code>{escape(files["fcpxml"])}</code>：時間軸檔（匯入這個）</li>
<li><code>{escape(files["srt"])}</code>：字幕檔</li>
<li><code>{escape(files["otio"])}</code>：另一種格式的時間軸檔（上面那個匯入不了時再用）</li>
{card_li}</ul>
<p class="note">素材沒有複製到這裡：時間軸直接指向專案資料夾裡的原始素材。
<b>專案資料夾不要搬走或改名</b>，不然 Resolve 會找不到素材。</p>

<p>下面的選單名稱照 Resolve 預設的英文介面寫。</p>

<h2>1. 開一個新專案</h2>
<ol>
<li>打開 DaVinci Resolve，在專案管理員點「New Project」，取個名字（例如片名）。</li>
</ol>

<h2>2. 匯入時間軸</h2>
<ol>
<li>上方選單 File → Import → Timeline…。</li>
<li>選這個資料夾裡的 <code>{escape(files["fcpxml"])}</code>，按「開啟」。</li>
<li>跳出「Load XML」視窗，裡面的選項不用改，直接按「Ok」。
素材會自動放進左上的素材區（Media Pool），時間軸的畫面大小 {el.width}×{el.height}、每秒 {fps_text} 格也會自動設好。</li>
<li>如果跳出要你輸入名字的小視窗，是因為專案裡已經有同名的時間軸：換個名字再按「Ok」。</li>
</ol>

<h2>3. 加上字幕（一定要做）</h2>
<p>字幕不會跟著時間軸一起進來，要另外放：</p>
<ol>
<li>File → Import → Subtitle…，選 <code>{escape(files["srt"])}</code>。
字幕檔會出現在左上的素材區，還不在時間軸上。</li>
<li>在時間軸左邊的軌道名稱（V1、V2…）上按右鍵 →「Add Subtitle Track」，會多一條 ST1 字幕軌。</li>
<li>把素材區裡的字幕檔拖到 ST1 軌的最左邊（貼齊 00:00:00:00），字幕就會出現在對的時間。</li>
</ol>

<h2>4. 檢查一下</h2>
<ul>
<li>從頭播一遍：片段順序、B-roll 出現的位置、字幕，應該和你在 kuencut 剪好的一樣。</li>
<li>口播在 V1，B-roll 在 V2、照片在 V3{card_layer}；B-roll 本身的聲音沒有帶進來（只有口播的聲音）。</li>
{card_note}
<li>如果某個片段變成紅色、顯示「Media Offline」，是素材被搬走或改名了：把專案資料夾放回原位再打開。</li>
</ul>
<p>有問題就把 Resolve 的畫面截圖給協助你的人。</p>
</body></html>
"""


# ── 輸出 ──

def _safe_name(title: str) -> str:
    name = "".join(ch for ch in title if ch not in '<>:"/\\|?*' and ord(ch) >= 32).strip().rstrip(". ")
    return name[:60] or "kuencut"


def export(project: Path, edit_list_name: str = edit_list_fmt.FILENAME, *, title: str = "",
           now: datetime | None = None) -> dict:
    """輸出到新資料夾，回傳 {"folder": 資料夾, "files": {種類: 檔名}}。"""
    project = Path(project)
    rel = Path(edit_list_name)
    if rel.is_absolute() or ".." in rel.parts or rel.suffix != ".json":
        raise ExportError("剪輯清單的檔名不對")
    try:
        el = edit_list_fmt.load(project / rel)
    except FormatError as exc:
        raise ExportError(f"剪輯清單讀不了：{exc}") from None
    if not el.clips:
        raise ExportError("剪輯清單是空的，沒有東西可以輸出")
    title = title.strip() or project.name
    sources = _sources(project, el)
    placed = cards.placed_for(project, el)
    rendered = [cards.render(project, p, el.fps) for p in placed]  # 先做好，做失敗就不留半個輸出資料夾
    name = _safe_name(title)
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    folder = project.joinpath(*EXPORT_DIR, f"{name}_{stamp}")
    n = 2
    while folder.exists():
        folder = project.joinpath(*EXPORT_DIR, f"{name}_{stamp}_{n}")
        n += 1
    files = {"fcpxml": f"{name}.fcpxml", "otio": f"{name}.otio", "srt": f"{name}.srt", "guide": GUIDE_NAME}
    folder.mkdir(parents=True)
    try:
        return _write(project, folder, el, sources, title, files, placed, rendered)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # 不留下半個輸出資料夾
        raise


def _write(project: Path, folder: Path, el: EditList, sources: dict[str, Source], title: str, files: dict[str, str],
           placed: list, rendered: list[Path]) -> dict:
    card_clips: list[Clip] = []
    if placed:
        # 圖卡影片複製到這次的輸出資料夾：時間軸指向這裡，之後在 kuencut 改圖卡也不會改到這一份
        (folder / CARDS_DIR).mkdir()
        for k, (p, src) in enumerate(zip(placed, rendered, strict=True), start=1):
            dst = folder / CARDS_DIR / f"圖卡{k:02d}_第{p.card.row}列.mov"
            shutil.copyfile(src, dst)
            card_clips.append(Clip(id=f"g{k:03d}", track="card", source=dst.relative_to(project).as_posix(),
                                   source_in=0, source_out=p.length, timeline_in=p.start, script_row=p.card.row))
        sources.update(_sources(project, EditList(fps_num=el.fps_num, fps_den=el.fps_den, width=el.width,
                                                  height=el.height, clips=card_clips)))
    content = {
        "fcpxml": build_fcpxml(el, sources, title, card_clips),
        "otio": build_otio(el, sources, title, card_clips),
        "srt": build_srt(el),
        "guide": build_guide(title, files, el, len(card_clips)),
    }
    for kind, fname in files.items():
        # SRT 用 UTF-8 加 BOM：Resolve 與 Windows 的字幕工具才不會把中文讀成亂碼
        encoding = "utf-8-sig" if kind == "srt" else "utf-8"
        (folder / fname).write_text(content[kind], encoding=encoding, newline="\n" if kind != "srt" else "\r\n")
    return {"folder": str(folder), "files": files, "cards": len(card_clips)}
