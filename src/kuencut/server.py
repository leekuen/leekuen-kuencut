"""本機服務：只聽 127.0.0.1，提供畫面檔與畫面要用的資料。

防護：
- 只綁 127.0.0.1、埠號每次隨機。
- 每次啟動產生一組通行碼，畫面網址帶著它；/api/ 沒帶對通行碼一律拒絕
  （避免電腦上其他網頁偷偷呼叫本機服務去叫 Claude 或建資料夾）。
- 檢查 Host 標頭，擋 DNS rebinding。
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import os
import sys

from kuencut import claude_cli, projects, script_room

UI_DIR = Path(__file__).parent / "ui"
MAX_BODY = 512 * 1024  # 腳本表整張送回來存，要留夠


class App:
    """服務的狀態：通行碼與設定資料夾（測試可換成暫存資料夾）。"""

    def __init__(self, home: Path | None = None, claude_runner=None, opener=None):
        self.token = secrets.token_urlsafe(24)
        self.home = home
        self.claude_runner = claude_runner
        self.opener = opener or _open_with_default_app


def _open_with_default_app(path: Path) -> None:
    """用 Windows 預設程式打開檔案（拍攝清單用瀏覽器開）。"""
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606
    else:
        import webbrowser

        webbrowser.open(path.as_uri())


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "kuencut"

        def log_message(self, fmt, *args):  # 不把請求內容印到主控台
            return

        # ── 共用 ──
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _error(self, status: int, message: str, **extra) -> None:
            self._json(status, {"error": message, **extra})

        def _api_ok(self) -> bool:
            if not self._host_ok():
                self._error(HTTPStatus.FORBIDDEN, "不接受這個來源")
                return False
            if not secrets.compare_digest(self.headers.get("X-Kuencut-Token", ""), app.token):
                self._error(HTTPStatus.FORBIDDEN, "通行碼不對，請重開 kuencut")
                return False
            return True

        def _body(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self._error(HTTPStatus.BAD_REQUEST, "送來的資料太大或格式不對")
                return None
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                data = None
            if not isinstance(data, dict):
                self._error(HTTPStatus.BAD_REQUEST, "送來的資料格式不對")
                return None
            return data

        # ── GET ──
        def do_GET(self):  # noqa: N802
            path = urlsplit(self.path).path
            if path.startswith("/api/"):
                if not self._api_ok():
                    return
                if path == "/api/projects":
                    return self._json(HTTPStatus.OK, {"projects": projects.list_projects(app.home)})
                if path == "/api/claude/status":
                    return self._json(HTTPStatus.OK, claude_cli.check_status(runner=app.claude_runner).to_json())
                return self._error(HTTPStatus.NOT_FOUND, "沒有這個功能")
            self._static(path)

        def _static(self, path: str) -> None:
            if not self._host_ok():
                return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
            name = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (UI_DIR / name).resolve()
            if UI_DIR.resolve() not in target.parents or not target.is_file():
                return self._send(HTTPStatus.NOT_FOUND, "找不到".encode(), "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript",):
                ctype += "; charset=utf-8"
            self._send(HTTPStatus.OK, target.read_bytes(), ctype)

        # ── POST ──
        def do_POST(self):  # noqa: N802
            path = urlsplit(self.path).path
            if not self._api_ok():
                return
            body = self._body()
            if body is None:
                return
            try:
                if path == "/api/projects":
                    p = projects.create_project(str(body.get("title", "")), str(body.get("parent", "")), app.home)
                    return self._json(HTTPStatus.CREATED, {"project": p.to_json()})
                if path == "/api/projects/open":
                    p = projects.open_project(str(body.get("path", "")), app.home)
                    return self._json(HTTPStatus.OK, {"project": p.to_json()})
                if path == "/api/projects/forget":
                    projects.forget_project(str(body.get("path", "")), app.home)
                    return self._json(HTTPStatus.OK, {"ok": True})
                if path.startswith("/api/script/"):
                    return self._script(path[len("/api/script/"):], body)
                if path == "/api/claude/ask":
                    message = str(body.get("message", "")).strip()
                    if not message:
                        return self._error(HTTPStatus.BAD_REQUEST, "請先輸入一句話")
                    reply = claude_cli.ask(message, cwd=app.home or projects.app_home(), runner=app.claude_runner)
                    return self._json(HTTPStatus.OK, {"reply": reply})
            except (projects.ProjectError, script_room.ScriptError) as exc:
                return self._error(HTTPStatus.BAD_REQUEST, str(exc))
            except claude_cli.ClaudeError as exc:
                return self._error(HTTPStatus.BAD_GATEWAY, str(exc), claude=exc.status.to_json())
            return self._error(HTTPStatus.NOT_FOUND, "沒有這個功能")

        def _script(self, action: str, body: dict) -> None:
            folder = script_room.project_folder(str(body.get("project", "")))
            run = app.claude_runner
            if action == "state":
                return self._json(HTTPStatus.OK, script_room.state(folder))
            if action == "rows":
                return self._json(HTTPStatus.OK, script_room.save_rows(folder, body.get("rows")))
            if action == "discuss":
                return self._json(HTTPStatus.OK, script_room.discuss(folder, str(body.get("message", "")), runner=run))
            if action == "references":
                return self._json(HTTPStatus.OK, script_room.find_references(folder, runner=run))
            if action == "finalize":
                return self._json(HTTPStatus.OK, script_room.finalize(folder))
            if action == "export":
                return self._json(HTTPStatus.OK, script_room.export_checklist(folder))
            if action == "open-checklist":
                target = folder / script_room.CHECKLIST_FILE
                if not target.exists():
                    return self._error(HTTPStatus.BAD_REQUEST, "還沒匯出拍攝清單")
                app.opener(target)
                return self._json(HTTPStatus.OK, {"ok": True})
            return self._error(HTTPStatus.NOT_FOUND, "沒有這個功能")

    return Handler


class _Server(ThreadingHTTPServer):
    # Windows 上 SO_REUSEADDR 會讓兩個程式共用同一個埠，別的程式就能搶走請求；關掉，埠被占用時直接報錯
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True


def start(app: App, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """在背景執行緒啟動服務，回傳 (server, 帶通行碼的畫面網址)。"""
    httpd = _Server(("127.0.0.1", port), make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="kuencut-server", daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/#token={app.token}"
    return httpd, url
