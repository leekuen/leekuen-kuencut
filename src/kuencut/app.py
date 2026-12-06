"""啟動 kuencut：起本機服務，再用 pywebview 開成一個 Windows 視窗。

python -m kuencut            開視窗（雙擊 kuencut.bat 就是跑這個）
python -m kuencut --browser  不開視窗，改用預設瀏覽器打開（開發、走查用）
"""

from __future__ import annotations

import argparse
import json
import logging
import threading
import webbrowser

from kuencut import server, startup_error


class WindowApi:
    """給畫面呼叫的視窗功能（只有在 pywebview 視窗裡才有）。

    pywebview 會把這個物件所有不以 _ 開頭的屬性都開放給畫面、一路往下走；
    視窗物件一定要放在 _window，否則它會去走整個視窗物件，視窗直接卡死。
    """

    def __init__(self):
        self._window = None

    def pick_folder(self, start: str = "") -> str:
        import webview

        if self._window is None:
            return ""
        result = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=start or "")
        return result[0] if result else ""

    def pick_files(self) -> list[str]:
        """選素材檔（可以多選）。"""
        import webview

        if self._window is None:
            return []
        types = ("影片與照片 (*.mp4;*.mov;*.m4v;*.jpg;*.jpeg;*.png;*.heic)", "所有檔案 (*.*)")
        result = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=types)
        return list(result or [])

    def _on_drop(self, event) -> None:
        """檔案拖進視窗：pywebview 才拿得到完整路徑，交給畫面去匯入。"""
        files = (event or {}).get("dataTransfer", {}).get("files", []) or []
        paths = [f.get("pywebviewFullPath") for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        if paths and self._window is not None:
            self._window.evaluate_js(f"window.kuencutDropped && window.kuencutDropped({json.dumps(paths)})")

    def _listen_drops(self) -> None:
        from webview.dom import DOMEventHandler

        if self._window is not None:
            self._window.dom.document.events.drop += DOMEventHandler(self._on_drop, True, True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kuencut")
    parser.add_argument("--browser", action="store_true", help="用預設瀏覽器開，不開視窗")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)

    startup_error.setup_logging()
    try:
        httpd, url = server.start(server.App(), port=args.port)
    except Exception as exc:
        startup_error.report(exc, startup_error.STAGE_SERVER)
        return 1
    logging.info("service started on 127.0.0.1:%s", httpd.server_address[1])

    if args.browser:
        print(f"kuencut 已在瀏覽器打開；關掉這個視窗就會結束。網址：{url}")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return 0

    try:
        import webview
    except Exception as exc:
        startup_error.report(exc, startup_error.STAGE_IMPORT)
        httpd.shutdown()
        return 1

    api = WindowApi()
    shown = threading.Event()
    try:
        api._window = webview.create_window("kuencut", url, js_api=api, width=1100, height=760, min_size=(720, 520))
        api._window.events.shown += shown.set
        webview.start(api._listen_drops)
    except Exception as exc:
        if shown.is_set():
            # 視窗已經打開過才出的錯：不在這張票範圍，照舊只記日誌
            logging.exception("window failed after shown")
        else:
            startup_error.report(exc, startup_error.STAGE_WINDOW)
        httpd.shutdown()
        return 1
    httpd.shutdown()
    return 0
