"""口播轉逐字稿（本機 faster-whisper，沿用 video-use／kuen-video-editing 的做法），再逐字對時。

- 模型：large-v3-turbo，有 NVIDIA 顯卡用顯卡，沒有就用 CPU；簡體轉繁體（OpenCC s2twp）。
- 逐字對時：faster-whisper 標的字時間可能偏差（字頭常常被拉進前面的空白裡），
  用聲音的音量把每個字的頭尾推到真正有聲音的地方。剪點和字幕時間都靠它。
  剪點對不準時，先看這裡的時間是不是標錯，不要先去改剪輯程式（LK-03 需求細節）。
- 結果存在專案資料夾的 transcripts/<素材代號>.json，素材沒變就不重轉（video-use 規則 9）。
"""

from __future__ import annotations

import glob
import os
import re
import site
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from kuencut import jsonfile, media, whisper_import

MODEL_NAME = os.environ.get("KUENCUT_WHISPER_MODEL", "large-v3-turbo")
ZH_PROMPT = "以下是繁體中文的內容。"
FORMAT_ID = "kuencut.transcript"
VERSION = 1
REFINE_VERSION = 5  # 逐字對時的做法改了就加一：快取裡的原始逐字稿重新對時，不用重轉

_model = None
_model_lock = threading.Lock()
_run_lock = threading.Lock()  # 一次只轉一支（顯示卡記憶體有限）


@dataclass
class Word:
    text: str
    start: float
    end: float

    def to_json(self) -> dict:
        return {"text": self.text, "start": round(self.start, 3), "end": round(self.end, 3)}


def _register_nvidia_dlls() -> None:
    """讓 faster-whisper 找得到 pip 裝的 cuBLAS／cuDNN（Windows）。"""
    if os.name != "nt":
        return
    dirs: list[str] = []
    try:
        dirs.extend(site.getsitepackages())
        dirs.append(site.getusersitepackages())
    except Exception:  # noqa: BLE001
        pass
    for d in dirs:
        for bin_dir in glob.glob(os.path.join(d, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(bin_dir)
            except OSError:
                pass
            os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")


def _load_model(device: str | None = None):
    global _model
    with _model_lock:
        if _model is not None and device is None:
            return _model
        _register_nvidia_dlls()
        try:
            WhisperModel = whisper_import.whisper_model_class()
        except whisper_import.WhisperUnavailable as exc:
            raise media.MediaError(str(exc)) from None
        tries = [device] if device else ["cuda", "cpu"]
        last: Exception | None = None
        for dev in tries:
            try:
                _model = WhisperModel(MODEL_NAME, device=dev, compute_type="float16" if dev == "cuda" else "int8")
                _model.kuencut_device = dev
                return _model
            except Exception as exc:  # noqa: BLE001  沒有顯卡驅動等
                friendly = whisper_import.explain_load_failure(exc)
                if friendly:  # 元件少了檔案：換處理器也一樣，直接講要重裝哪個（LK-12）
                    raise media.MediaError(friendly) from None
                last = exc
        raise media.MediaError(f"轉逐字稿的模型載入失敗：{last}")


def _to_traditional():
    try:
        import opencc

        return opencc.OpenCC("s2twp").convert
    except Exception:  # noqa: BLE001
        return lambda s: s


_LATIN_TERM = re.compile(r"[A-Za-z][A-Za-z0-9&'\-]*(?: [A-Z][A-Za-z0-9&'\-]*)*")


def prompt_for(script_lines: list[str]) -> str:
    """給模型的提示：固定一句繁體中文，加上腳本裡的英文專有名詞（幫它拼對）。"""
    terms: list[str] = []
    for line in script_lines:
        for t in _LATIN_TERM.findall(line):
            if t not in terms:
                terms.append(t)
    return ZH_PROMPT + ("" if not terms else "內容會提到：" + "、".join(terms[:20]) + "。")


def transcribe(audio_path: Path, prompt: str = ZH_PROMPT, on_progress: Callable[[float], None] | None = None) -> list[Word]:
    """轉逐字稿，回傳每個字的時間（尚未對時）。on_progress 收 0～1。"""
    model = _load_model()
    conv = _to_traditional()
    with _run_lock:

        def run(m):
            segments, info = m.transcribe(
                str(audio_path), language="zh", initial_prompt=prompt, word_timestamps=True,
                vad_filter=True, vad_parameters={"min_silence_duration_ms": 300}, condition_on_previous_text=False,
            )
            words: list[Word] = []
            total = max(float(info.duration or 0), 0.001)
            for seg in segments:
                for w in seg.words or []:
                    text = conv((w.word or "").strip())
                    if text:
                        words.append(Word(text, float(w.start), float(w.end)))
                if on_progress:
                    on_progress(min(1.0, float(seg.end) / total))
            return words

        try:
            return run(model)
        except Exception:  # noqa: BLE001  顯卡載得起來、跑到一半才缺檔案 → 改用 CPU 重來
            if getattr(model, "kuencut_device", "") != "cuda":
                raise
            return run(_load_model("cpu"))


# ── 逐字對時 ──

HOP = 0.01  # 音量每 10 毫秒一格


def voice_threshold(db: np.ndarray) -> float:
    """有聲音的門檻：背景噪音（第 10 百分位）以上 12 dB，至少 -50 dB。"""
    floor = float(np.percentile(db, 10))
    return max(floor + 12.0, -50.0)


MIN_RUN = 9  # 有聲音至少連續 90 毫秒才算講話（更短的是雜音、碰麥克風、嘴唇聲）


def solid_voice(db: np.ndarray) -> np.ndarray:
    """每 10 毫秒一格：是不是在講話（短於 60 毫秒的聲音不算）。"""
    voiced = db > voice_threshold(db)
    out = voiced.copy()
    i, n = 0, len(voiced)
    while i < n:
        if voiced[i]:
            j = i
            while j < n and voiced[j]:
                j += 1
            if j - i < MIN_RUN:
                out[i:j] = False
            i = j
        else:
            i += 1
    return out


def voice_runs(voice: np.ndarray) -> list[tuple[int, int]]:
    """連續講話的每一段（格索引，含頭不含尾）。"""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], voice.astype(np.int8), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True))


