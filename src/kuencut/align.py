"""逐字對時：用第二個辨識模型（SenseVoice，本機 sherpa-onnx）標出每個字開口的時間，校正 faster-whisper 的字時間。

為什麼：faster-whisper 的字時間最多會偏 0.5～0.7 秒（實測：「拜拜」標早了 0.58 秒），
字幕和剪點都靠它，驗收要求字幕和聲音差 0.1 秒以內。SenseVoice 是逐格判斷的模型（每 60 毫秒一格），
每個字開口的時間準很多，但用字比較常錯——所以字用 faster-whisper 的，時間用 SenseVoice 的。

模型放在 kuencut 設定資料夾的 models\\sense-voice\\（model.int8.onnx、tokens.txt），
沒有模型或沒裝 sherpa-onnx 時，改用聲音音量對時（transcribe.refine_words，比較不準）。
"""

from __future__ import annotations

import difflib
import os
import threading
from pathlib import Path

import numpy as np

from kuencut import media, projects
from kuencut.transcribe import HOP, Word, solid_voice, voice_runs

MODEL_DIRNAME = "sense-voice"
CHUNK_MAX = 25.0  # 每次送進模型最長幾秒（在沒聲音的地方切）
MAX_SHIFT = 1.0  # 校正超過這麼多就不信（多半是對錯字）
SNAP = 0.12  # 開口時間附近這麼近有聲音起點，就貼到聲音起點

_rec = None
_rec_lock = threading.Lock()


def model_dir() -> Path | None:
    env = os.environ.get("KUENCUT_SENSEVOICE_DIR")
    d = Path(env) if env else projects.app_home() / "models" / MODEL_DIRNAME
    return d if (d / "model.int8.onnx").exists() and (d / "tokens.txt").exists() else None


def available() -> bool:
    if model_dir() is None:
        return False
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


def _recognizer():
    global _rec
    with _rec_lock:
        if _rec is None:
            import sherpa_onnx

            d = model_dir()
            _rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(d / "model.int8.onnx"), tokens=str(d / "tokens.txt"), num_threads=4, use_itn=False,
                language="zh",
            )
        return _rec


def _chunks(voice: np.ndarray, total: float) -> list[tuple[float, float]]:
    """在沒聲音的地方切成最長 25 秒的段落。"""
    runs = voice_runs(voice)
    out: list[tuple[float, float]] = []
    start = 0.0
    last_gap = None
    for k in range(len(runs) - 1):
        gap_mid = (runs[k][1] + runs[k + 1][0]) / 2 * HOP
        if gap_mid - start > CHUNK_MAX and last_gap is not None:
            out.append((start, last_gap))
            start = last_gap
        last_gap = gap_mid
    out.append((start, total))
    # 還是太長（一直講沒停）：硬切
    fixed: list[tuple[float, float]] = []
    for a, b in out:
        while b - a > CHUNK_MAX * 1.6:
            fixed.append((a, a + CHUNK_MAX))
            a += CHUNK_MAX
        fixed.append((a, b))
    return fixed


def char_times(samples: np.ndarray, voice: np.ndarray) -> list[tuple[str, float]]:
    """SenseVoice 認出的每個字與它開口的時間（秒）。"""
    try:
        import opencc

        conv = opencc.OpenCC("s2twp").convert
    except Exception:  # noqa: BLE001
        def conv(s: str) -> str:
            return s
    rec = _recognizer()
    total = len(samples) / media.SAMPLE_RATE
    out: list[tuple[str, float]] = []
    for a, b in _chunks(voice, total):
        seg = samples[int(a * media.SAMPLE_RATE):int(b * media.SAMPLE_RATE)]
        if len(seg) < media.SAMPLE_RATE // 10:
            continue
        s = rec.create_stream()
        s.accept_waveform(media.SAMPLE_RATE, seg)
        rec.decode_stream(s)
        for tok, t in zip(s.result.tokens, s.result.timestamps, strict=False):
            tok = tok.strip()
            if not tok or tok.startswith("<|"):
                continue
            for ch in conv(tok):
                out.append((ch.lower(), a + float(t)))
    return out


def align(words: list[Word], samples: np.ndarray, db: np.ndarray) -> list[Word]:
    """用 SenseVoice 的開口時間校正每個字的開始；結尾貼到那段聲音結束的地方（不越過下一個字）。"""
    from kuencut.matching import normalize

    voice = solid_voice(db)
    marks = char_times(samples, voice)
    if not words or not marks:
        return words
    w_chars: list[str] = []
    w_owner: list[int] = []
    for i, w in enumerate(words):
        for ch in normalize(w.text):
            w_chars.append(ch)
            w_owner.append(i)
    v_chars = [normalize(c) or c for c, _ in marks]
    starts: dict[int, float] = {}
    sm = difflib.SequenceMatcher(None, w_chars, v_chars, autojunk=False)
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            wi = w_owner[blk.a + k]
            if wi not in starts and (blk.a + k == 0 or w_owner[blk.a + k - 1] != wi):
                starts[wi] = marks[blk.b + k][1]
    runs = voice_runs(voice)
    run_starts = np.array([a for a, _ in runs]) * HOP if runs else np.array([])
    n = len(voice)
    out: list[Word] = []
    for i, w in enumerate(words):
        start = w.start
        t = starts.get(i)
        if t is not None and abs(t - w.start) <= MAX_SHIFT:
            start = t
            # CTC 標的是字的「中段」偏前：附近有聲音起點就貼上去
            if len(run_starts):
                j = int(np.argmin(np.abs(run_starts - start)))
                if abs(run_starts[j] - start) <= SNAP:
                    start = float(run_starts[j])
        prev_end = out[-1].end if out else 0.0
        start = max(start, prev_end)
        out.append(Word(w.text, round(start, 3), 0.0))
    for i, w in enumerate(out):
        nxt = out[i + 1].start if i + 1 < len(out) else n * HOP
        orig = words[i]
        guess = w.start + max(orig.end - orig.start, 0.08)
        # 結尾：這個字開口後那段聲音結束的地方，最多到下一個字開口
        k = int(w.start / HOP)
        while k < n and voice[k]:
            k += 1
        end = k * HOP if k * HOP > w.start + 0.04 else guess
        w.end = round(max(min(end, nxt, w.start + 1.2), w.start + 0.04), 3)
    return out
