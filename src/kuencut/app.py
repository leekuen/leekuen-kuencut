"""啟動 kuencut：起本機服務，再用 pywebview 開成一個 Windows 視窗。

python -m kuencut            開視窗（雙擊 kuencut.bat 就是跑這個）
python -m kuencut --browser  不開視窗，改用預設瀏覽器打開（開發、走查用）
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import webbrowser

from kuencut import projects, server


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

    logging.basicConfig(
        filename=projects.app_home() / "kuencut.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )
    httpd, url = server.start(server.App(), port=args.port)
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
    except ImportError:
        logging.exception("pywebview missing")
        print("少了 pywebview，請先執行：python -m pip install pywebview", file=sys.stderr)
        return 1

    api = WindowApi()
    api._window = webview.create_window("kuencut", url, js_api=api, width=1100, height=760, min_size=(720, 520))
    webview.start(api._listen_drops)
    httpd.shutdown()
    return 0
