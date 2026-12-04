"""畫面呼叫的功能：二次驗證（LK-05）與輸出到 Resolve（LK-07）。由 server.py 轉進來。

驗證要跑一兩分鐘（轉逐字稿、問 Claude），在背景執行緒跑；畫面每隔一下來問進度。
同一個專案同時只會有一個驗證在跑。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import asdict
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs

from kuencut import projects, resolve_export
from kuencut.formats import edit_list as edit_list_fmt
from kuencut.verify import engine, fixes, report

# 測試會換掉這兩個（不必真的轉逐字稿、開資料夾）
RUN = engine.run_verification
OPEN = getattr(os, "startfile", None)

_jobs: dict[str, dict] = {}
_lock = threading.Lock()


class ApiError(Exception):
    def __init__(self, message: str, status: int = HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.status = status


def _project(app, path: str) -> projects.Project:
    """只接受專案清單上的資料夾（跟 server.py 同一條規則：不讓畫面指定任意資料夾去讀寫）。"""
    if not path or not path.strip():
        raise ApiError("沒有指定專案")
    key = os.path.normcase(os.path.abspath(path.strip()))
    for item in projects.list_projects(getattr(app, "home", None)):
        if item.get("status") == "ok" and os.path.normcase(os.path.abspath(item["path"])) == key:
            try:
                return projects.read_project(Path(item["path"]))
            except projects.FormatError:
                break
    raise ApiError("找不到這個專案，請回專案清單重新打開")


def _key(p: projects.Project) -> str:
    return os.path.normcase(os.path.abspath(p.path))


def _job_json(p: projects.Project) -> dict:
    with _lock:
        job = dict(_jobs.get(_key(p), {"state": "idle"}))
    return job


def _status(p: projects.Project) -> dict:
    name = edit_list_fmt.FILENAME
    has = (p.path / name).exists()
    r = report.load_report(p.path, name) if has else None
    out = {"has_edit_list": has, "job": _job_json(p), "report": None}
    if r is not None:
        out["report"] = {**asdict(r), "stale": report.is_stale(p.path, r)}
    return out


def _start(p: projects.Project, after_fix: str = "") -> dict:
    key = _key(p)
    with _lock:
        if _jobs.get(key, {}).get("state") == "running":
            return _jobs[key]
        job = {"state": "running", "step": "準備中", "error": "", "fixed": after_fix}
        _jobs[key] = job

    def step(msg: str) -> None:
        with _lock:
            job["step"] = msg

    def work() -> None:
        try:
            RUN(p.path, edit_list_fmt.FILENAME, progress=step)
            state, error = "done", ""
        except engine.VerifyError as exc:
            state, error = "error", str(exc)
        except Exception as exc:  # noqa: BLE001 — 背景執行緒的錯誤一定要回到畫面，不能默默消失
            state, error = "error", f"驗證中途出錯了（{type(exc).__name__}：{exc}）"
        if state == "done" and p.stage in ("script", "footage", "edit"):
            p.stage = "verify"
            _write_project(p)  # 先記好進度再說「完成」：畫面看到完成就會重讀專案
        with _lock:
            job.update(state=state, error=error, step="")

    threading.Thread(target=work, name="kuencut-verify", daemon=True).start()
    return job


def _write_project(p: projects.Project, tries: int = 10) -> None:
    """Windows 上畫面剛好在讀專案檔時，換檔會被拒（WinError 5）：等一下再試，最後還是不行就算了（只是進度標記）。"""
    for i in range(tries):
        try:
            projects.write_project(p)
            return
        except PermissionError:
            if i == tries - 1:
                return
            time.sleep(0.05 * (i + 1))


def _inside_export(p: projects.Project, path: str) -> Path:
    target = Path(path).resolve()
    base = p.path.joinpath(*resolve_export.EXPORT_DIR).resolve()
    if target != base and base not in target.parents:
        raise ApiError("只能打開輸出資料夾裡的東西")
    if not target.exists():
        raise ApiError("找不到這個檔案或資料夾，可能被搬走了")
    return target


def handle_get(app, path: str, query: str):
    """回傳 (狀態碼, 資料)；不是這裡的功能回 None。"""
    q = {k: v[0] for k, v in parse_qs(query).items()}
    try:
        if path == "/api/verify":
            return HTTPStatus.OK, _status(_project(app, q.get("project", "")))
        if path == "/api/export/reminder":
            p = _project(app, q.get("project", ""))
            return HTTPStatus.OK, engine.export_reminder(p.path)
    except ApiError as exc:
        return exc.status, {"error": str(exc)}
    return None


def handle_post(app, path: str, body: dict):
    try:
        if path == "/api/verify/start":
            p = _project(app, str(body.get("project", "")))
            if not (p.path / edit_list_fmt.FILENAME).exists():
                raise ApiError("還沒有剪輯結果，沒有東西可以驗證")
            _start(p)
            return HTTPStatus.OK, _status(p)
        if path == "/api/verify/fix":
            p = _project(app, str(body.get("project", "")))
            if _job_json(p).get("state") == "running":
                raise ApiError("驗證還在跑，等它跑完再修正")
            try:
                what = fixes.apply_fix(p.path, edit_list_fmt.FILENAME, str(body.get("issue", "")))
            except fixes.FixError as exc:
                raise ApiError(str(exc)) from None
            _start(p, after_fix=what)
            return HTTPStatus.OK, _status(p)
        if path == "/api/resolve/export":
            p = _project(app, str(body.get("project", "")))
            try:
                out = resolve_export.export(p.path, edit_list_fmt.FILENAME, title=p.title)
            except resolve_export.ExportError as exc:
                raise ApiError(str(exc)) from None
            folder = Path(out["folder"])
            return HTTPStatus.OK, {
                "folder": str(folder),
                "folder_label": str(folder.relative_to(p.path)),
                "guide": str(folder / out["files"]["guide"]),
                "files": out["files"],
            }
        if path == "/api/open":
            p = _project(app, str(body.get("project", "")))
            target = _inside_export(p, str(body.get("path", "")))
            if OPEN is None:
                raise ApiError("這台電腦不能從這裡打開檔案")
            OPEN(str(target))
            return HTTPStatus.OK, {"ok": True}
    except ApiError as exc:
        return exc.status, {"error": str(exc)}
    except OSError as exc:
        return HTTPStatus.BAD_REQUEST, {"error": f"打不開（{exc.strerror or exc}）"}
    return None

