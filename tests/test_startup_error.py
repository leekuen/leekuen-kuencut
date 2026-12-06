"""LK-11：kuencut 打不開時，提示框講得出原因、日誌記得下來。"""

import logging
import sys
import types

import pytest

from kuencut import app, startup_error
from kuencut.startup_error import STAGE_IMPORT, STAGE_SERVER, STAGE_WINDOW


def _raise_in_fake_site_package(tmp_path, package: str, error: Exception):
    """在一個假的 site-packages/<package>/ 檔案裡丟錯，模擬「裝了但載入時壞掉」。"""
    pkg = tmp_path / "site-packages" / package
    pkg.mkdir(parents=True)
    src = pkg / "__init__.py"
    src.write_text("def boom(err):\n    raise err\n", encoding="utf-8")
    ns: dict = {}
    exec(compile(src.read_text(encoding="utf-8"), str(src), "exec"), ns)
    try:
        ns["boom"](error)
    except Exception as exc:
        return exc
    raise AssertionError("沒有丟出錯誤")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("KUENCUT_HOME", str(h))
    return h


def test_missing_module_names_pip_package_and_install_command():
    try:
        import kuencut_no_such_component  # noqa: F401
    except ModuleNotFoundError as exc:
        err = exc
    text = startup_error.describe(err, STAGE_IMPORT)
    assert "少了需要的元件 kuencut_no_such_component" in text
    assert "python -m pip install --user kuencut_no_such_component" in text
    assert "kuencut.log" in text


def test_missing_webview_uses_pip_name():
    err = ModuleNotFoundError("No module named 'webview'", name="webview")
    text = startup_error.describe(err, STAGE_IMPORT)
    assert "少了需要的元件 pywebview" in text
    assert "pip install --user pywebview" in text


def test_broken_package_like_numpy_dll_failure(tmp_path):
    """今天實際遇到的：numpy 裝壞，DLL load failed，錯誤訊息裡沒有元件名稱。"""
    msg = (
        "\n\nIMPORTANT: PLEASE READ THIS FOR ADVICE ON HOW TO SOLVE THIS ISSUE!\n...\n"
        "Original error was: DLL load failed while importing _multiarray_umath: 找不到指定的模組。\n"
    )
    err = _raise_in_fake_site_package(tmp_path, "numpy", ImportError(msg))
    text = startup_error.describe(err, STAGE_IMPORT)
    assert "需要的元件 numpy 壞掉了" in text
    assert "python -m pip install --user --force-reinstall --no-deps numpy" in text
    assert "DLL load failed while importing _multiarray_umath" in text


def test_corrupted_package_file_syntax_error(tmp_path):
    bad = tmp_path / "site-packages" / "jieba" / "__init__.py"
    bad.parent.mkdir(parents=True)
    bad.write_text('x = "\n', encoding="utf-8")
    try:
        compile(bad.read_text(encoding="utf-8"), str(bad), "exec")
    except SyntaxError as exc:
        err = exc
    text = startup_error.describe(err, STAGE_IMPORT)
    assert "需要的元件 jieba 壞掉了" in text


def test_missing_module_inside_kuencut_is_not_blamed_on_a_package():
    err = ModuleNotFoundError("No module named 'kuencut.nope'", name="kuencut.nope")
    text = startup_error.describe(err, STAGE_IMPORT)
    assert "kuencut 啟動時出錯" in text
    assert "pip install" not in text


def test_server_failure_message():
    text = startup_error.describe(OSError("address in use"), STAGE_SERVER)
    assert "內部服務起不來" in text
    assert "OSError: address in use" in text


def test_window_failure_points_to_webview2():
    text = startup_error.describe(RuntimeError("CoreWebView2 init failed"), STAGE_WINDOW)
    assert "WebView2" in text
    assert "pip install" not in text


def test_window_failure_caused_by_broken_package_is_reported_as_package(tmp_path):
    err = _raise_in_fake_site_package(tmp_path, "clr_loader", ImportError("DLL load failed"))
    text = startup_error.describe(err, STAGE_WINDOW)
    assert "需要的元件 clr-loader 壞掉了" in text


def test_pywebview_missing_pythonnet_message():
    text = startup_error.describe(RuntimeError("You must have pythonnet installed in order to use pywebview."), STAGE_WINDOW)
    assert "少了需要的元件 pythonnet" in text


def test_report_writes_log_and_shows_message(home):
    shown = []
    logging.getLogger().handlers.clear()
    try:
        raise ModuleNotFoundError("No module named 'webview'", name="webview")
    except ModuleNotFoundError as exc:
        text = startup_error.report(exc, STAGE_IMPORT, show=shown.append)
    logging.shutdown()
    assert shown == [text]
    log = (home / "kuencut.log").read_text(encoding="utf-8")
    assert "startup failed at import" in log
    assert "Traceback" in log and "ModuleNotFoundError" in log
    assert str(home / "kuencut.log") in text


def test_report_never_raises_even_if_message_box_fails():
    def broken_show(_text):
        raise RuntimeError("no display")

    startup_error.report(ValueError("x"), STAGE_SERVER, show=broken_show)


def test_main_reports_server_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(app.startup_error, "report", lambda exc, stage, **k: calls.append(stage))

    def fail(*a, **k):
        raise OSError("port busy")

    monkeypatch.setattr(app.server, "start", fail)
    assert app.main([]) == 1
    assert calls == [STAGE_SERVER]


class _FakeHttpd:
    server_address = ("127.0.0.1", 1)

    def shutdown(self):
        pass


def _fake_webview(start):
    window = types.SimpleNamespace(events=types.SimpleNamespace(shown=_Event()))
    return types.SimpleNamespace(create_window=lambda *a, **k: window, start=lambda *a, **k: start(window))


class _Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self):
        for fn in self.handlers:
            fn()


def _run_main_with_webview(monkeypatch, start):
    calls = []
    monkeypatch.setattr(app.startup_error, "report", lambda exc, stage, **k: calls.append(stage))
    monkeypatch.setattr(app.server, "start", lambda *a, **k: (_FakeHttpd(), "http://x"))
    monkeypatch.setitem(sys.modules, "webview", _fake_webview(start))
    return app.main([]), calls


def test_main_reports_window_failure_before_shown(monkeypatch):
    def start(_window):
        raise RuntimeError("WebView2 broken")

    code, calls = _run_main_with_webview(monkeypatch, start)
    assert code == 1
    assert calls == [STAGE_WINDOW]


def test_main_does_not_pop_up_for_errors_after_window_shown(monkeypatch):
    def start(window):
        window.events.shown.fire()
        raise RuntimeError("later")

    code, calls = _run_main_with_webview(monkeypatch, start)
    assert code == 1
    assert calls == []


def test_main_normal_window_no_report(monkeypatch):
    code, calls = _run_main_with_webview(monkeypatch, lambda w: w.events.shown.fire())
    assert code == 0
    assert calls == []
