"""把成品的聲音重新轉一次逐字稿（本機 faster-whisper，逐字時間，轉成繁體）。

- 模型預設 large-v3-turbo，有顯示卡用顯示卡，沒有就用處理器（慢但能跑）；可用 KUENCUT_WHISPER_MODEL 換。
- 不上網送聲音：模型在本機跑（第一次用會下載模型）。
- 結果依聲音內容快取在專案的 verify/cache/，同一段聲音不重轉（按「修正」只改字幕，不必重轉）。
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import site
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from kuencut import whisper_import


@dataclass
class Word:
    text: str
    start: float  # 秒（時間軸）
    end: float


Transcriber = Callable[[Path, str], list[Word]]

_model = None
CACHE_TAG = b"v2"  # 轉逐字稿的做法改了就換，舊的快取不再用
_model_lock = threading.Lock()


class TranscribeError(Exception):
    """給使用者看的白話錯誤。"""


def _register_nvidia_dlls() -> None:
    """讓 ctranslate2 找得到用 pip 裝的 cuBLAS／cuDNN（Windows 不會自己去找）。"""
    if os.name != "nt":
        return
    dirs: list[str] = []
    try:
        dirs += site.getsitepackages() + [site.getusersitepackages()]
    except Exception:  # noqa: BLE001
        pass
    for d in dirs:
        for bin_dir in glob.glob(os.path.join(d, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(bin_dir)
            except OSError:
                pass
            os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")


def _load_model():
    global _model
    with _model_lock:
        if _model is not None:
            return _model
        _register_nvidia_dlls()
        try:
            WhisperModel = whisper_import.whisper_model_class()
        except whisper_import.WhisperUnavailable as exc:
            raise TranscribeError(str(exc)) from None
        name = os.environ.get("KUENCUT_WHISPER_MODEL", "large-v3-turbo")
        last: Exception | None = None
        for device, compute in (("cuda", "float16"), ("cpu", "int8")):
            try:
                _model = WhisperModel(name, device=device, compute_type=compute)
                return _model
            except Exception as exc:  # noqa: BLE001 — 顯示卡不能用就換處理器
                friendly = whisper_import.explain_load_failure(exc)
                if friendly:  # 元件少了檔案：換處理器也一樣（LK-12）
                    raise TranscribeError(friendly) from None
                last = exc
        raise TranscribeError(f"轉逐字稿的模型打不開（{last}）")


def _to_traditional(text: str) -> str:
    try:
        import opencc
    except ImportError:
        return text
    return opencc.OpenCC("s2twp").convert(text)


def whisper_transcribe(wav: Path, prompt: str = "") -> list[Word]:
    model = _load_model()
    try:
        segments, _info = model.transcribe(
            str(wav), language="zh", word_timestamps=True, initial_prompt=prompt or None,
            # 不要拿前一段的結果當提示：剪好的口播句句相連、沒有停頓，接著前文猜會整段跳過
            # （LK-06 用真實口播實測：剪緊的版本 783 字只聽到 120 字；關掉後 800 字）
            condition_on_previous_text=False,
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 300},
        )
        words = [Word(_to_traditional(w.word), float(w.start), float(w.end)) for seg in segments for w in (seg.words or [])]
    except RuntimeError as exc:
        # 顯示卡的函式庫不齊時，跑到一半才會出錯：改用處理器重來一次
        if "cuda" not in str(exc).lower() and "cublas" not in str(exc).lower():
            raise TranscribeError(f"轉逐字稿失敗（{exc}）") from None
        global _model
        from faster_whisper import WhisperModel

        with _model_lock:
            _model = WhisperModel(os.environ.get("KUENCUT_WHISPER_MODEL", "large-v3-turbo"), device="cpu", compute_type="int8")
        return whisper_transcribe(wav, prompt)
    return [w for w in words if w.text.strip()]


def cached_transcribe(wav: Path, prompt: str, cache_dir: Path, transcriber: Transcriber | None = None) -> list[Word]:
    digest = hashlib.sha256(CACHE_TAG + wav.read_bytes() + prompt.encode("utf-8")).hexdigest()[:24]
    cache = cache_dir / f"transcript-{digest}.json"
    if cache.exists():
        try:
            return [Word(**w) for w in json.loads(cache.read_text(encoding="utf-8"))]
        except (ValueError, TypeError, KeyError):
            pass
    words = (transcriber or whisper_transcribe)(wav, prompt)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([asdict(w) for w in words], ensure_ascii=False), encoding="utf-8")
    return words
