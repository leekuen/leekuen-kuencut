"""背景工作：匯入素材、轉逐字稿、剪輯都很久，放到背景跑，畫面每半秒問一次進度（視窗不會看起來當住）。

一個專案同時只跑一件工作（避免兩件同時改同一份素材清單）。
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Job:
    id: str
    kind: str  # import｜transcribe｜cut
    project: str
    label: str = "準備中"
    progress: float = 0.0
    state: str = "running"  # running｜done｜error
    error: str = ""
    result: dict | None = None
    started: float = field(default_factory=time.time)

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "progress": round(self.progress, 3),
                "state": self.state, "error": self.error, "result": self.result,
                "elapsed": round(time.time() - self.started)}


class Busy(Exception):
    pass


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def _key(project: str) -> str:
    return os.path.normcase(os.path.abspath(project))


def current(project: str) -> Job | None:
    """這個專案最近一件工作（跑完的也留著，畫面才看得到結果）。"""
    with _lock:
        mine = [j for j in _jobs.values() if _key(j.project) == _key(project)]
    return max(mine, key=lambda j: j.started) if mine else None


def get(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id)


def start(kind: str, project: str, work: Callable[[Callable[[str, float], None]], dict | None],
          friendly_errors: tuple[type[Exception], ...] = ()) -> Job:
    with _lock:
        for j in _jobs.values():
            if _key(j.project) == _key(project) and j.state == "running":
                raise Busy("這個專案正在處理另一件事，等它做完再試")
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, project=project)
        _jobs[job.id] = job

    def progress(label: str, frac: float) -> None:
        job.label = label
        job.progress = max(job.progress, min(1.0, frac))

    def run() -> None:
        try:
            job.result = work(progress) or {}
            job.progress = 1.0
            job.state = "done"
        except friendly_errors as exc:
            job.error = str(exc)
            job.state = "error"
        except Exception as exc:  # noqa: BLE001  背景工作的錯一定要回報給畫面，不能默默消失
            logging.exception("job %s failed", kind)
            job.error = f"處理到一半出錯了：{exc}"
            job.state = "error"

    threading.Thread(target=run, name=f"kuencut-{kind}", daemon=True).start()
    return job
