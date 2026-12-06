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
import os
import secrets
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from kuencut import (
    cards,
    claude_cli,
    cutting,
    footage,
    jobs,
    media,
    progress,
    projects,
    script_room,
    stock_api,
    verify_export_api,
    versions_api,
)
from kuencut.jsonfile import FormatError

UI_DIR = Path(__file__).parent / "ui"
MAX_BODY = 512 * 1024  # 腳本表整張送回來存，要留夠
MEDIA_DIRS = ("cut", footage.MEDIA_DIR, "versions")  # 畫面只拿得到專案裡這幾個資料夾的檔（預覽、試聽片段、工作檔、版本預覽）
FRIENDLY = (footage.FootageError, cutting.CutError, media.MediaError, FormatError, projects.ProjectError,
            script_room.ScriptError, cards.CardError)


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


def _cards_summary(folder: Path) -> dict:
    """剪輯頁的圖卡清單（LK-10）：每張在第幾秒、哪一句、什麼樣式、什麼字。"""
    from kuencut.formats import edit_list

    path = folder / edit_list.FILENAME
    try:
        el = edit_list.load(path) if path.exists() else None
    except FormatError:
        el = None
    try:
        sheet = footage.read_sheet(folder)
    except FormatError:
        sheet = None
    return cards.summary(folder, el, sheet)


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

        def _project(self, raw: str) -> Path:
            """只接受清單上的專案資料夾（不讓畫面指定任意資料夾去讀檔）。"""
            key = os.path.normcase(os.path.abspath(raw or "."))
            for p in projects.list_projects(app.home):
                if p.get("status") == "ok" and os.path.normcase(os.path.abspath(p["path"])) == key:
                    return Path(p["path"])
            raise projects.ProjectError("找不到這個專案，請回專案清單重新打開")

        def _job_json(self, folder: Path) -> dict | None:
            job = jobs.current(str(folder))
            return job.to_json() if job else None

        # ── GET ──
        def do_GET(self):  # noqa: N802
            url = urlsplit(self.path)
            path = url.path
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if path == "/media":
                return self._media(query)
            if path.startswith("/api/"):
                if not self._api_ok():
                    return
                try:
                    if path == "/api/projects":
                        listed = projects.list_projects(app.home)
                        for p in listed:  # LK-08：首頁卡片的進度線與「下一步」
                            if p.get("status") == "ok":
                                p["steps"] = progress.steps(Path(p["path"]))
                        return self._json(HTTPStatus.OK, {"projects": listed})
                    if path == "/api/progress":  # LK-08：步驟條的打勾
                        folder = self._project(query.get("path", ""))
                        return self._json(HTTPStatus.OK, {"steps": progress.steps(folder)})
                    if path == "/api/claude/status":
                        return self._json(HTTPStatus.OK, claude_cli.check_status(runner=app.claude_runner).to_json())
                    if path == "/api/project":
                        folder = self._project(query.get("path", ""))
                        return self._json(HTTPStatus.OK, {"project": projects.read_project(folder).to_json()})
                    if path == "/api/footage":
                        folder = self._project(query.get("path", ""))
                        return self._json(HTTPStatus.OK, {**footage.state(folder), "job": self._job_json(folder)})
                    if path == "/api/cut":
                        folder = self._project(query.get("path", ""))
                        cut = cutting.load_cut(folder)
                        return self._json(HTTPStatus.OK, {"result": cut.get("result"), "choices": cut["choices"],
                                                          "cards": _cards_summary(folder),  # LK-10
                                                          "job": self._job_json(folder)})
                    if path == "/api/job":
                        job = jobs.get(query.get("id", ""))
                        if job is None:
                            return self._error(HTTPStatus.NOT_FOUND, "找不到這件工作")
                        return self._json(HTTPStatus.OK, {"job": job.to_json()})
                    handled = (versions_api.handle_get(app, path, url.query)  # LK-06
                               or verify_export_api.handle_get(app, path, url.query)  # LK-05／LK-07
                               or stock_api.handle_get(app, path, url.query))  # LK-09
                    if handled:
                        return self._json(*handled)
                except FRIENDLY as exc:
                    return self._error(HTTPStatus.BAD_REQUEST, str(exc))
                return self._error(HTTPStatus.NOT_FOUND, "沒有這個功能")
            self._static(path)

        def _media(self, query: dict) -> None:
            """預覽影片與試聽片段（影片標籤沒辦法帶標頭，通行碼放在網址；支援拖曳進度條要的 Range）。"""
            if not self._host_ok() or not secrets.compare_digest(query.get("token", ""), app.token):
                return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
            try:
                folder = self._project(query.get("path", "")).resolve()
            except projects.ProjectError:
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            target = (folder / query.get("file", "")).resolve()
            allowed = [(folder / d).resolve() for d in MEDIA_DIRS]
            if not any(a in target.parents for a in allowed) or not target.is_file():
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            size = target.stat().st_size
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            start, end = 0, size - 1
            rng = self.headers.get("Range", "")
            status = HTTPStatus.OK
            if rng.startswith("bytes="):
                a, _, b = rng[6:].split(",")[0].partition("-")
                try:
                    if a:
                        start = int(a)
                        end = min(int(b), size - 1) if b else size - 1
                    else:
                        start = max(0, size - int(b))
                except ValueError:
                    start, end = 0, size - 1
                if start > end or start >= size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "no-store")
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with open(target, "rb") as fh:
                    fh.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = fh.read(min(1 << 20, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (ConnectionError, OSError):
                pass  # 播放器中途換段，連線被關掉是正常的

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
                if path.startswith("/api/footage/") or path.startswith("/api/cut/"):
                    return self._project_post(path, body)
                if path.startswith("/api/script/"):
                    return self._script(path[len("/api/script/"):], body)
                if path == "/api/claude/ask":
                    message = str(body.get("message", "")).strip()
                    if not message:
                        return self._error(HTTPStatus.BAD_REQUEST, "請先輸入一句話")
                    reply = claude_cli.ask(message, cwd=app.home or projects.app_home(), runner=app.claude_runner)
                    return self._json(HTTPStatus.OK, {"reply": reply})
                handled = (versions_api.handle_post(app, path, body)  # LK-06
                           or verify_export_api.handle_post(app, path, body)  # LK-05／LK-07
                           or stock_api.handle_post(app, path, body))  # LK-09
                if handled:
                    return self._json(*handled)
            except FRIENDLY as exc:
                return self._error(HTTPStatus.BAD_REQUEST, str(exc))
            except jobs.Busy as exc:
                return self._error(HTTPStatus.CONFLICT, str(exc))
            except claude_cli.ClaudeError as exc:
                return self._error(HTTPStatus.BAD_GATEWAY, str(exc), claude=exc.status.to_json())
            return self._error(HTTPStatus.NOT_FOUND, "沒有這個功能")

        def _project_post(self, path: str, body: dict):
            folder = self._project(str(body.get("path", "")))
            item = str(body.get("id", ""))
            if path == "/api/footage/import":
                files = body.get("files")
                if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
                    return self._error(HTTPStatus.BAD_REQUEST, "請選擇要匯入的檔案或資料夾")
                job = jobs.start("import", str(folder), lambda pr: footage.import_files(folder, files, pr), FRIENDLY)
                return self._json(HTTPStatus.ACCEPTED, {"job": job.to_json()})
            if path == "/api/footage/row":
                row = body.get("row")
                footage.set_row(folder, item, int(row) if row not in (None, "") else None)
                return self._json(HTTPStatus.OK, footage.state(folder))
            if path == "/api/footage/kind":
                need = footage.set_kind(folder, item, str(body.get("kind", "")))

                def retranscribe(pr):
                    footage.transcribe_pending(folder, pr)
                    footage.rematch(folder)
                    return {}

                if need:
                    job = jobs.start("transcribe", str(folder), retranscribe, FRIENDLY)
                    return self._json(HTTPStatus.ACCEPTED, {"job": job.to_json()})
                footage.rematch(folder)
                return self._json(HTTPStatus.OK, footage.state(folder))
            if path == "/api/footage/remove":
                footage.remove(folder, item)
                footage.rematch(folder)
                return self._json(HTTPStatus.OK, footage.state(folder))
            if path == "/api/footage/relink":
                footage.relink(folder, item, str(body.get("file", "")))
                return self._json(HTTPStatus.OK, footage.state(folder))
            if path == "/api/cut/build":
                job = jobs.start("cut", str(folder), lambda pr: cutting.build(folder, pr, app.home), FRIENDLY)
                return self._json(HTTPStatus.ACCEPTED, {"job": job.to_json()})
            if path == "/api/cut/choices":
                changes = body.get("changes")
                if not isinstance(changes, dict):
                    return self._error(HTTPStatus.BAD_REQUEST, "送來的修改格式不對")
                if changes.get("cards"):  # LK-10：圖卡先檢查，不對就整批不存（剪輯的修改也還沒存）
                    sheet = footage.read_sheet(folder)
                    if sheet is None:
                        return self._error(HTTPStatus.BAD_REQUEST, "還沒有腳本表")
                    cards.update(folder, changes["cards"], sheet)
                choices = cutting.update_choices(folder, changes, app.home)
                return self._json(HTTPStatus.OK, {"choices": choices, "cards": _cards_summary(folder)})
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
