"""畫面呼叫的功能：找免費素材（LK-09）。由 server.py 轉進來。

找候選（要問 Claude、連素材站）與下載挑中的候選都放進 jobs 的背景工作，跟匯入、剪輯同一個排隊：
一個專案同時只做一件（挑素材會改素材清單，不能跟匯入同時跑）。畫面拿 /api/job 問進度。
"""

from __future__ import annotations

from http import HTTPStatus
from urllib.parse import parse_qs

from kuencut import claude_cli, footage, jobs, media, stock
from kuencut.jsonfile import FormatError
from kuencut.verify_export_api import ApiError, _project

KINDS = ("stock-find", "stock-pick")
FRIENDLY = (stock.StockError, footage.FootageError, media.MediaError, FormatError, claude_cli.ClaudeError)


def _job(folder) -> dict | None:
    job = jobs.current(str(folder))
    return job.to_json() if job and job.kind in KINDS else None


def _rows(raw) -> list[int] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw or not all(isinstance(r, int) and not isinstance(r, bool) for r in raw):
        raise ApiError("要找哪幾列的格式不對")
    return raw


def handle_get(app, path: str, query: str):
    if path != "/api/stock":
        return None
    q = {k: v[0] for k, v in parse_qs(query).items()}
    try:
        p = _project(app, q.get("path", ""))
        return HTTPStatus.OK, {**stock.state(p.path, getattr(app, "home", None)), "job": _job(p.path)}
    except ApiError as exc:
        return exc.status, {"error": str(exc)}
    except (stock.StockError, FormatError) as exc:
        return HTTPStatus.BAD_REQUEST, {"error": str(exc)}


def handle_post(app, path: str, body: dict):
    if not path.startswith("/api/stock/"):
        return None
    home = getattr(app, "home", None)
    try:
        if path == "/api/stock/keys":
            keys = body.get("keys")
            if not isinstance(keys, dict):
                raise ApiError("送來的金鑰格式不對")
            stock.save_keys(home, {k: v for k, v in keys.items() if k in stock.PROVIDERS})
            return HTTPStatus.OK, {"keys": stock.keys_status(home)}
        p = _project(app, str(body.get("path", "")))
        folder = p.path
        if path == "/api/stock/find":
            rows = _rows(body.get("rows"))
            query = body.get("query")
            if query is not None and not isinstance(query, str):
                raise ApiError("搜尋字的格式不對")
            more = bool(body.get("more"))
            runner = getattr(app, "claude_runner", None)
            job = jobs.start("stock-find", str(folder), lambda pr: stock.find(
                folder, rows, query=query, more=more, home=home, runner=runner, progress=pr), FRIENDLY)
            return HTTPStatus.ACCEPTED, {"job": job.to_json()}
        if path == "/api/stock/pick":
            row, cand = body.get("row"), str(body.get("candidate", ""))
            if not isinstance(row, int) or isinstance(row, bool) or not cand:
                raise ApiError("要挑哪一個的格式不對")
            job = jobs.start("stock-pick", str(folder), lambda pr: stock.pick(folder, row, cand, pr), FRIENDLY)
            return HTTPStatus.ACCEPTED, {"job": job.to_json()}
    except ApiError as exc:
        return exc.status, {"error": str(exc)}
    except stock.StockError as exc:
        return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
    except jobs.Busy as exc:
        return HTTPStatus.CONFLICT, {"error": str(exc)}
    return HTTPStatus.NOT_FOUND, {"error": "沒有這個功能"}
