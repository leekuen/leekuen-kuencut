"""載入轉逐字稿的工具（faster-whisper），失敗時講出真正壞在哪（LK-12）。

為什麼：以前只要 import 出錯就一律說「少了工具，請 pip install」，
但常見的是「裝了、卻載入失敗」（例：numpy 的 DLL 壞掉），照訊息去裝也修不好，真正原因被蓋掉。
"""

from __future__ import annotations

import importlib
import logging
import os
import sys

MODEL_NAME = os.environ.get("KUENCUT_WHISPER_MODEL", "large-v3-turbo")
INSTALL_CMD = "python -m pip install --user faster-whisper opencc"

# faster-whisper 載入時會用到的元件（import 名 → pip 名），失敗時逐一試出是哪一個壞了
DEPENDENCIES = (
    ("numpy", "numpy"),
    ("ctranslate2", "ctranslate2"),
    ("av", "av"),
    ("tokenizers", "tokenizers"),
    ("onnxruntime", "onnxruntime"),
    ("huggingface_hub", "huggingface-hub"),
    ("tqdm", "tqdm"),
    ("faster_whisper", "faster-whisper"),
)


class WhisperUnavailable(Exception):
    """轉逐字稿的工具打不開；訊息是給使用者看的白話。"""


PIP_NAMES = dict(DEPENDENCIES)


def pip_name(module: str | None) -> str:
    """模組名（可帶子模組，例 huggingface_hub._revision）→ 要重裝的 pip 名。"""
    top = (module or "faster_whisper").split(".")[0]
    return PIP_NAMES.get(top, top.replace("_", "-"))


def pip_spec(name: str) -> str:
    """重裝用的寫法：帶上目前裝的版本（例 huggingface-hub==1.22.0），只修不升級。

    為什麼：不帶版本的 --force-reinstall 會順便升到最新版（2026-12-07 實際把 1.22.0 升成 2.6.0）。
    """
    try:
        from importlib.metadata import version

        return f"{name}=={version(name)}"
    except Exception:  # noqa: BLE001 — 查不到版本（真的沒裝）就不帶
        return name


def _one_line(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {text[0] if text else ''}".strip().rstrip(":")


def _find_broken() -> tuple[str, BaseException] | None:
    """逐一載入元件，回傳第一個載入失敗的（pip 名, 錯誤）。"""
    for module, pip_name in DEPENDENCIES:
        try:
            importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001 — DLL 壞掉、版本不合都要抓到
            return pip_name, exc
    return None


def explain(exc: BaseException) -> str:
    """把 import faster_whisper 的錯誤翻成白話（真的沒裝／裝了但打不開）。"""
    if isinstance(exc, ModuleNotFoundError) and exc.name == "faster_whisper":
        return f"少了轉逐字稿的工具。請在 PowerShell 執行：{INSTALL_CMD}，裝好後把 kuencut 關掉重開。"
    broken = _find_broken()
    pip_name, cause = broken if broken else ("faster-whisper", exc)
    if isinstance(cause, ModuleNotFoundError) and cause.name:
        return (f"轉逐字稿的工具少了一個元件：{cause.name}。請在 PowerShell 執行："
                f"python -m pip install --user {pip_name}，裝好後把 kuencut 關掉重開。")
    return (f"轉逐字稿的工具裝了但打不開：{pip_name} 載入失敗（{_one_line(cause)}）。"
            f"請在 PowerShell 執行：python -m pip install --user --force-reinstall --no-deps {pip_spec(pip_name)}，"
            f"裝好後把 kuencut 關掉重開。（kuencut 用的 Python：{sys.executable}）")


def explain_load_failure(exc: BaseException) -> str | None:
    """建立模型時出的錯若是元件少了檔案（ImportError），翻成白話；其他錯回 None（照原本處理）。

    例：huggingface_hub 裝到一半，下載模型時才發現少了 huggingface_hub._revision（2026-12-07 實際遇到）。
    """
    if not isinstance(exc, ImportError):
        return None
    name = pip_name(getattr(exc, "name", None))
    message = (f"轉逐字稿的工具裡，元件 {name} 少了檔案或裝壞了（{_one_line(exc)}）。"
               f"請在 PowerShell 執行：python -m pip install --user --force-reinstall --no-deps {pip_spec(name)}，"
               f"裝好後把 kuencut 關掉重開。（kuencut 用的 Python：{sys.executable}）")
    logging.error("轉逐字稿的模型載入失敗（python=%s）：%s", sys.executable, message, exc_info=exc)
    return message


def whisper_model_class():
    """回傳 faster_whisper.WhisperModel；打不開就丟 WhisperUnavailable（白話），完整錯誤寫進 kuencut.log。"""
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # noqa: BLE001 — 不只 ImportError：DLL、版本衝突也要講清楚
        message = explain(exc)
        logging.exception("faster-whisper 載入失敗（python=%s；sys.path=%s）：%s", sys.executable, sys.path, message)
        raise WhisperUnavailable(message) from exc
    return WhisperModel


def broken_package() -> str | None:
    """啟動檢查用：faster-whisper 載入得起來回 None，否則回要重裝的 pip 名。"""
    try:
        import faster_whisper  # noqa: F401
    except Exception:  # noqa: BLE001
        broken = _find_broken()
        return broken[0] if broken else "faster-whisper"
    # 載入得起來還不夠：下載／找模型時才會用到的檔案也要在（不連網，只看本機）
    try:
        from faster_whisper.utils import download_model

        download_model(MODEL_NAME, local_files_only=True)
    except ImportError as exc:
        return pip_name(exc.name)
    except Exception:  # noqa: BLE001 — 模型還沒下載過之類，不算元件壞掉
        pass
    return None


if __name__ == "__main__":  # kuencut.bat：python -m kuencut.whisper_import → 印出要重裝的元件與版本（沒壞就不印）
    name = broken_package()
    if name:
        print(pip_spec(name))