def refine_words(words: list[Word], db: np.ndarray) -> list[Word]:
    """把每個字的頭尾貼到「屬於它」的那幾段聲音上，不越過前後字。

    faster-whisper 常把字頭標在前一個字的尾巴上（例：「拜拜」標早了 0.58 秒，落在「好」的聲音裡）。
    一段聲音有一半以上落在這個字的範圍裡、或佔了這個字一半以上，才算這個字的。
    """
    if not words:
        return []
    voice = solid_voice(db)
    runs = voice_runs(voice)
    n = len(voice)
    out: list[Word] = []
    k0 = 0
    for i, w in enumerate(words):
        prev_end = out[-1].end if out else 0.0
        nxt = words[i + 1].start if i + 1 < len(words) else n * HOP
        ws, we = w.start / HOP, max(w.end, w.start + 0.02) / HOP
        while k0 < len(runs) and runs[k0][1] < ws - 50:
            k0 += 1
        mine = []
        for a, b in runs[k0:]:
            if a > we:
                break
            overlap = min(b, we) - max(a, ws)
            if overlap > 0 and (overlap >= 0.5 * (b - a) or overlap >= 0.5 * (we - ws)):
                mine.append((a, b))
        if not mine:
            # 整個字標早了（字頭字尾都落在沒聲音的地方）：用 0.7 秒內緊接著的那段聲音
            for a, b in runs[k0:]:
                if a >= ws - 5 and a * HOP < min(w.end + 0.7, nxt + 0.7) and not voice[int(min(we, n - 1))]:
                    mine = [(a, b)]
                    break
                if a > we + 70:
                    break
        if mine:
            start = max(mine[0][0] * HOP, prev_end)
            end = min(mine[-1][1] * HOP, max(nxt, mine[0][0] * HOP + 0.04), max(w.end, mine[0][0] * HOP) + 0.15)
        else:
            start, end = max(w.start, prev_end), w.end
        start = max(start, prev_end)
        end = max(end, start + 0.04)
        out.append(Word(w.text, round(start, 3), round(end, 3)))
    return out


# ── 快取 ──


def _signature(path: Path) -> dict:
    st = Path(path).stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _read_cache(cache: Path, source: Path) -> dict | None:
    if not cache.exists():
        return None
    try:
        data = jsonfile.read_json(cache)
    except jsonfile.FormatError:
        return None
    if not isinstance(data, dict) or data.get("format") != FORMAT_ID or data.get("version") != VERSION:
        return None
    if data.get("source") != _signature(source):
        return None
    return data


def _words(raw: list) -> list[Word]:
    return [Word(w["text"], float(w["start"]), float(w["end"])) for w in raw]


def refine_key() -> str:
    """對時的做法（版本＋用哪種方法）。做法變了，快取裡的原始逐字稿就重新對時。"""
    from kuencut import align

    return f"{REFINE_VERSION}-{'sensevoice' if align.available() else 'energy'}"


def load_cached(cache: Path, source: Path) -> list[Word] | None:
    """讀快取的逐字稿（已對時）。素材變了、或對時的做法改過，回 None。"""
    data = _read_cache(cache, source)
    if data is None or data.get("refine") != refine_key():
        return None
    try:
        return _words(data["words"])
    except (KeyError, TypeError, ValueError):
        return None


def transcribe_cached(source: Path, cache: Path, prompt: str = ZH_PROMPT,
                      on_progress: Callable[[float], None] | None = None) -> list[Word]:
    """轉逐字稿＋逐字對時，存快取；素材沒變就直接讀快取（對時的做法改過就只重新對時，不重轉）。"""
    from kuencut import align

    key = refine_key()
    data = _read_cache(cache, source)
    if data is not None and data.get("refine") == key:
        if on_progress:
            on_progress(1.0)
        return _words(data["words"])
    raw = _words(data["raw"]) if data is not None else transcribe(source, prompt, on_progress)
    samples = media.read_audio(source)
    db = media.energy_db(samples)
    words = align.align(raw, samples, db) if align.available() else refine_words(raw, db)
    jsonfile.write_json(cache, {
        "format": FORMAT_ID, "version": VERSION, "source": _signature(source), "model": MODEL_NAME,
        "refine": key, "words": [w.to_json() for w in words], "raw": [w.to_json() for w in raw],
    })
    if on_progress:
        on_progress(1.0)
    return words
