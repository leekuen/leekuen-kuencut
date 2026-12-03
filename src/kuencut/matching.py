"""把逐字稿對到腳本表的句子：每一句找出它在口播裡講了幾次（每一次＝一個 take）。

做法：每一句台詞在整份逐字稿裡做「整句對齊」（台詞要整句對上，逐字稿前後可以有別的話），
分數高的位置就是講這句的地方；同一句講了好幾次會有好幾個高分位置。
不同句子搶同一段話時，分數高的那句拿走。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from kuencut.transcribe import Word

MATCH, MISMATCH, GAP = 2, -1, -1
CANDIDATE_MIN = 0.45  # 分數（0～1）至少這麼高才算「可能在講這句」
SHOT = 0.7  # 最好的一次 ≥ 這個分數 → 已拍到；介於 CANDIDATE_MIN 和這個之間 → 不確定
SHOT_COVERAGE = 0.8  # 或是台詞的字講到八成以上（多講了口頭禪會拉低分數，但台詞都有講到）

_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)

try:  # 腳本可能是簡體或混用，統一轉繁體再比
    import opencc

    _conv = opencc.OpenCC("s2twp").convert
except Exception:  # noqa: BLE001
    def _conv(s: str) -> str:
        return s


# 轉繁體後常見的異體字（例：分鍾→分鐘），比對前先統一
_VARIANTS = str.maketrans({"鍾": "鐘", "着": "著", "裏": "裡", "綫": "線", "麽": "麼", "台": "臺"})


def normalize(text: str) -> str:
    return _PUNCT.sub("", _conv(text)).lower().translate(_VARIANTS)


@dataclass
class Take:
    source: str  # 哪一支口播（素材代號）
    row: int
    first: int  # 第一個字在逐字稿的索引（含）
    last: int  # 最後一個字（含）
    start: float  # 秒
    end: float
    score: float  # 0～1：整句對得多好
    coverage: float  # 0～1：台詞的字有幾成講到了
    spoken: str  # 實際講的字

    def to_json(self) -> dict:
        return {"source": self.source, "first": self.first, "last": self.last,
                "start": round(self.start, 3), "end": round(self.end, 3),
                "score": round(self.score, 3), "coverage": round(self.coverage, 3), "spoken": self.spoken}


def _char_index(words: list[Word]) -> tuple[str, list[int]]:
    chars: list[str] = []
    owner: list[int] = []
    for i, w in enumerate(words):
        for ch in normalize(w.text):
            chars.append(ch)
            owner.append(i)
    return "".join(chars), owner


def _fit(line: str, text: str) -> tuple[list[int], list[list[int]]]:
    """整句對齊：line 要整句用完、text 前後可以跳過。回傳每個結尾位置的分數與起點表。"""
    m, n = len(line), len(text)
    prev = [0] * (n + 1)  # D[0][j] = 0：text 任何地方都能開始
    prev_start = list(range(n + 1))  # 這條對齊從 text 的哪裡開始
    matched_prev = [0] * (n + 1)
    for i in range(1, m + 1):
        cur = [0] * (n + 1)
        cur_start = [0] * (n + 1)
        matched = [0] * (n + 1)
        cur[0] = prev[0] + GAP
        cur_start[0] = 0
        ch = line[i - 1]
        for j in range(1, n + 1):
            same = text[j - 1] == ch
            diag = prev[j - 1] + (MATCH if same else MISMATCH)
            up = prev[j] + GAP  # 台詞這個字沒講
            left = cur[j - 1] + GAP  # 多講了一個字
            if diag >= up and diag >= left:
                cur[j], cur_start[j], matched[j] = diag, prev_start[j - 1], matched_prev[j - 1] + (1 if same else 0)
            elif up >= left:
                cur[j], cur_start[j], matched[j] = up, prev_start[j], matched_prev[j]
            else:
                cur[j], cur_start[j], matched[j] = left, cur_start[j - 1], matched[j - 1]
        prev, prev_start, matched_prev = cur, cur_start, matched
    return prev, [prev_start, matched_prev]


def candidates(row: int, line: str, words: list[Word], text: str | None = None, owner: list[int] | None = None,
               source: str = "") -> list[Take]:
    """這一句台詞在逐字稿裡可能出現的每一個位置（分數由高到低，彼此不重疊）。"""
    target = normalize(line)
    if not target or not words:
        return []
    if text is None or owner is None:
        text, owner = _char_index(words)
    if not text:
        return []
    scores, (starts, matched) = _fit(target, text)
    best = MATCH * len(target)
    picks: list[Take] = []
    used: list[tuple[int, int]] = []
    # 同分時取比較短的那個：句尾多一個對不上的字，常常是下一次重講的開頭（20 美…20 美金一張）
    order = sorted(range(1, len(text) + 1), key=lambda j: (-scores[j], j))
    for j in order:
        sc = scores[j] / best
        if sc < CANDIDATE_MIN:
            break
        a, b = starts[j], j  # text[a:b]
        if b <= a or any(a < ub and ua < b for ua, ub in used):
            continue
        used.append((a, b))
        first, last = owner[a], owner[b - 1]
        picks.append(Take(
            source=source, row=row, first=first, last=last, start=words[first].start, end=words[last].end, score=sc,
            coverage=matched[j] / len(target), spoken="".join(w.text for w in words[first:last + 1]),
        ))
    return picks


def match_rows(lines: dict[int, str], sources: dict[str, list[Word]]) -> dict[int, list[Take]]:
    """每一列台詞 → 它的每一次 take（照素材、時間排）。不同列搶同一段話時，分數高的拿走。

    sources：素材代號 → 那支口播的逐字稿。
    """
    pool: list[Take] = []
    for src, words in sources.items():
        text, owner = _char_index(words)
        for row, line in lines.items():
            pool.extend(candidates(row, line, words, text, owner, source=src))
    pool.sort(key=lambda t: -t.score)
    taken: list[Take] = []
    for t in pool:
        clash = False
        for o in taken:
            if o.source != t.source:
                continue
            overlap = min(t.last, o.last) - max(t.first, o.first) + 1
            if overlap > 0 and overlap / (min(t.last - t.first, o.last - o.first) + 1) > 0.3:
                clash = True
                break
        if not clash:
            taken.append(t)
    out: dict[int, list[Take]] = {row: [] for row in lines}
    order = {src: i for i, src in enumerate(sources)}
    for t in taken:
        out[t.row].append(t)
    for takes in out.values():
        takes.sort(key=lambda t: (order[t.source], t.start))
    return out


def row_status(takes: list[Take]) -> str:
    """shot（已拍到）｜unsure（不確定）｜missing（沒拍到）"""
    if not takes:
        return "missing"
    best = max(takes, key=lambda t: t.score)
    return "shot" if best.score >= SHOT or best.coverage >= SHOT_COVERAGE else "unsure"


def diff(line: str, spoken: str) -> list[dict]:
    """台詞和實際講的差在哪：same（一樣）／said（多講或改講的字）／script（台詞有、沒講的字）。

    標點、空白、大小寫、異體字（鍾／鐘）不算差別：台詞的標點照原樣留著、算「一樣」。
    """
    a_keys = [(ch, normalize(ch)) for ch in line]
    b_chars = [ch for ch in spoken if normalize(ch)]
    a_idx = [i for i, (_, k) in enumerate(a_keys) if k]
    seq_a = [a_keys[i][1] for i in a_idx]
    seq_b = [normalize(ch) for ch in b_chars]
    out: list[dict] = []

    def add(kind: str, text: str) -> None:
        if not text:
            return
        if out and out[-1]["kind"] == kind:
            out[-1]["text"] += text
        else:
            out.append({"kind": kind, "text": text})

    pos = 0  # 台詞已經輸出到哪個字（不含）

    def script_span(i1: int, i2: int, kind: str) -> None:
        nonlocal pos
        for k in range(i1, i2):
            i = a_idx[k]
            add("same", line[pos:i])  # 前面的標點／空白
            add(kind, line[i])
            pos = i + 1

    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, seq_a, seq_b, autojunk=False).get_opcodes():
        if op == "equal":
            script_span(i1, i2, "same")
            continue
        script_span(i1, i2, "script")
        add("said", "".join(b_chars[j1:j2]))
    add("same", line[pos:])
    return [d if d["kind"] != "same" else {"kind": "same", "text": re.sub(r"\s+", " ", d["text"])} for d in out]
