"""動畫圖卡（LK-10）：照腳本表「呈現建議」在對的那一句放上簡單的動畫圖卡。

- 存在專案資料夾根目錄的 `cards.json`（格式見 `docs/FORMATS.md`〈圖卡〉）。圖卡跟著「腳本第幾列」走，
  不跟著秒數走：剪輯頁與 A／B／C 三個版本都從自己的剪輯清單現算位置，B 版換了開場也會跟著句子走。
- 三種固定樣式：大標題（彈出）、清單（2～4 點一點一點出現）、數字強調（大數字＋一行小字）。
- 只看呈現建議寫了「圖卡」或「字卡」的列；Claude 決定樣式與字，連不上 Claude 就照呈現建議裡的字先放。
- 重新剪輯（套用修改）不會洗掉使用者改過的圖卡：只有那幾列的台詞或呈現建議改過才重新建議。
- 每張圖卡用 ffmpeg 做成一段透明背景的小影片（ProRes 4444），mp4 疊上去燒進畫面、Resolve 放在自己那一層。
  同樣內容做過就不再做（存在 `cut/cards/`）。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from kuencut import claude_cli, jsonfile, media, projects
from kuencut.formats import _schema as s
from kuencut.formats.edit_list import EditList
from kuencut.formats.script_sheet import ScriptSheet
from kuencut.jsonfile import FormatError

FILENAME = "cards.json"
FORMAT_ID = "kuencut.cards"
VERSION = 1
CACHE_DIR = ("cut", "cards")

STYLES = ("title", "list", "number")
STYLE_NAMES = {"title": "大標題", "list": "清單", "number": "數字強調"}
# 每種樣式要幾行字：大標題 1 行、清單 2～4 點、數字強調 2 行（大數字、小字；小字可以空白）
LINE_COUNTS = {"title": (1, 1), "list": (2, 4), "number": (2, 2)}
MAX_CHARS = {"title": 12, "list": 10, "number": 12}  # 每行最多幾個字（畫面放得下、看得完）
BIG_CHARS = 8  # 數字強調的大數字最多幾個字
WANT_WORDS = ("圖卡", "字卡")

MIN_SECONDS = 1.0  # 一句太短時，圖卡至少停這麼久（不壓到下一張）
POP = 0.3  # 彈出動畫多長
FADE_OUT = 0.2
ITEM_IN = 0.25  # 清單每一點滑進來多長
DRIFT = 0.04  # 大標題、大數字彈出後整段慢慢放大多少
RENDER_REV = 2  # 改了畫法就加一，舊的暫存影片自動作廢

# 版面以 1080×1920 為準：放在上半部，避開最下面的字幕區與畫面正中間（人臉常在的地方）
CANVAS = (1080, 1920)
TITLE_Y = 430  # 大標題的中心
NUMBER_Y = 420  # 大數字的中心
LIST_TOP = 300  # 清單第一點的上緣
SAFE_BOTTOM = 900  # 圖卡任何東西都不超過這條線（字幕最高的樣式從 1300 左右開始）
ACCENT = "0xFFE600"  # 與黃字字幕同一個黃
PANEL = "black@0.55"

Asker = Callable[..., dict]


class CardError(Exception):
    """給使用者看的白話錯誤。"""


@dataclass
class Card:
    id: str  # c1、c2…，整份不重複
    row: int  # 腳本表第幾列
    style: str  # STYLES 其中之一
    lines: list[str]  # 大標題 1 行；清單每點 1 行；數字強調 [大數字, 小字]


@dataclass
class CardSet:
    sheet_hash: str  # 產生建議當時，那幾列台詞與呈現建議的指紋
    note: str = ""  # 給使用者看的說明（例：這次沒連上 Claude）
    cards: list[Card] = field(default_factory=list)


# ── 讀寫 ──

_HEADER_KEYS = ("format", "version", "sheet_hash", "note", "cards")
_CARD_KEYS = ("id", "row", "style", "lines")


def check_lines(style: str, lines: list[str], where: str) -> list[str]:
    """檢查一張圖卡的字：行數對、第一行不空白、每行不超過字數。回傳整理過的字。"""
    lines = [str(x).strip() for x in lines]
    if style == "number":
        lines = (lines + ["", ""])[:2] if len(lines) <= 2 else lines
    elif style == "list":
        lines = [x for x in lines if x]
    lo, hi = LINE_COUNTS[style]
    if not lo <= len(lines) <= hi:
        want = f"{lo} 行" if lo == hi else f"{lo}～{hi} 點"
        raise FormatError(f"{where}是「{STYLE_NAMES[style]}」，要 {want}字，現在是 {len(lines)} 行")
    if not lines[0]:
        raise FormatError(f"{where}的字不能空白")
    for i, x in enumerate(lines):
        limit = BIG_CHARS if style == "number" and i == 0 else MAX_CHARS[style]
        if len(x) > limit:
            raise FormatError(f"{where}的「{x}」太長了，最多 {limit} 個字")
    return lines


def from_dict(data) -> CardSet:
    obj = s.expect_header(data, FORMAT_ID, VERSION, _HEADER_KEYS)
    out = CardSet(sheet_hash=s.expect_str(obj["sheet_hash"], "指紋（sheet_hash）"),
                  note=s.expect_str(obj["note"], "說明（note）"))
    seen_id, seen_row = set(), set()
    for i, raw in enumerate(s.expect_list(obj["cards"], "cards"), start=1):
        where = f"第 {i} 張圖卡"
        c = s.expect_object(raw, where, _CARD_KEYS)
        card = Card(
            id=s.expect_str(c["id"], f"{where}的代號（id）"),
            row=s.expect_int(c["row"], f"{where}的列號（row）", minimum=1),
            style=s.expect_choice(c["style"], f"{where}的樣式（style）", STYLES),
            lines=[s.expect_str(x, f"{where}的字") for x in s.expect_list(c["lines"], f"{where}的字（lines）")],
        )
        if check_lines(card.style, card.lines, where) != card.lines:
            raise FormatError(f"{where}的字格式不對")
        if card.id in seen_id:
            raise FormatError(f"{where}的代號 {card.id} 重複了")
        if card.row in seen_row:
            raise FormatError(f"第 {card.row} 列放了兩張圖卡，一句只能放一張")
        seen_id.add(card.id)
        seen_row.add(card.row)
        out.cards.append(card)
    return out


def to_dict(cs: CardSet) -> dict:
    data = {"format": FORMAT_ID, "version": VERSION, "sheet_hash": cs.sheet_hash, "note": cs.note,
            "cards": [{"id": c.id, "row": c.row, "style": c.style, "lines": list(c.lines)} for c in cs.cards]}
    from_dict(data)
    return data


def load(folder: Path) -> CardSet | None:
    path = Path(folder) / FILENAME
    if not path.exists():
        return None
    return from_dict(jsonfile.read_json(path))


def save(folder: Path, cs: CardSet) -> None:
    jsonfile.write_json(Path(folder) / FILENAME, to_dict(cs))


# ── 產生建議 ──


def wants_card(presentation: str) -> bool:
    return any(w in presentation for w in WANT_WORDS)


def sheet_hash(sheet: ScriptSheet) -> str:
    rows = [(r.row, r.line, r.presentation) for r in sheet.rows if wants_card(r.presentation)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


SCHEMA = {
    "type": "object",
    "properties": {
        "cards": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "row": {"type": "integer", "description": "腳本表的列號"},
                    "style": {"type": "string", "enum": list(STYLES)},
                    "lines": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["row", "style", "lines"],
            },
        },
    },
    "required": ["cards"],
}

SYSTEM = (
    "你是 Instagram Reels 的剪輯助理，幫口播短片放畫面上的動畫圖卡。使用者會給你幾列腳本：列號、台詞、呈現建議。"
    "每一列放一張圖卡，從三種樣式挑一種：\n"
    "- title（大標題）：一句重點字，lines 只有 1 行，12 字以內。\n"
    "- list（清單）：台詞裡列舉了 2～4 件事，lines 每點 1 行，每點 10 字以內，照講到的順序。\n"
    "- number（數字強調）：重點是價錢、數量、年份、時間，lines 是 [大數字, 一行小字]；"
    "大數字 8 字以內（例：「$20」「3 分鐘」「1975」），小字 12 字以內說明那是什麼（例：「一張黑膠」），"
    "沒有適合的小字就給空字串。\n"
    "字從台詞或呈現建議裡取，要短、白話、繁體中文；呈現建議裡用引號寫好的字優先照用。不要加表情符號。"
)


def build_prompt(rows: list[tuple[int, str, str]]) -> str:
    body = "\n".join(f"第 {n} 列｜台詞：{line or '（沒有台詞）'}｜呈現建議：{pres}" for n, line, pres in rows)
    return f"這幾列要放圖卡：\n{body}\n\n每一列給一張圖卡。"


_QUOTED = re.compile(r"[「『\"“]([^」』\"”]+)[」』\"”]")
_HAS_DIGIT = re.compile(r"[0-9０-９]")


def _short(text: str, n: int) -> str:
    return text.strip().strip("，。！？、,.!? ")[:n]


def fallback_card(row: int, line: str, presentation: str) -> tuple[str, list[str]]:
    """沒有 Claude 時：用呈現建議裡用引號寫好的字；短又有數字就當數字強調，不然當大標題。"""
    m = _QUOTED.search(presentation)
    text = _short(m.group(1) if m else line, MAX_CHARS["title"]) or f"第 {row} 列"
    if _HAS_DIGIT.search(text) and len(text) <= BIG_CHARS:
        return "number", [text, ""]
    return "title", [text]


def _from_claude(style: str, lines: list[str]) -> list[str]:
    if style == "number":
        lines = [_short(lines[0] if lines else "", BIG_CHARS), _short(lines[1] if len(lines) > 1 else "", 12)]
    else:
        lines = [_short(x, MAX_CHARS[style]) for x in lines]
        lines = [x for x in lines if x][: LINE_COUNTS[style][1]]
    return check_lines(style, lines, "圖卡")


def suggest(sheet: ScriptSheet, folder: Path | None = None, asker: Asker | None = None) -> tuple[list[Card], str]:
    """回傳 (圖卡, 給使用者看的說明)。呈現建議沒寫圖卡的列不放，也不問 Claude。"""
    rows = [(r.row, r.line, r.presentation) for r in sheet.rows if wants_card(r.presentation)]
    if not rows:
        return [], ""
    reply, note = None, ""
    try:
        reply = (asker or claude_cli.ask_structured)(build_prompt(rows), schema=SCHEMA, system_prompt=SYSTEM,
                                                     cwd=folder, timeout=300)
    except claude_cli.ClaudeError as exc:
        note = f"這次沒連上 Claude（{exc.status.message}），圖卡先照呈現建議裡的字放，可以在下面改"
    picked: dict[int, tuple[str, list[str]]] = {}
    wanted = {n for n, _l, _p in rows}
    items = reply.get("cards", []) if isinstance(reply, dict) else []
    for item in items if isinstance(items, list) else []:
        try:
            row, style = int(item["row"]), str(item["style"])
            if row in wanted and row not in picked and style in STYLES:
                picked[row] = (style, _from_claude(style, [str(x) for x in item.get("lines", [])]))
        except (KeyError, TypeError, ValueError, FormatError):
            continue
    cards = []
    for n, line, pres in rows:
        style, lines = picked.get(n) or fallback_card(n, line, pres)
        cards.append(Card(id=f"c{len(cards) + 1}", row=n, style=style, lines=lines))
    if reply is not None and len(picked) < len(rows):
        note = f"Claude 有 {len(rows) - len(picked)} 張沒給好，那幾張先照呈現建議裡的字放"
    return cards, note


def ensure(folder: Path, sheet: ScriptSheet, asker: Asker | None = None) -> CardSet:
    """剪輯時呼叫：還沒有圖卡、或放圖卡那幾列的台詞／呈現建議改過，才重新建議；不然保留使用者改過的。"""
    folder = Path(folder)
    h = sheet_hash(sheet)
    try:
        cur = load(folder)
    except FormatError:
        cur = None
    if cur is not None and cur.sheet_hash == h:
        return cur
    cards, note = suggest(sheet, folder, asker)
    if cur is not None and cur.cards:
        note = "腳本表放圖卡的那幾列改過了，圖卡重新建議了一次" + (f"；{note}" if note else "")
    cs = CardSet(sheet_hash=h, note=note, cards=cards)
    save(folder, cs)
    return cs


# ── 使用者的修改 ──


def update(folder: Path, edits, sheet: ScriptSheet) -> CardSet:
    """剪輯頁送來的修改：改字、換樣式、移到別句、拿掉。全部檢查過才存，有一筆不對整批不存。"""
    cs = load(folder)
    if cs is None:
        raise CardError("這支片還沒有圖卡，先剪一次")
    if not isinstance(edits, list):
        raise CardError("圖卡的修改格式不對")
    by_id = {c.id: c for c in cs.cards}
    rows = {r.row for r in sheet.rows}
    removed = set()
    for e in edits:
        if not isinstance(e, dict) or str(e.get("id")) not in by_id:
            raise CardError("要改的圖卡找不到，重新整理一下再改")
        card = by_id[str(e["id"])]
        if e.get("remove"):
            removed.add(card.id)
            continue
        if "style" in e:
            if e["style"] not in STYLES:
                raise CardError("圖卡樣式只能是大標題、清單、數字強調")
            card.style = e["style"]
        if "lines" in e:
            if not isinstance(e["lines"], list):
                raise CardError("圖卡的字格式不對")
            card.lines = [str(x) for x in e["lines"]]
        if "row" in e:
            try:
                row = int(e["row"])
            except (TypeError, ValueError):
                raise CardError("要移到第幾列沒寫對") from None
            if row not in rows:
                raise CardError(f"腳本表沒有第 {row} 列")
            card.row = row
        try:
            card.lines = check_lines(card.style, card.lines, f"第 {card.row} 列的圖卡")
        except FormatError as exc:
            raise CardError(str(exc)) from None
    kept = [c for c in cs.cards if c.id not in removed]
    taken: set[int] = set()
    for c in kept:
        if c.row in taken:
            raise CardError(f"第 {c.row} 列已經有一張圖卡了，一句只能放一張")
        taken.add(c.row)
    cs.cards = sorted(kept, key=lambda c: c.row)
    cs.note = ""
    save(folder, cs)
    return cs


# ── 放在時間軸的哪裡 ──


@dataclass
class Placed:
    card: Card
    start: int  # 時間軸格數（含）
    end: int  # 時間軸格數（不含）
    items: list[int]  # 清單每一點出現的時間（相對 start 的格數）；其他樣式是 [0]

    @property
    def length(self) -> int:
        return self.end - self.start


def _bare(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?「」『』：:；;（）()]+", "", text)


def place(el: EditList, cs: CardSet | None) -> list[Placed]:
    """照剪輯清單算每張圖卡從第幾格到第幾格：那句開始講就出現、講完收；那句沒剪進去的圖卡不放。"""
    if cs is None or not cs.cards or not el.clips:
        return []
    total = max(c.timeline_out for c in el.clips)
    spans = []
    for card in cs.cards:
        clips = [c for c in el.clips if c.script_row == card.row and c.track == "narration"] or \
                [c for c in el.clips if c.script_row == card.row]
        if clips:
            spans.append((min(c.timeline_in for c in clips), max(c.timeline_out for c in clips), card, clips))
    spans.sort(key=lambda x: x[0])
    min_len = el.seconds_to_frames(MIN_SECONDS)
    out: list[Placed] = []
    for i, (a, b, card, clips) in enumerate(spans):
        limit = min(spans[i + 1][0] if i + 1 < len(spans) else total, total)
        b = max(min(max(b, a + min_len), limit), a + 1)
        out.append(Placed(card=card, start=a, end=b, items=_item_times(card, a, b, clips)))
    return out


def _item_times(card: Card, a: int, b: int, clips) -> list[int]:
    """清單每一點什麼時候出現：找到講到那一點的字幕就跟著出現，找不到就平均分配。"""
    if card.style != "list":
        return [0]
    n, dur = len(card.lines), b - a
    subs = sorted((sub for c in clips for sub in c.subtitles), key=lambda x: x.start)
    times, last = [], 0
    for k, item in enumerate(card.lines):
        key = _bare(item)[:2]
        hit = next((sub.start - a for sub in subs if key and key in _bare(sub.text) and sub.start - a >= last), None)
        t = 0 if k == 0 else (hit if hit is not None else round(k * dur * 0.7 / n))
        t = min(max(t, last), max(dur - 1, 0))
        times.append(t)
        last = t
    return times


def motion_spans(el: EditList, placed: list[Placed]) -> list[tuple[float, float]]:
    """圖卡在畫面上的時間（秒）。圖卡一直在動（彈出、慢慢放大、一點一點出現、淡出），
    二次驗證把這段時間當成畫面有在變，不標「畫面停住」。"""
    return sorted((float(el.frames_to_seconds(p.start)), float(el.frames_to_seconds(p.end))) for p in placed)


def placed_for(folder: Path, el: EditList) -> list[Placed]:
    """讀專案的圖卡並排到這份剪輯清單上。沒有圖卡（或檔案壞了）就是空的，剪輯照舊。"""
    try:
        return place(el, load(folder))
    except FormatError:
        return []


# ── 做成透明背景的小影片 ──


def font_file() -> str:
    """專案字型（Chiron GoRound Bold，放在 kuencut 設定資料夾的 fonts\\）；沒有就用 Windows 內建的微軟正黑體粗體。"""
    custom = sorted((projects.app_home() / "fonts").glob("ChironGoRoundBold*.ttf"))
    if custom:
        return str(custom[0])
    for cand in (Path("C:/Windows/Fonts/msjhbd.ttc"), Path("C:/Windows/Fonts/NotoSansTC-VF.ttf")):
        if cand.exists():
            return str(cand)
    return ""


def _units(text: str) -> float:
    """估計字寬（以字型大小為 1）：中文全形 1、英數半形 0.6。"""
    return sum(0.6 if ord(ch) < 0x2E80 else 1.0 for ch in text) or 1.0


def _esc(path: str) -> str:
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


@dataclass
class _Text:
    text: str
    size: int
    color: str
    x: str  # drawtext 的 x 運算式
    border: int = 6


@dataclass
class _Element:
    w: int
    h: int
    cx: float  # 元件中心在畫面上的位置（1080×1920 為準）
    cy: float
    appear: float  # 第幾秒出現（相對圖卡開始）
    motion: str  # pop（彈出）｜slide（從左滑進）｜rise（往上浮出）
    text: _Text
    panel: bool = True
    bullet: bool = False

    @property
    def bottom(self) -> float:
        return self.cy + self.h / 2


def layout(p: Placed, fps: Fraction) -> list[_Element]:
    """排版。字比較長就縮小字級，不會超出畫面。"""
    card = p.card
    els: list[_Element] = []
    if card.style == "title":
        text = card.lines[0]
        size = int(min(104, 880 / _units(text)))
        els.append(_Element(w=int(_units(text) * size + 100), h=int(size * 1.7), cx=CANVAS[0] / 2, cy=TITLE_Y,
                            appear=0, motion="pop", text=_Text(text, size, "white", "(w-text_w)/2")))
    elif card.style == "number":
        big, small = card.lines[0], card.lines[1]
        size = int(min(230, 940 / _units(big)))
        els.append(_Element(w=int(_units(big) * size + 60), h=int(size * 1.35), cx=CANVAS[0] / 2, cy=NUMBER_Y,
                            appear=0, motion="pop", panel=False,
                            text=_Text(big, size, ACCENT, "(w-text_w)/2", border=10)))
        if small:
            ss = int(min(68, 880 / _units(small)))
            els.append(_Element(w=int(_units(small) * ss + 80), h=int(ss * 1.7), cx=CANVAS[0] / 2,
                                cy=NUMBER_Y + size * 0.68 + ss, appear=0.2, motion="rise",
                                text=_Text(small, ss, "white", "(w-text_w)/2")))
    else:
        size = int(min(72, 820 / max(_units(x) for x in card.lines)))
        row_h, gap = int(size * 1.6), int(size * 0.3)
        for k, item in enumerate(card.lines):
            w = int(_units(item) * size + size * 1.6 + 60)
            els.append(_Element(w=w, h=row_h, cx=90 + w / 2, cy=LIST_TOP + k * (row_h + gap) + row_h / 2,
                                appear=float(Fraction(p.items[k]) / fps), motion="slide", bullet=True,
                                text=_Text(item, size, "white", f"{int(size * 1.3)}")))
    return els


def _graph(els: list[_Element], dur: float, fps: Fraction, font: str, tmp: Path) -> str:
    fps_s = f"{fps.numerator}/{fps.denominator}"
    parts = [f"color=c=black@0.0:s={CANVAS[0]}x{CANVAS[1]}:r={fps_s}:d={dur:.4f},format=rgba[b0]"]
    cur = "b0"
    for i, e in enumerate(els):
        t = e.text
        tf = tmp / f"t{i}.txt"
        tf.write_text(t.text, encoding="utf-8")
        chain = f"color=c=black@0.0:s={e.w}x{e.h}:r={fps_s}:d={dur:.4f},format=rgba"
        if e.panel:
            chain += f",drawbox=x=0:y=0:w=iw:h=ih:color={PANEL}:t=fill:replace=1"
        if e.bullet:
            bs = int(t.size * 0.42)
            chain += f",drawbox=x={int(t.size * 0.5)}:y=(ih-{bs})/2:w={bs}:h={bs}:color={ACCENT}:t=fill:replace=1"
        ff = f":fontfile='{_esc(font)}'" if font else ""
        chain += (f",drawtext=textfile='{_esc(str(tf))}'{ff}:expansion=none:fontsize={t.size}:fontcolor={t.color}"
                  f":borderw={t.border}:bordercolor=black:x={t.x}:y=(h-th)/2")
        a = e.appear
        if e.motion == "pop":
            p = f"min(max((t-{a:.3f})/{POP},0),1)"
            # 彈出（先衝大一點再回來），之後整段慢慢放大 4%，圖卡一直有在動
            grow = f"(0.6+0.4*(1+2.70158*pow({p}-1,3)+1.70158*pow({p}-1,2)))*(1+{DRIFT}*t/{dur:.4f})"
            chain += f",scale=w='max(2,trunc(iw*{grow}/2)*2)':h=-2:eval=frame"
        chain += (f",fade=t=in:st={a:.3f}:d=0.15:alpha=1"
                  f",fade=t=out:st={max(0.0, dur - FADE_OUT):.3f}:d={FADE_OUT}:alpha=1")
        parts.append(chain + f"[e{i}]")
        slide = f"(1-min(max((t-{a:.3f})/{ITEM_IN},0),1))"
        if e.motion == "slide":
            x, y = f"{e.cx - e.w / 2:.1f}-60*{slide}", f"{e.cy - e.h / 2:.1f}"
        elif e.motion == "rise":
            x, y = f"{e.cx - e.w / 2:.1f}", f"{e.cy - e.h / 2:.1f}+30*{slide}"
        else:
            x, y = f"{e.cx:.1f}-w/2", f"{e.cy:.1f}-h/2"
        parts.append(f"[{cur}][e{i}]overlay=x='{x}':y='{y}':format=auto[b{i + 1}]")
        cur = f"b{i + 1}"
    parts.append(f"[{cur}]null[out]")
    return ";\n".join(parts)


def cache_key(p: Placed, fps: Fraction, font: str) -> str:
    raw = json.dumps([RENDER_REV, p.card.style, p.card.lines, p.length, p.items, str(fps), Path(font).name],
                     ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def render(folder: Path, p: Placed, fps: Fraction) -> Path:
    """做出一張圖卡的透明背景影片（1080×1920、ProRes 4444），回傳檔案路徑。同樣內容做過就直接用。"""
    font = font_file()
    d = Path(folder).joinpath(*CACHE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{cache_key(p, fps, font)}.mov"
    if out.exists():
        return out
    tmp = d / f".tmp-{uuid.uuid4().hex[:8]}"
    tmp.mkdir()
    try:
        dur = float(Fraction(p.length) / fps)
        graph = tmp / "card.txt"
        graph.write_text(_graph(layout(p, fps), dur, fps, font, tmp), encoding="utf-8")
        part = tmp / "card.mov"
        media.run(["ffmpeg", "-filter_complex_script", str(graph), "-map", "[out]", "-frames:v", str(p.length),
                   "-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-vendor", "apl0",
                   str(part)], timeout=300)
        part.replace(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


# ── 給剪輯頁看的清單 ──


def summary(folder: Path, el: EditList | None, sheet: ScriptSheet | None) -> dict:
    base = {"styles": STYLE_NAMES,
            "limits": {k: {"min": a, "max": b, "chars": MAX_CHARS[k]} for k, (a, b) in LINE_COUNTS.items()},
            "big_chars": BIG_CHARS}
    try:
        cs = load(folder)
    except FormatError as exc:
        return {**base, "cards": [], "note": f"圖卡檔壞掉了，讀不出來（{exc}）；重新剪一次會重新建議"}
    if cs is None:
        return {**base, "cards": [], "note": ""}
    lines = {r.row: r.line for r in sheet.rows} if sheet else {}
    placed = {p.card.id: p for p in (place(el, cs) if el else [])}
    out = []
    for c in cs.cards:
        p = placed.get(c.id)
        out.append({"id": c.id, "row": c.row, "line": lines.get(c.row, ""), "style": c.style, "lines": c.lines,
                    "start": round(float(el.frames_to_seconds(p.start)), 1) if p else None,
                    "end": round(float(el.frames_to_seconds(p.end)), 1) if p else None})
    return {**base, "cards": out, "note": cs.note}
