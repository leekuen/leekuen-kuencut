"""自動粗剪（LK-04）：照腳本表順序排口播、去掉重錄與空白停頓、上字幕，寫出剪輯清單。

節奏規則（沿用 video-use／vlog-pacing／kuen-video-editing）：
- 只在字和字之間下刀；每刀前面留 0.08 秒、後面留 0.12 秒（都在 30～200 毫秒之間）。
- 停頓超過 0.4 秒才剪；剪完那裡還留 0.2 秒的氣口。停頓裡其實有聲音（笑聲、沒被聽出來的字）就不剪。
- 句尾往後找到聲音真正結束的地方再收（逐字稿常常漏掉句尾最後一個字）。
- 所有剪點對齊時間軸的格（30 格／秒）：起點無條件捨去、終點無條件進位。
- 同一句講了好幾次：預設用最後一次完整講完的。

拿不準的（哪一次比較好、這段停頓要不要剪）列給使用者，附前後約 7 秒的片段讓他聽。
使用者的選擇存在專案資料夾的 kuencut-cut.json；個人習慣（改過的字、留下的停頓、換回的重錄）
存在 kuencut 設定資料夾的 habits.json，下一支片照著做。
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from kuencut import footage, jsonfile, media, projects, subtitles, transcribe
from kuencut.formats import edit_list
from kuencut.formats.script_sheet import ScriptSheet
from kuencut.jsonfile import FormatError

PRE_PAD = 0.08  # 每刀前面留的空間（秒）
POST_PAD = 0.12  # 每刀後面留的空間
MAX_PAUSE = 0.4  # 超過這麼長的停頓才剪
SURE_PAUSE = 0.6  # 超過這麼長的停頓有把握直接剪；0.4～0.6 秒之間的列給使用者
VOICED_LIMIT = 0.15  # 停頓裡有聲音的部分超過這個比例，就不當停頓
TAIL_EXTEND = 0.3  # 句尾往後找聲音結束的地方，最多找多遠
COMPLETE = 0.8  # 台詞講到八成以上才算「完整講完」
CLOSE_SCORE = 0.15  # 別次比預設那次好這麼多以上，就列給使用者選
REVIEW_SPAN = 3.5  # 給使用者聽的片段：剪點前後各幾秒
SUB_GAP = 0.3  # 字幕在這麼長的停頓處換下一句
SUB_TAIL = 0.25  # 字幕在最後一個字講完後多留多久

FPS_NUM, FPS_DEN = 30, 1
WIDTH, HEIGHT = 1080, 1920
CUT_FILE = "kuencut-cut.json"
CUT_FORMAT = "kuencut.cut"
CUT_VERSION = 1
HABITS_FILE = "habits.json"


class CutError(Exception):
    """給使用者看的白話錯誤。"""


@dataclass(frozen=True)
class Pacing:
    """節奏：停頓多長才剪、有把握直接剪的長度、每句講完後多留的氣口。LK-06 的版本用不同的節奏。"""

    max_pause: float = MAX_PAUSE
    sure_pause: float = SURE_PAUSE
    row_tail: float = 0.0  # 每一列最後一個字講完後，多留幾秒（不超過下一個字）
    use_habits: bool = True  # 照個人習慣留下比較短的停頓


DEFAULT_PACING = Pacing()


# ── 存檔：這支片的選擇、個人習慣 ──


def empty_choices() -> dict:
    return {"takes": {}, "skip_rows": [], "keep_pauses": [], "cut_pauses": [], "subs": {}}


def load_cut(folder: Path) -> dict:
    path = Path(folder) / CUT_FILE
    if not path.exists():
        return {"format": CUT_FORMAT, "version": CUT_VERSION, "choices": empty_choices(), "result": None}
    data = jsonfile.read_json(path)
    if not isinstance(data, dict) or data.get("format") != CUT_FORMAT or data.get("version") != CUT_VERSION:
        raise FormatError("剪輯設定（kuencut-cut.json）看不懂")
    return data


def save_cut(folder: Path, data: dict) -> None:
    jsonfile.write_json(Path(folder) / CUT_FILE, data)


def load_habits(home: Path | None = None) -> dict:
    path = (home or projects.app_home()) / HABITS_FILE
    base = {"format": "kuencut.habits", "version": 1, "word_map": {}, "kept_pause_gaps": [],
            "take_default_kept": 0, "take_switched_to_best": 0}
    if not path.exists():
        return base
    try:
        data = jsonfile.read_json(path)
        return {**base, **{k: data[k] for k in base if k in data}}
    except FormatError:
        return base


def save_habits(habits: dict, home: Path | None = None) -> None:
    jsonfile.write_json((home or projects.app_home()) / HABITS_FILE, habits)


# ── 規劃 ──


@dataclass
class Piece:
    source: str  # 素材代號
    row: int
    start: float  # 素材裡的秒數
    end: float
    words: list[int] = field(default_factory=list)  # 這一段包含的字（逐字稿索引）


@dataclass
class Review:
    id: str
    kind: str  # take｜pause
    row: int
    source: str
    at: float  # 要聽的地方（素材秒數）
    span: tuple[float, float]  # 片段範圍
    text: str  # 白話說明
    options: list[dict]
    choice: str

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "row": self.row, "source": self.source, "at": round(self.at, 2),
                "span": [round(self.span[0], 2), round(self.span[1], 2)], "text": self.text,
                "options": self.options, "choice": self.choice}


@dataclass
class Plan:
    pieces: list[Piece]
    reviews: list[Review]
    skipped_rows: list[dict]  # 沒剪進去的列與原因
    pause_stats: dict
    take_stats: dict


def _voiced(voice: np.ndarray, a: float, b: float) -> float:
    i, j = int(a / transcribe.HOP), max(int(a / transcribe.HOP) + 1, int(b / transcribe.HOP))
    seg = voice[i:j]
    return float(np.mean(seg)) if len(seg) else 0.0


def _tail(voice: np.ndarray, t: float, limit: float) -> float:
    """從 t 往後找聲音結束的地方（最多到 limit）。"""
    i = int(t / transcribe.HOP)
    stop = min(len(voice), int(limit / transcribe.HOP))
    while i < stop and voice[i]:
        i += 1
    return max(t, i * transcribe.HOP)


def choose_take(takes: list[dict], habits: dict) -> tuple[int, bool]:
    """選哪一次；回傳（索引, 有沒有把握）。

    預設：最後一次完整講完的。使用者常常改選分數最高那次（≥3 次而且比照預設的多）→ 改預設分數最高那次。
    """
    if len(takes) == 1:
        return 0, True
    best = max(range(len(takes)), key=lambda i: takes[i]["score"])
    complete = [i for i, t in enumerate(takes) if t["coverage"] >= COMPLETE]
    prefer_best = habits["take_switched_to_best"] >= 3 and habits["take_switched_to_best"] > habits["take_default_kept"]
    if prefer_best or not complete:
        pick = best
    else:
        pick = complete[-1]
    sure = bool(complete) and takes[best]["score"] - takes[pick]["score"] < CLOSE_SCORE
    return pick, sure


def plan(sheet: ScriptSheet, data: dict, words: dict[str, list[transcribe.Word]], dbs: dict[str, np.ndarray],
         choices: dict, habits: dict, pacing: Pacing = DEFAULT_PACING, first_row: int | None = None) -> Plan:
    """first_row：把這一列搬到最前面當開場（LK-06），其他照腳本表順序。"""
    pieces: list[Piece] = []
    reviews: list[Review] = []
    skipped: list[dict] = []
    pstats = {"total": 0, "cut_sure": 0, "cut_unsure": 0, "kept": 0, "has_sound": 0, "saved": 0.0}
    tstats = {"rows_with_retakes": 0, "sure": 0, "unsure": 0}
    names = {it["id"]: it["name"] for it in data.get("items", [])}
    kept_gaps = habits.get("kept_pause_gaps") or []
    habit_keep_below = statistics.median(kept_gaps) if len(kept_gaps) >= 3 and pacing.use_habits else 0.0
    rows = sorted(sheet.rows, key=lambda r: r.row != first_row) if first_row is not None else sheet.rows
    for r in rows:
        if not r.line.strip():
            continue
        key = str(r.row)
        takes = data["matches"].get(key, [])
        if r.row in choices["skip_rows"]:
            skipped.append({"row": r.row, "reason": "你標了不要這一列"})
            continue
        if not takes:
            skipped.append({"row": r.row, "reason": "沒拍到"})
            continue
        pick, sure = choose_take(takes, habits)
        if key in choices["takes"] and 0 <= choices["takes"][key] < len(takes):
            pick, sure = choices["takes"][key], True
        if len(takes) > 1:
            tstats["rows_with_retakes"] += 1
            tstats["sure" if sure else "unsure"] += 1
        tk = takes[pick]
        src = tk["source"]
        ws = words.get(src)
        db = dbs.get(src)
        if ws is None or db is None:
            skipped.append({"row": r.row, "reason": "找不到這一列的逐字稿，請重新匯入口播"})
            continue
        voice = transcribe.solid_voice(db)
        if len(takes) > 1:
            opts = [{"value": str(i), "text": t["spoken"],
                     "label": f"第 {i + 1} 次（{names.get(t['source'], '原片')} {_mmss(t['start'], tenths=True)}）"
                              f"「{_short(t['spoken'])}」",
                     "span": [round(max(0.0, t["start"] - 0.5), 2), round(t["end"] + 0.5, 2)], "source": t["source"]}
                    for i, t in enumerate(takes)]
            reviews.append(Review(
                id=f"take:{r.row}", kind="take" if not sure else "take-sure", row=r.row, source=src, at=tk["start"],
                span=(max(0.0, tk["start"] - 0.5), tk["end"] + 0.5),
                text=f"第 {r.row} 列講了 {len(takes)} 次，用的是第 {pick + 1} 次", options=opts, choice=str(pick),
            ))
        first, last = tk["first"], tk["last"]
        # 這一次的頭尾：不碰到前後不屬於這次的字
        before = ws[first - 1].end if first > 0 else 0.0
        after = ws[last + 1].start if last + 1 < len(ws) else len(db) * transcribe.HOP
        cur = Piece(src, r.row, max(before, ws[first].start - PRE_PAD), 0.0, [first])
        for i in range(first, last):
            gap = ws[i + 1].start - ws[i].end
            if gap <= pacing.max_pause:
                cur.words.append(i + 1)
                continue
            pstats["total"] += 1
            pid = f"{src}:{i}"
            if _voiced(voice, ws[i].end, ws[i + 1].start) > VOICED_LIMIT:
                pstats["has_sound"] += 1
                cur.words.append(i + 1)
                continue
            sure_pause = gap >= pacing.sure_pause
            keep = pid in choices["keep_pauses"] or (
                pid not in choices["cut_pauses"] and gap < habit_keep_below)
            if not sure_pause:
                reviews.append(Review(
                    id=f"pause:{pid}", row=r.row, source=src, at=ws[i].end,
                    kind="pause-done" if pid in choices["keep_pauses"] or pid in choices["cut_pauses"] else "pause",
                    span=(max(0.0, ws[i].end - REVIEW_SPAN), ws[i + 1].start + REVIEW_SPAN),
                    text=f"第 {r.row} 列「{ws[i].text.rstrip('，。,.!?！？')}」後面停了 {gap:.1f} 秒",
                    options=[{"value": "cut", "label": "剪掉停頓"}, {"value": "keep", "label": "留著"}],
                    choice="keep" if keep else "cut",
                ))
            if keep:
                pstats["kept"] += 1
                cur.words.append(i + 1)
                continue
            pstats["cut_sure" if sure_pause else "cut_unsure"] += 1
            end = min(_tail(voice, ws[i].end, ws[i].end + TAIL_EXTEND), ws[i + 1].start) + POST_PAD
            nxt = ws[i + 1].start - PRE_PAD
            if nxt <= end:  # 留下來的空間已經比停頓長：不剪
                cur.words.append(i + 1)
                continue
            pstats["saved"] += nxt - end
            cur.end = end
            pieces.append(cur)
            cur = Piece(src, r.row, nxt, 0.0, [i + 1])
        cur.end = min(_tail(voice, ws[last].end, min(after, ws[last].end + TAIL_EXTEND)) + POST_PAD + pacing.row_tail,
                      after)
        cur.end = max(cur.end, ws[last].end)
        pieces.append(cur)
    pstats["saved"] = round(pstats["saved"], 1)
    return Plan(pieces, reviews, skipped, pstats, tstats)


def _mmss(t: float, tenths: bool = False) -> str:
    if tenths:
        return f"{int(t // 60)}:{t % 60:04.1f}"
    return f"{int(t // 60)}:{int(t % 60):02d}"


def _short(text: str, n: int = 12) -> str:
    text = text.translate(str.maketrans({",": "，", "?": "？", "!": "！"})).rstrip("，。")
    return text if len(text) <= n else text[:n] + "…"


def _frames(t: float) -> int:
    return t * FPS_NUM / FPS_DEN


def to_clips(pl: Plan, source_paths: dict[str, str], source_frames: dict[str, int]) -> list[dict]:
    """把每一段對齊到格，接起來排上時間軸。同一支素材緊接著的兩段重疊時切在中間。"""
    out: list[dict] = []
    for p in pl.pieces:
        a = math.floor(_frames(p.start))
        b = min(math.ceil(_frames(p.end)), source_frames[p.source])
        if out and out[-1]["source_id"] == p.source and a < out[-1]["source_out"] and a >= out[-1]["source_in"]:
            mid = (a + out[-1]["source_out"]) // 2
            out[-1]["source_out"] = mid
            a = mid
        if b <= a:
            continue
        out.append({"source_id": p.source, "source": source_paths[p.source], "source_in": a, "source_out": b,
                    "row": p.row, "piece": p})
    t = 0
    for c in out:
        c["timeline_in"] = t
        t += c["source_out"] - c["source_in"]
    return out


def make_subtitles(clips: list[dict], words: dict[str, list[transcribe.Word]], sheet: ScriptSheet,
                   word_map: dict[str, str], overrides: dict) -> dict[int, list[dict]]:
    """每一段的字幕。回傳 {段的索引: [{"text","start","end","key","row"}]}（時間軸格數）。

    一句字幕只會落在一段裡（剪輯清單規定字幕要在那一段的範圍內）；在一段裡遇到 0.3 秒以上的停頓也換句。
    """
    lines = {r.row: r.line for r in sheet.rows}
    out: dict[int, list[dict]] = {}
    row_words: dict[int, list[tuple[int, int]]] = {}  # 這一列每個字 → (段索引, 字索引)
    for ci, c in enumerate(clips):
        for wi in c["piece"].words:
            row_words.setdefault(c["row"], []).append((ci, wi))
    for row, items in row_words.items():
        ws = words[clips[items[0][0]]["source_id"]]
        keep = subtitles.drop_fillers([ws[wi].text for _, wi in items])
        kept = [(ci, wi) for (ci, wi), k in zip(items, keep, strict=True) if k]
        # 整句照腳本表校正，再照字數分回每個字（校正只換同字數的詞，所以一一對應）
        spoken = "".join(subtitles.bare(ws[wi].text) for _, wi in kept)
        fixed = subtitles.correct_with_script(spoken, lines.get(row, ""))
        if len(fixed) != len(spoken):
            fixed = spoken
        # 分組：同一段、中間沒有長停頓的字放一組；每組再切成一句句字幕
        groups: list[list[tuple[int, int, str]]] = []
        pos = 0
        for ci, wi in kept:
            n = len(subtitles.bare(ws[wi].text))
            piece = fixed[pos:pos + n]
            pos += n
            if not piece:
                continue
            if groups and groups[-1][-1][0] == ci and ws[wi].start - ws[groups[-1][-1][1]].end < SUB_GAP:
                groups[-1].append((ci, wi, piece))
            else:
                groups.append([(ci, wi, piece)])
        row_over = overrides.get(str(row), {})
        for g in groups:
            ci = g[0][0]
            c = clips[ci]
            clip_end = c["timeline_in"] + c["source_out"] - c["source_in"]
            text = "".join(p for _, _, p in g)
            owner: list[int] = []  # 每個字屬於哪個詞
            strong: set[int] = set()
            for k, (_, wi, p) in enumerate(g):
                owner += [k] * len(p)
                if subtitles.ends_sentence(ws[wi].text):
                    strong.add(len(owner))
            cues = []
            for a, b in subtitles.split_balanced(text, strong):
                w0, w1 = ws[g[owner[a]][1]], ws[g[owner[b - 1]][1]]
                start = c["timeline_in"] + max(0, math.floor(_frames(w0.start)) - c["source_in"])
                end = c["timeline_in"] + max(1, math.ceil(_frames(w1.end + SUB_TAIL)) - c["source_in"])
                cue_text = text[a:b]
                inner = [len(owner)] and sorted(s - a for s in strong if a < s < b)
                for s in reversed(inner):  # 句中標點換全形空白
                    cue_text = cue_text[:s] + "　" + cue_text[s:]
                cues.append([min(start, clip_end - 1), min(end, clip_end), cue_text])
            for k in range(len(cues) - 1):  # 不跟下一句重疊
                cues[k][1] = max(cues[k][0] + 1, min(cues[k][1], cues[k + 1][0]))
            for start, end, cue_text in cues:
                key = subtitles.tidy(subtitles.apply_word_map(cue_text, word_map))
                out.setdefault(ci, []).append({"text": row_over.get(key, key), "start": start, "end": end,
                                               "key": key, "row": row})
    for ci in out:  # 同一段裡不同列的字幕也不能重疊
        cues = sorted(out[ci], key=lambda s: s["start"])
        for k in range(len(cues) - 1):
            cues[k]["end"] = max(cues[k]["start"] + 1, min(cues[k]["end"], cues[k + 1]["start"]))
        out[ci] = cues
    return out


def broll_clips(sheet: ScriptSheet, items: list[dict], narr: list[dict], folder: Path) -> list[dict]:
    """B-roll 與照片放到對應句子底下，時間跟著那一句；同一句有好幾個就平分。素材不夠長就不硬撐（不停格）。"""
    out: list[dict] = []
    by_row: dict[int, list[dict]] = {}
    for it in items:
        if it["kind"] in ("broll", "photo") and it.get("row"):
            by_row.setdefault(it["row"], []).append(it)
    for row, its in by_row.items():
        spans = [c for c in narr if c["row"] == row]
        if not spans:
            continue
        start = spans[0]["timeline_in"]
        end = spans[-1]["timeline_in"] + spans[-1]["source_out"] - spans[-1]["source_in"]
        share = (end - start) // len(its)
        for k, it in enumerate(its):
            t0 = start + k * share
            need = share if k < len(its) - 1 else end - t0
            if need <= 0:
                continue
            if it["kind"] == "photo":
                src_in, src_out = 0, need
            else:
                total = int(it["probe"]["duration"] * FPS_NUM / FPS_DEN)
                skip = 15 if total >= need + 30 else 0  # 夠長就跳過開頭半秒（手持晃動）
                src_in = skip
                src_out = min(total, skip + need)
                if src_out <= src_in:
                    continue
            out.append({"track": it["kind"], "source": it["working"], "source_in": src_in, "source_out": src_out,
                        "timeline_in": t0, "row": row, "item": it["id"]})
    return out


# ── 整個流程 ──


def build(folder: Path, progress=None, home: Path | None = None, render_preview: bool = True,
          card_asker=None) -> dict:
    """產生剪輯清單（edit_list.json）、動畫圖卡（cards.json）、預覽影片、拿不準的清單。回傳摘要。"""
    from kuencut import cards, render

    folder = Path(folder)
    progress = progress or (lambda msg, frac: None)
    progress("讀逐字稿與聲音", 0.02)
    inp = load_inputs(folder, home)
    sheet = inp.sheet
    progress("決定剪點", 0.1)
    el, pl, clips, subs = assemble(inp)
    paths = inp.paths
    edit_list.save(el, folder / edit_list.FILENAME)
    # LK-10：照呈現建議排圖卡。已經排過、那幾列也沒改，就保留使用者改過的
    if any(cards.wants_card(r.presentation) for r in sheet.rows):
        progress("排動畫圖卡", 0.15)
    cards.ensure(folder, sheet, card_asker)
    total = clips[-1]["timeline_in"] + clips[-1]["source_out"] - clips[-1]["source_in"]
    cue_list = [{"clip": i, **s} for i, ss in subs.items() for s in ss]
    result = {
        "duration": round(total * FPS_DEN / FPS_NUM, 1), "clips": len(clips), "subtitles": len(cue_list),
        "skipped_rows": pl.skipped_rows,
        "pauses": pl.pause_stats, "takes": pl.take_stats,
        "reviews": [r.to_json() for r in pl.reviews],
        "rows": _row_summary(sheet, clips, subs),
        "preview": None,
    }
    if render_preview:
        progress("產生預覽影片", 0.2)
        render.preview(folder, el, lambda f: progress("產生預覽影片", 0.2 + 0.65 * f))
        result["preview"] = render.PREVIEW
        progress("剪出要你聽的片段", 0.88)
        render.review_clips(folder, paths, [r for r in pl.reviews if r.kind in ("take", "pause", "pause-done")])
    cut = load_cut(folder)
    cut["result"] = result
    save_cut(folder, cut)
    _advance_stage(folder)
    progress("完成", 1.0)
    return result


@dataclass
class Inputs:
    """剪輯要用的材料：腳本表、素材清單、逐字稿、聲音大小、這支片的選擇、個人習慣。"""

    folder: Path
    sheet: ScriptSheet
    data: dict
    words: dict[str, list[transcribe.Word]]
    dbs: dict[str, np.ndarray]
    cut: dict
    habits: dict
    paths: dict[str, str]  # 口播素材代號 → 工作檔
    frames: dict[str, int]


def load_inputs(folder: Path, home: Path | None = None) -> Inputs:
    folder = Path(folder)
    sheet = footage.read_sheet(folder)
    if sheet is None:
        raise CutError("還沒有腳本表，先完成腳本再剪")
    data = footage.load(folder)
    narr_items = {it["id"]: it for it in data["items"] if it.get("kind") == "narration" and it.get("transcript")}
    if not narr_items:
        raise CutError("還沒有口播素材，先到「素材」匯入")
    words = footage.narration_words(folder, data)
    dbs = {sid: media.energy_db(media.read_audio(folder / narr_items[sid]["working"])) for sid in words}
    return Inputs(
        folder=folder, sheet=sheet, data=data, words=words, dbs=dbs, cut=load_cut(folder), habits=load_habits(home),
        paths={sid: it["working"] for sid, it in narr_items.items()},
        frames={sid: int(it["probe"]["duration"] * FPS_NUM / FPS_DEN) for sid, it in narr_items.items()},
    )


def assemble(inp: Inputs, pacing: Pacing = DEFAULT_PACING, first_row: int | None = None):
    """照節奏與開場排出一份剪輯清單（還沒存檔）。回傳 (剪輯清單, 規劃, 口播段, 字幕)。"""
    pl = plan(inp.sheet, inp.data, inp.words, inp.dbs, inp.cut["choices"], inp.habits, pacing, first_row)
    if not pl.pieces:
        raise CutError("腳本表的句子一句都沒對到口播，沒辦法剪。先到「素材」看齊全檢查")
    clips = to_clips(pl, inp.paths, inp.frames)
    subs = make_subtitles(clips, inp.words, inp.sheet, inp.habits["word_map"], inp.cut["choices"]["subs"])
    extra = broll_clips(inp.sheet, inp.data["items"], clips, inp.folder)
    el = edit_list.EditList(fps_num=FPS_NUM, fps_den=FPS_DEN, width=WIDTH, height=HEIGHT)
    for i, c in enumerate(clips):
        el.clips.append(edit_list.Clip(
            id=f"n{i + 1:03d}", track="narration", source=c["source"], source_in=c["source_in"],
            source_out=c["source_out"], timeline_in=c["timeline_in"], script_row=c["row"],
            subtitles=[edit_list.Subtitle(s["text"], s["start"], s["end"]) for s in subs.get(i, [])],
        ))
    for i, b in enumerate(extra):
        el.clips.append(edit_list.Clip(
            id=f"{'b' if b['track'] == 'broll' else 'p'}{i + 1:03d}", track=b["track"], source=b["source"],
            source_in=b["source_in"], source_out=b["source_out"], timeline_in=b["timeline_in"], script_row=b["row"],
        ))
    return el, pl, clips, subs


def _row_summary(sheet: ScriptSheet, clips: list[dict], subs: dict[int, list[dict]]) -> list[dict]:
    out = []
    for r in sheet.rows:
        idx = [i for i, c in enumerate(clips) if c["row"] == r.row]
        if not idx:
            continue
        first = clips[idx[0]]
        cues = [s for i in idx for s in subs.get(i, [])]
        out.append({"row": r.row, "line": r.line, "source": first["source_id"],
                    "start": round(first["timeline_in"] * FPS_DEN / FPS_NUM, 2),
                    "subtitles": [{"key": s["key"], "text": s["text"]} for s in cues]})
    return out


def _advance_stage(folder: Path) -> None:
    try:
        p = projects.read_project(folder)
    except FormatError:
        return
    if projects.STAGES.index(p.stage) < projects.STAGES.index("verify"):
        p.stage = "verify"
        projects.write_project(p)


# ── 使用者的修改 ──


def update_choices(folder: Path, changes: dict, home: Path | None = None) -> dict:
    """存使用者在預覽裡的修改：換重錄、不要某句、停頓留不留、改字幕。順便記成個人習慣。"""
    cut = load_cut(folder)
    ch = cut["choices"]
    habits = load_habits(home)
    result = cut.get("result") or {}
    reviews = {r["id"]: r for r in result.get("reviews", [])}
    for row, idx in (changes.get("takes") or {}).items():
        row = str(int(row))
        idx = int(idx)
        rv = reviews.get(f"take:{row}")
        if rv is not None and str(idx) != rv["choice"]:
            habits["take_switched_to_best"] += 1
        elif rv is not None:
            habits["take_default_kept"] += 1
        ch["takes"][row] = idx
    for row in changes.get("skip_rows", []) or []:
        if int(row) not in ch["skip_rows"]:
            ch["skip_rows"].append(int(row))
    for row in changes.get("unskip_rows", []) or []:
        ch["skip_rows"] = [r for r in ch["skip_rows"] if r != int(row)]
    for pid, choice in (changes.get("pauses") or {}).items():
        ch["keep_pauses"] = [p for p in ch["keep_pauses"] if p != pid]
        ch["cut_pauses"] = [p for p in ch["cut_pauses"] if p != pid]
        (ch["keep_pauses"] if choice == "keep" else ch["cut_pauses"]).append(pid)
        if choice == "keep":
            rv = reviews.get(f"pause:{pid}")
            if rv:
                gap = rv["span"][1] - rv["span"][0] - 2 * REVIEW_SPAN
                habits["kept_pause_gaps"] = (habits["kept_pause_gaps"] + [round(gap, 2)])[-50:]
    for row, mapping in (changes.get("subs") or {}).items():
        row_over = ch["subs"].setdefault(str(int(row)), {})
        for key, text in mapping.items():
            text = subtitles.tidy(str(text))
            if not text or text == key:
                row_over.pop(key, None)
                continue
            row_over[key] = text
            habits["word_map"].update(subtitles.learn(key, text))
    save_cut(folder, cut)
    save_habits(habits, home)
    return ch
