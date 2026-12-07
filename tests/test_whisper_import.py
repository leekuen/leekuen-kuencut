"""LK-12：轉逐字稿的工具打不開時，要講出真正壞在哪，不能一律說「沒裝」。"""

from __future__ import annotations

import sys
import types

import pytest

from kuencut import media, transcribe, whisper_import


def _fake_imports(monkeypatch, broken: dict[str, BaseException]):
    real = whisper_import.importlib.import_module

    def fake(name, *a, **k):
        if name in broken:
            raise broken[name]
        return real(name, *a, **k)

    monkeypatch.setattr(whisper_import.importlib, "import_module", fake)


def test_not_installed_says_install(monkeypatch):
    exc = ModuleNotFoundError("No module named 'faster_whisper'", name="faster_whisper")
    msg = whisper_import.explain(exc)
    assert "少了轉逐字稿的工具" in msg
    assert "pip install --user faster-whisper opencc" in msg


def test_installed_but_dll_broken_names_the_package(monkeypatch):
    dll = ImportError("DLL load failed while importing _multiarray_umath: 找不到指定的模組。")
    _fake_imports(monkeypatch, {"numpy": dll})
    msg = whisper_import.explain(ImportError("numpy 壞了"))
    assert "裝了但打不開" in msg
    assert "numpy" in msg and "DLL load failed" in msg
    assert "--force-reinstall --no-deps numpy==" in msg  # 帶版本：只修不升級
    assert "少了轉逐字稿的工具" not in msg
    assert sys.executable in msg


def test_missing_dependency_names_it(monkeypatch):
    _fake_imports(monkeypatch, {"av": ModuleNotFoundError("No module named 'av'", name="av")})
    msg = whisper_import.explain(ImportError("x"))
    assert "少了一個元件：av" in msg
    assert "pip install --user av" in msg


def test_non_import_error_is_caught_and_logged(monkeypatch, caplog):
    """DLL、版本衝突不一定丟 ImportError；一樣要變成白話錯誤，完整錯誤進記錄檔。"""
    monkeypatch.setitem(sys.modules, "faster_whisper", types.ModuleType("faster_whisper"))  # 載入了但是壞的
    _fake_imports(monkeypatch, {"faster_whisper": OSError("[WinError 126] 找不到指定的模組")})
    with caplog.at_level("ERROR"), pytest.raises(whisper_import.WhisperUnavailable) as info:
        whisper_import.whisper_model_class()
    assert "裝了但打不開：faster-whisper 載入失敗（OSError" in str(info.value)
    assert "faster-whisper 載入失敗" in caplog.text


def test_transcribe_load_model_raises_friendly_media_error(monkeypatch):
    monkeypatch.setattr(transcribe, "_model", None)
    monkeypatch.setattr(whisper_import, "whisper_model_class",
                        lambda: (_ for _ in ()).throw(whisper_import.WhisperUnavailable("numpy 打不開")))
    with pytest.raises(media.MediaError, match="numpy 打不開"):
        transcribe._load_model()


def test_broken_package_none_when_ok(monkeypatch):
    pytest.importorskip("faster_whisper")
    assert whisper_import.broken_package() is None


def test_model_load_missing_submodule_names_package(monkeypatch):
    """2026-12-07 實際遇到：建立模型時 No module named 'huggingface_hub._revision'。"""
    err = ModuleNotFoundError("No module named 'huggingface_hub._revision'", name="huggingface_hub._revision")

    class Boom:
        def __init__(self, *a, **k):
            raise err

    monkeypatch.setattr(transcribe, "_model", None)
    monkeypatch.setattr(whisper_import, "whisper_model_class", lambda: Boom)
    with pytest.raises(media.MediaError) as info:
        transcribe._load_model()
    msg = str(info.value)
    assert "huggingface-hub 少了檔案或裝壞了" in msg
    assert "--force-reinstall --no-deps huggingface-hub==" in msg


def test_explain_load_failure_ignores_other_errors():
    assert whisper_import.explain_load_failure(RuntimeError("CUDA driver")) is None


def test_broken_package_reports_missing_file_in_download_path(monkeypatch):
    pytest.importorskip("faster_whisper")
    import faster_whisper.utils as fw_utils

    def boom(*a, **k):
        raise ModuleNotFoundError("No module named 'huggingface_hub._revision'", name="huggingface_hub._revision")

    monkeypatch.setattr(fw_utils, "download_model", boom)
    assert whisper_import.broken_package() == "huggingface-hub"


def test_pip_spec_pins_installed_version():
    from importlib.metadata import version

    assert whisper_import.pip_spec("numpy") == f"numpy=={version('numpy')}"
    assert whisper_import.pip_spec("no-such-package-xyz") == "no-such-package-xyz"
