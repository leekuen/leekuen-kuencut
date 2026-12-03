"""字幕文字：照實際講的話，去掉贅字與口吃，人名與專有名詞照腳本表寫法（captions skill 的規則）。

- 贅字（嗯、呃…）與緊接著重複的詞（就是就是）不上字幕，聲音不動。
- 跟腳本表比對：前後都對得上、中間字數一樣的地方（黑角→黑膠、記錄→紀錄）照台詞寫；
  數字照台詞寫法（三分鐘↔3 分鐘）。真的換了講法的地方照實際講的。
- 一行一句、每句最多 14 個字，句中逗號換全形空白、句尾不放標點（kuen-video-editing）。
"""

from __future__ import annotations

import difflib
import re

FILLERS = {"嗯", "呃", "欸", "誒", "唉", "啊", "嗯嗯", "呃呃", "啊啊", "蛤", "喔", "哦"}
MAX_CHARS = 14
_PUNCT_END = "。！？!?.，,、；;：:"
_STRIP = re.compile(r"[\s。！？!?.，,、；;：:「」『』（）()\"']+")


def bare(text: str) -> str:
    return _STRIP.sub("", text)


def _is_number_swap(a: str, b: str) -> bool:
    """三↔3、二十↔20 這類只差在數字寫法的。"""
    num = set("0123456789零一二三四五六七八九十百千兩")
    return bool(a) and bool(b) and all(c in num for c in a) and all(c in num for c in b)


def correct_with_script(spoken: str, line: str) -> str:
    """照腳本表校正寫法。

    只換「前後的字都對得上、中間字數一樣」的地方（黑角唱片→黑膠唱片、客舉話→客製化）——
    這種多半是聽錯字；字數不一樣的是真的換了講法，照實際講的。數字寫法照台詞（三分鐘→3 分鐘）。
    """
    a = bare(spoken)
    b = bare(line)
    if not a or not b:
        return spoken
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    out: list[str] = []
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        said, script = a[i1:i2], b[j1:j2]
        if op == "replace":
            left = k == 0 or ops[k - 1][0] == "equal"
            right = k == len(ops) - 1 or ops[k + 1][0] == "equal"
            anchored = left and right and (k > 0 or k < len(ops) - 1)
            if (anchored and len(said) == len(script) <= 4) or _is_number_swap(said, script):
                out.append(script)
                continue
        out.append(said)  # insert（台詞有、沒講的字）時 said 是空的
    return "".join(out)


def apply_word_map(text: str, word_map: dict[str, str]) -> str:
    for wrong in sorted(word_map, key=len, reverse=True):
        text = text.replace(wrong, word_map[wrong])
    return text


def drop_fillers(tokens: list[str]) -> list[bool]:
    """每個字要不要上字幕（贅字、緊接著重複兩個字以上的詞不上：就是就是→就是）。

    一個字的重複不算口吃（拜拜、謝謝、看看）。"""
    keep = []
    prev = None
    for t in tokens:
        b = bare(t)
        ok = bool(b) and b not in FILLERS and not (b == prev and len(b) >= 2)
        keep.append(ok)
        if b:
            prev = b
    return keep


def _simplified(text: str) -> str:
    """jieba 的詞典是簡體，繁體要先轉簡體才切得準（一字對一字，位置不變）。"""
    try:
        import opencc

        out = opencc.OpenCC("t2s").convert(text)
        return out if len(out) == len(text) else text
    except Exception:  # noqa: BLE001
        return text


def split_balanced(text: str, strong: set[int], max_chars: int = MAX_CHARS) -> list[tuple[int, int]]:
    """把一段話切成每句最多 max_chars 字、長度差不多的幾句，只切在詞與詞之間（jieba），
    句號逗號的地方（strong）優先。回傳每句的 (起, 迄) 字位置。"""
    n = len(text)
    if n <= max_chars:
        return [(0, n)]
    try:
        import jieba

        jieba.setLogLevel(60)
        cuts, pos = set(), 0
        for tok in jieba.cut(_simplified(text), HMM=True):
            pos += len(tok)
            cuts.add(pos)
    except Exception:  # noqa: BLE001  沒有 jieba 就每個字都能切
        cuts = set(range(1, n))
    cuts.discard(n)
    cuts |= {s for s in strong if 0 < s < n}
    parts = -(-n // max_chars)
    out: list[tuple[int, int]] = []
    start = 0
    for k in range(1, parts):
        target = round(n * k / parts)
        options = [c for c in cuts if start < c < n and c - start <= max_chars and n - c <= max_chars * (parts - k)]
        if not options:
            options = [min(start + max_chars, n - 1)]
        best = min(options, key=lambda c: abs(c - target) - (2.5 if c in strong else 0))
        out.append((start, best))
        start = best
    out.append((start, n))
    return [p for p in out if p[1] > p[0]]


def tidy(text: str) -> str:
    """句中標點換全形空白、句尾不放標點、空白收斂。"""
    text = re.sub(r"[，,、；;：:。！？!?]+", "　", text.strip())
    text = re.sub(r"[\s　]+", lambda m: "　" if "　" in m.group(0) else " ", text)
    return text.strip(" 　")


def learn(old: str, new: str) -> dict[str, str]:
    """使用者把字幕 old 改成 new：找出被換掉的詞，存進個人詞庫（下一支片照著改）。

    只改一個字的，連同後面（或前面）一個沒改的字一起記，免得以後把所有同一個字都換掉。
    """
    found: dict[str, str] = {}
    a, b = bare(old), bare(new)
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "replace" or not (1 <= i2 - i1 <= 6 and 1 <= j2 - j1 <= 6):
            continue
        if i2 - i1 == 1:
            if i2 < len(a) and j2 < len(b) and a[i2] == b[j2]:
                i2, j2 = i2 + 1, j2 + 1
            elif i1 > 0 and j1 > 0 and a[i1 - 1] == b[j1 - 1]:
                i1, j1 = i1 - 1, j1 - 1
            else:
                continue
        found[a[i1:i2]] = b[j1:j2]
    return found


def ends_sentence(token: str) -> bool:
    return bool(token) and token[-1] in _PUNCT_END
