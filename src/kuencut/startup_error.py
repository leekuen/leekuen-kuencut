"""kuencut 打不開時告訴使用者原因（LK-11）。

雙擊 kuencut.bat 是用 pythonw 啟動：出錯時沒有黑框可以印字，程式會靜靜結束。
這裡在視窗出現之前接住錯誤：先寫進日誌，再跳 Windows 提示框講白話原因與修法。

這個檔只能用 Python 內建的東西——要報的錯常常就是別的元件壞掉（例：numpy 載入失敗）。
"""

from __future__ import annotations

import logging
import os
import platform
import sys
import traceback
from pathlib import Path

LOG_NAME = "kuencut.log"
TITLE = "kuencut 打不開"

# 錯誤發生在哪一步
STAGE_IMPORT = "import"  # 載入元件
STAGE_SERVER = "server"  # 起本機服務
STAGE_WINDOW = "window"  # 開視窗（WebView2）

# 資料夾名稱 → pip 安裝名稱（不一樣的才列）
_PIP_NAMES = {
    "webview": "pywebview",
    "faster_whisper": "faster-whisper",
    "sherpa_onnx": "sherpa-onnx",
    "clr_loader": "clr-loader",
    "clr": "pythonnet",
}


def log_path() -> Path:
    """日誌位置；跟 projects.app_home() 同一個資料夾，但不依賴它載入得起來。"""
    try:
        from kuencut.projects import app_home

        return app_home() / LOG_NAME
    except Exception:
        env = os.environ.get("KUENCUT_HOME")
        if env:
            home = Path(env)
        elif os.environ.get("APPDATA"):
            home = Path(os.environ["APPDATA"]) / "kuencut"
        else:
            home = Path.home() / ".kuencut"
        home.mkdir(parents=True, exist_ok=True)
        return home / LOG_NAME


def setup_logging() -> Path:
    """設定日誌（重複呼叫沒關係）。要在載入其他元件之前做，否則元件壞掉時連日誌都寫不進去。"""
    path = log_path()
    logging.basicConfig(
        filename=path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )
    return path


def _chain(exc: BaseException):
    seen = set()
    e: BaseException | None = exc
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        yield e
        e = e.__cause__ or e.__context__


def _missing_module(exc: BaseException) -> str | None:
    """少了某個外部元件（ModuleNotFoundError）時回傳它的名稱。"""
    for e in _chain(exc):
        if isinstance(e, ModuleNotFoundError) and e.name:
            top = e.name.split(".")[0]
            if top != "kuencut":
                return top
    return None


def _broken_package(exc: BaseException) -> str | None:
    """錯誤堆疊裡第一個 site-packages 底下的元件（裝了但載入時壞掉）。"""
    for e in _chain(exc):
        files = [frame.filename for frame in traceback.extract_tb(e.__traceback__)]
        if isinstance(e, SyntaxError) and e.filename:  # 元件的檔案本身損毀
            files.append(e.filename)
        for filename in files:
            parts = Path(filename).parts
            lowered = [p.lower() for p in parts]
            if "site-packages" in lowered:
                i = lowered.index("site-packages")
                if i + 1 < len(parts):
                    name = parts[i + 1]
                    return name[:-3] if name.endswith(".py") else name
    return None


def pip_name(package: str) -> str:
    return _PIP_NAMES.get(package, package)


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    # numpy 這類錯誤訊息很長，真正的原因在「Original error was:」那一行
    for line in reversed(text.splitlines()):
        if line.strip().startswith("Original error was:"):
            return line.split(":", 1)[1].strip()
    return (text.splitlines() or [""])[0][:300]


def describe(exc: BaseException, stage: str, log: Path | None = None) -> str:
    """給使用者看的白話說明：出了什麼事、怎麼修、日誌在哪。"""
    log = log or log_path()
    # 開視窗時才載入的元件（pythonnet 這類）壞掉，也當成元件問題講
    about_package = stage == STAGE_IMPORT or any(isinstance(e, ImportError) for e in _chain(exc))
    missing = _missing_module(exc) if about_package else None
    if not missing and "pythonnet" in str(exc):  # pywebview 找不到 pythonnet 時丟的是自己的錯誤
        missing = "pythonnet"
    broken = _broken_package(exc) if about_package and not missing else None
    if missing:
        pip = pip_name(missing)
        lines = [
            f"少了需要的元件 {pip}。",
            "",
            "修法：打開 PowerShell，貼上這一行後按 Enter，裝完再雙擊 kuencut.bat：",
            f"python -m pip install --user {pip}",
        ]
    elif broken:
        pip = pip_name(broken)
        lines = [
            f"需要的元件 {pip} 壞掉了，載入不起來。",
            "",
            "修法：打開 PowerShell，貼上這一行後按 Enter，裝完再雙擊 kuencut.bat：",
            f"python -m pip install --user --force-reinstall --no-deps {pip}",
        ]
    elif stage == STAGE_SERVER:
        lines = [
            "kuencut 在這台電腦上的內部服務起不來。",
            "",
            "修法：重新開機後再雙擊 kuencut.bat；還是不行，把下面的日誌交給協助你的人。",
        ]
    elif stage == STAGE_WINDOW:
        lines = [
            "kuencut 的視窗元件（Microsoft Edge WebView2 Runtime）打不開。",
            "",
            "修法：到 Windows「設定 → 應用程式」找到 Microsoft Edge WebView2 Runtime，按「修改」修復"
            "（找不到就到微軟官網下載安裝），再雙擊 kuencut.bat。",
        ]
    else:
        lines = ["kuencut 啟動時出錯。", "", "請把下面的日誌交給協助你的人。"]
    lines += ["", f"錯誤訊息：{type(exc).__name__}: {_first_line(exc)}", f"日誌：{log}"]
    return "\n".join(lines)


def show_message(text: str, title: str = TITLE) -> None:
    """跳 Windows 提示框（只用內建的 ctypes）；跳不出來就印到 stderr（pythonw 沒有 stderr 就算了）。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x40000)  # 錯誤圖示、放最上層
        return
    except Exception:
        pass
    if sys.stderr is not None:
        print(f"{title}\n{text}", file=sys.stderr)


def report(exc: BaseException, stage: str, show=show_message) -> str:
    """寫日誌＋跳提示框，回傳提示框的文字。這裡自己不能再出錯。"""
    path = None
    try:
        path = setup_logging()
        logging.error(
            "startup failed at %s (python %s, %s, %s)",
            stage,
            platform.python_version(),
            sys.executable,
            platform.platform(),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
    except Exception:
        pass
    text = describe(exc, stage, path)
    try:
        show(text)
    except Exception:
        pass
    return text
