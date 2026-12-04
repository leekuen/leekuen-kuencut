"""字幕對齊：把重轉的逐字稿逐句對上字幕，找出時間差超過門檻或字不一樣的句子。

做法：
1. 字幕與逐字稿都正規化成「只留字」（去標點、空白，繁簡統一），整片一次對齊（不會被重複的句子搞混）。
2. 每句字幕取對上的第一個字，在逐字稿裡的開口時間。
3. 那個字前面若有安靜的空檔，用聲音大小再校準開口那一刻（逐字稿的時間常差個零點幾秒）。
4. 字幕開始 − 開口時間 超過門檻 → 列出，附「修正」（把這一句的開始移到開口那一刻，其他句不動）。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from kuencut.formats.edit_list import EditList
from kuencut.verify.report import Issue
from kuencut.verify.transcribe import Word

SYNC = "subtitle_sync"
TEXT = "subtitle_text"
UNHEARD = "subtitle_unheard"

DEFAULT_THRESHOLD = 0.1  # 秒；使用者定的門檻
TEXT_MIN_RATIO = 0.6  # 對得上的字少於六成 → 算「字不一樣」
HOP = 0.01  # 音量包絡每格秒數（media.energy_envelope 的 hop）
ONSET_NEAR = 0.8  # 字幕開始處的開口，離逐字稿標的字這麼近以內，算同一個開口


def _t2s():
    try:
        import opencc

        return opencc.OpenCC("t2s").convert
    except ImportError:
        return lambda s: s


_convert = None


def normalize(text: str) -> str:
    """只留字與數字，繁簡統一、全形轉半形、英文小寫。"""
    global _convert
    if _convert is None:
        _convert = _t2s()
    text = unicodedata.normalize("NFKC", _convert(text)).lower()
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in ("L", "N"))


@dataclass
class SubRef:
    clip: str
    index: int  # 這一段的第幾句（0 起）
    text: str
    start: int  # 時間軸格
    end: int


def subtitle_refs(el: EditList) -> list[SubRef]:
    refs = [SubRef(c.id, i, s.text, s.start, s.end) for c in el.clips for i, s in enumerate(c.subtitles)]
    return sorted(refs, key=lambda r: (r.start, r.end))


@dataclass
class HeardChar:
    ch: str
    start: float  # 這個字估計的開始（詞的時間平均分給每個字）
    word_start: float  # 所屬的詞的時間範圍；逐字稿常把詞前面的停頓也算進這個詞
    word_end: float
    first_in_word: bool


def _char_times(words: list[Word]) -> list[HeardChar]:
    """逐字稿攤成一個字一個字。"""
    out: list[HeardChar] = []
    for w in words:
        norm = normalize(w.text)
        if not norm:
            continue
        span = max(w.end - w.start, 0.0) / len(norm)
        for k, ch in enumerate(norm):
            out.append(HeardChar(ch, w.start + span * k, w.start, w.end, k == 0))
    return out


def _levels(envelope: list[float]) -> tuple[float, float]:
    """「出聲」與「安靜」的音量門檻：照這段聲音的背景噪音與最大聲自動調（氣音開頭的字，例如「試」，音量很小）。"""
    ordered = sorted(envelope)
    floor = ordered[len(ordered) // 10]
    peak = ordered[-1] or 1.0
    return floor + (peak - floor) * 0.06, floor + (peak - floor) * 0.03


def _transitions(envelope: list[float]) -> list[tuple[float, float]]:
    """所有「安靜至少 0.1 秒 → 出聲」的那一刻：(秒, 前面安靜了幾秒)。"""
    if not envelope:
        return []
    loud, quiet = _levels(envelope)
    out, run = [], 0
    for i, v in enumerate(envelope):
        if v >= loud:
            if run >= 10:
                out.append((i * HOP, run * HOP))
            run = 0
        elif v < quiet:
            run += 1
    return out


def first_sound(envelope: list[float]) -> float | None:
    """整支第一次出聲的秒數（沒有聲音回 None）。"""
    if not envelope or max(envelope) < 0.01:
        return None
    loud, _quiet = _levels(envelope)
    return next(i * HOP for i, v in enumerate(envelope) if v >= loud)


def refine_onset(envelope: list[float], t: float, *, lo: float | None = None, hi: float | None = None) -> float:
    """在 [lo, hi]（預設 t 前後 0.3 秒）裡找「安靜 → 出聲」的那一刻：前面安靜最久的那個（句與句之間的停頓
    比句子裡的小停頓長），一樣久取最靠近 t 的。連著講話（沒有安靜空檔）就照原本的 t。"""
    lo = t - 0.3 if lo is None else lo
    hi = t + 0.3 if hi is None else hi
    found = [(x, q) for x, q in _transitions(envelope) if lo <= x <= hi]
    if not found:
        return t
    return min(found, key=lambda f: (-round(f[1], 1), abs(f[0] - t)))[0]


NEIGHBOR_GAP = 0.05  # 秒；找開口的範圍至少離前一個字、後一個詞這麼遠


def _onset(c: HeardChar, envelope: list[float] | None, prev: HeardChar | None = None,
           next_word: float | None = None) -> float:
    """開口那一刻。找的範圍不能跨過前一個字（那是上一句還在講）、也不能跨過下一個詞的開頭——
    真人連著講話時，範圍一跨過去，「前面安靜最久」的那一刻常常是上一句或下一個詞的開口（真實片實測誤報 0.5～0.7 秒）。"""
    if not envelope:
        return c.start
    if c.first_in_word:
        # 詞的開頭：真正開口在這個詞的時間範圍內（前面可能吃掉了一段停頓）
        t, lo, hi = c.word_start, c.word_start - 0.35, max(c.word_end, c.word_start + 0.35)
    else:
        t, lo, hi = c.start, c.start - 0.15, c.start + 0.2
    if prev is not None:
        lo = max(lo, prev.start + NEIGHBOR_GAP)
    if next_word is not None:
        hi = min(hi, next_word - NEIGHBOR_GAP)
    if hi <= lo:
        return t
    return refine_onset(envelope, min(max(t, lo), hi), lo=lo, hi=hi)


@dataclass
class Match:
    ref: SubRef
    heard: str  # 這句字幕時間範圍內實際聽到的字
    ratio: float  # 字幕的字有幾成對得上
    onset: float | None  # 開口時間（秒）；完全對不上是 None


def align(el: EditList, words: list[Word], envelope: list[float] | None = None) -> list[Match]:
    refs = subtitle_refs(el)
    heard = _char_times(words)
    heard_text = "".join(c.ch for c in heard)
    owner: list[int] = []
    offset: list[int] = []  # 這個字是這句字幕的第幾個字
    for k, r in enumerate(refs):
        n = len(normalize(r.text))
        owner += [k] * n
        offset += list(range(n))
    subs_text = "".join(normalize(r.text) for r in refs)
    hits: dict[int, list[tuple[int, int]]] = {k: [] for k in range(len(refs))}  # 第 k 句 → [(句中第幾字, 逐字稿位置)]
    for a, b, size in SequenceMatcher(None, subs_text, heard_text, autojunk=False).get_matching_blocks():
        for d in range(size):
            hits[owner[a + d]].append((offset[a + d], b + d))
    out = []
    prev_last = -1
    for k, r in enumerate(refs):
        n = len(normalize(r.text))
        mine = hits[k]
        onset = None
        if mine:
            pos_in_sub, b = mine[0]
            # 句首幾個字沒對上（例：「試」聽成「是」）：往前推回句首那個字的位置
            first = max(b - pos_in_sub, prev_last + 1, 0)
            nxt = next((h.word_start for h in heard[first + 1:] if h.first_in_word), None)
            onset = _onset(heard[first], envelope, heard[first - 1] if first > 0 else None, nxt)
            prev_last = mine[-1][1]
        a_s, b_s = el.frames_to_seconds(r.start), el.frames_to_seconds(r.end)
        heard_here = "".join(c.ch for c in heard if a_s - 0.05 <= c.start < b_s)
        out.append(Match(ref=r, heard=heard_here, ratio=(len(mine) / n) if n else 1.0, onset=onset))
    return out


def _previous(el: EditList, ref: SubRef) -> tuple[str, int, int, int] | None:
    """時間軸上緊鄰在這句之前的那句字幕：(段代號, 第幾句, 開始, 結束)。"""
    before = [(s.end, s.start, c.id, i) for c in el.clips for i, s in enumerate(c.subtitles)
              if s.end <= ref.start and not (c.id == ref.clip and i == ref.index)]
    if not before:
        return None
    end, start, clip, index = max(before)
    return clip, index, start, end


def _fix(el: EditList, ref: SubRef, onset_frames: int) -> dict | None:
    """把這句的開始移到開口那一刻。移過去會蓋到前一句時（兩句原本貼著，或中間只隔一小段），
    前一句只縮短結尾，文字與開始不變——否則兩句會疊在一起。其他句子一律不動。"""
    clip = next(c for c in el.clips if c.id == ref.clip)
    prev = _previous(el, ref)
    lo = clip.timeline_in
    if prev is not None:
        # 前一句至少留 1 格；開口落在前一句的時間裡（不管兩句原本是貼著還是隔一小段），前一句的結尾就縮到開口那一刻
        lo = max(lo, prev[2] + 1)
    new_start = min(max(onset_frames, lo), ref.end - 1)
    if new_start == ref.start:
        return None
    fix: dict = {"clip": ref.clip, "subtitle": ref.index, "start": new_start, "end": ref.end}
    if prev is not None and new_start < prev[3]:
        fix["previous"] = {"clip": prev[0], "subtitle": prev[1], "end": new_start}
    return fix


def check(el: EditList, words: list[Word], envelope: list[float] | None = None,
          threshold: float = DEFAULT_THRESHOLD) -> list[Issue]:
    issues: list[Issue] = []
    onsets = [x for x, _q in _transitions(envelope)] if envelope else []
    for m in align(el, words, envelope):
        r = m.ref
        at = el.frames_to_seconds(r.start)
        label = f"「{r.text}」"
        if m.onset is None or m.ratio == 0:
            issues.append(Issue(
                id=f"sub-unheard:{r.clip}:{r.index}", kind=UNHEARD, seconds=round(at, 2),
                problem=f"字幕{label}在聲音裡找不到對應的話",
                suggestion="聽一下這裡，確認這句有沒有講到；沒講到就刪掉或改字幕",
            ))
            continue
        if m.ratio < TEXT_MIN_RATIO:
            heard = m.heard or "（聽不清楚）"
            issues.append(Issue(
                id=f"sub-text:{r.clip}:{r.index}", kind=TEXT, seconds=round(at, 2),
                problem=f"字幕和聽到的不一樣：字幕寫{label}，聽起來是「{heard}」",
                suggestion="確認哪一個對，改成正確的字幕文字",
            ))
            continue
        onset_frames = el.seconds_to_frames(m.onset)  # 對齊到格：講出來的秒數＝修正實際移動的量
        drift = el.frames_to_seconds(r.start - onset_frames)
        if abs(drift) <= threshold + 1e-9:
            continue
        # 字幕開始那一刻剛好有真的「安靜 → 出聲」，而且離聽到的那個字不遠：是這句的開口，
        # 只是逐字稿把字的時間標偏了（LK-06 用真實口播實測，這種誤報佔了一大半）
        if any(abs(x - at) <= threshold and abs(x - m.onset) <= ONSET_NEAR for x in onsets):
            continue
        later = drift > 0
        fix = _fix(el, r, onset_frames)
        moved = abs(el.frames_to_seconds(r.start - fix["start"])) if fix else 0.0
        reach = ("對上開口的那一刻" if fix and fix["start"] == onset_frames
                 else "能移的最多就這樣（前一句至少要留一格），剩下的要手動調")
        issues.append(Issue(
            id=f"sub-sync:{r.clip}:{r.index}", kind=SYNC, seconds=round(at, 2),
            problem=f"字幕比聲音{'晚' if later else '早'} {abs(drift):.2f} 秒出現：{label}",
            suggestion=(f"把這句字幕{'提早' if later else '延後'} {moved:.2f} 秒，{reach}"
                        + ("（前一句字幕的結尾跟著提早，不然兩句會疊在一起）" if fix and "previous" in fix else "")
                        if fix else "這句已經貼著前一句的開頭，沒辦法自動對齊，要手動調整"),
            fix=fix,
        ))
    return issues
