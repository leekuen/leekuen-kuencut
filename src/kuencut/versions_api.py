"""畫面呼叫的功能：多版本與輸出 mp4（LK-06）。由 server.py 轉進來。

產生版本、重新驗證某一版、輸出 mp4 都很久，放進 jobs 的背景工作（跟匯入、剪輯同一個排隊：
一個專案同時只做一件，剪輯中不能產生版本，反過來也一樣）。畫面拿 /api/job 問進度。
"""

from __future__ import annotations

import os
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs

from kuencut import jobs, projects, resolve_export, versions
from kuencut.verify import engine, fixes
from kuencut.verify_export_api import ApiError, _project

# 測試會換掉這幾個（不必真的轉逐字稿、問 Claude、開資料夾）
GENERATE = versions.generate
VERIFY_ONE = versions.verify_one
REFRESH = versions.refresh_preview
EXPORT = versions.export_mp4
OPEN = getattr(os, "startfile", None)

KINDS = ("versions", "version-verify", "version-mp4")
FRIENDLY = (versions.VersionError, fixes.FixError, engine.VerifyError)


def _vid(body_or_query: dict) -> str:
    vid = str(body_or_query.get("version", "")).strip().upper()
    if vid not in versions.IDS:
        raise ApiError("沒有這個版本")
    return vid


def _job(p: projects.Project) -> dict | None:
    job = jobs.current(str(p.path))
    return job.to_json() if job and job.kind in KINDS else None


def _busy_other(p: projects.Project) -> str:
    """這個專案正在做別件事（匯入、剪輯）時的白話說明。"""
    job = jobs.current(str(p.path))
    if job and job.state == "running" and job.kind not in KINDS:
        return {"import": "匯入素材", "transcribe": "轉逐字稿", "cut": "剪輯"}.get(job.kind, "別的工作")
    return ""


def _status(app, p: projects.Project) -> dict:
    return {**versions.status(p.path), "job": _job(p), "busy_other": _busy_other(p)}


def _inside_export(p: projects.Project, path: str) -> Path:
    target = Path(path).resolve()
    base = (p.path / "export").resolve()
    if target != base and base not in target.parents:
        raise ApiError("只能打開輸出資料夾裡的東西")
    if not target.exists():
        raise ApiError("找不到這個檔案或資料夾，可能被搬走了")
    return target


def _open_folder(folder: str) -> None:
    if OPEN is not None:
        try:
            OPEN(folder)
        except OSError:
            pass  # 打不開資料夾不影響輸出結果；畫面上還有「打開資料夾」


def handle_get(app, path: str, query: str):
    """回傳 (狀態碼, 資料)；不是這裡的功能回 None。"""
    q = {k: v[0] for k, v in parse_qs(query).items()}
    try:
        if path == "/api/versions":
            return HTTPStatus.OK, _status(app, _project(app, q.get("project", "")))
        if path == "/api/versions/reminder":
            p = _project(app, q.get("project", ""))
            rem = engine.export_reminder(p.path, versions.edit_list_name(_vid(q)))
            meta = versions.load_meta(p.path)
            if meta is not None and versions.is_stale(p.path, meta):
                rem = {**rem, "remind": True, "state": "versions_stale",
                       "message": "「剪輯」頁在產生這些版本之後又改過，這一版還是舊的剪輯；要用新的剪輯，先按「重新產生版本」。"
                                  + (rem["message"] if rem.get("remind") else "")}
            return HTTPStatus.OK, rem
    except ApiError as exc:
        return exc.status, {"error": str(exc)}
    return None


def handle_post(app, path: str, body: dict):
    if not path.startswith("/api/versions/"):
        return None
    try:
        p = _project(app, str(body.get("project", "")))
        folder = p.path
        if path == "/api/versions/build":
            job = jobs.start("versions", str(folder),
                             lambda pr: GENERATE(folder, pr, getattr(app, "home", None)), FRIENDLY)
            return HTTPStatus.OK, {"job": job.to_json()}
        if path == "/api/versions/verify":
            vid = _vid(body)
            job = jobs.start("version-verify", str(folder), lambda pr: VERIFY_ONE(folder, vid, pr), FRIENDLY)
            return HTTPStatus.OK, {"job": job.to_json()}
        if path == "/api/versions/fix":
            vid = _vid(body)
            if (_job(p) or {}).get("state") == "running":
                raise ApiError("還在處理上一件事，等它做完再修正")
            what = fixes.apply_fix(folder, versions.edit_list_name(vid), str(body.get("issue", "")))

            def refix(pr):
                REFRESH(folder, vid, pr)
                VERIFY_ONE(folder, vid, pr)
                return {"version": vid, "fixed": what}

            job = jobs.start("version-verify", str(folder), refix, FRIENDLY)
            return HTTPStatus.OK, {"job": job.to_json(), "fixed": what}
        if path == "/api/versions/mp4":
            vid = _vid(body)
            title = p.title

            def work(pr):
                out = EXPORT(folder, vid, title, pr)
                _open_folder(out["folder"])
                if p.stage != "export":
                    fresh = projects.read_project(folder)
                    fresh.stage = "export"
                    projects.write_project(fresh)
                return out

            job = jobs.start("version-mp4", str(folder), work, FRIENDLY)
            return HTTPStatus.OK, {"job": job.to_json()}
        if path == "/api/versions/resolve":
            vid = _vid(body)
            versions.get_version(folder, vid)
            out = resolve_export.export(folder, versions.edit_list_name(vid), title=f"{p.title}_{vid}版")
            out_folder = Path(out["folder"])
            return HTTPStatus.OK, {
                "folder": str(out_folder), "folder_label": out_folder.relative_to(folder).as_posix(),
                "guide": str(out_folder / out["files"]["guide"]), "files": out["files"],
            }
        if path == "/api/versions/open":
            target = _inside_export(p, str(body.get("path", "")))
            if OPEN is None:
                raise ApiError("這台電腦不能從這裡打開檔案")
            OPEN(str(target))
            return HTTPStatus.OK, {"ok": True}
    except ApiError as exc:
        return exc.status, {"error": str(exc)}
    except (versions.VersionError, fixes.FixError, resolve_export.ExportError) as exc:
        return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
    except jobs.Busy as exc:
        return HTTPStatus.CONFLICT, {"error": str(exc)}
    except OSError as exc:
        return HTTPStatus.BAD_REQUEST, {"error": f"打不開（{exc.strerror or exc}）"}
    return HTTPStatus.NOT_FOUND, {"error": "沒有這個功能"}
