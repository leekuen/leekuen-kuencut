"""專案：一支影片 = 一個專案 = 電腦上一個資料夾。

- 專案的設定與進度存在那個資料夾裡的 `kuencut-project.json`，資料夾帶到別台電腦也能開。
- 程式另外記一份「最近開過的專案」清單（只存資料夾位置），放在本機的 kuencut 設定資料夾。
  從清單移除只是不再列出，不會動到資料夾本身。
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from kuencut import jsonfile
from kuencut.jsonfile import FormatError

PROJECT_FILE = "kuencut-project.json"
SCRIPT_SHEET_FILE = "script_sheet.json"  # 與 formats.script_sheet.FILENAME 相同
PROJECT_FORMAT = "kuencut.project"
LIST_FILE = "projects.json"
LIST_FORMAT = "kuencut.project_list"
VERSION = 1

# 做到哪一步（依序）。之後的票做完某一步時把 stage 往後推。
STAGES = ("script", "footage", "edit", "verify", "export")
STAGE_LABELS = {"script": "腳本", "footage": "素材", "edit": "剪輯", "verify": "驗證", "export": "輸出"}

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

_lock = threading.Lock()


class ProjectError(Exception):
    """給使用者看的白話錯誤。"""


def app_home() -> Path:
    """kuencut 自己的設定資料夾。可用環境變數 KUENCUT_HOME 覆寫。"""
    env = os.environ.get("KUENCUT_HOME")
    if env:
        home = Path(env)
    elif os.environ.get("APPDATA"):
        home = Path(os.environ["APPDATA"]) / "kuencut"
    else:
        home = Path.home() / ".kuencut"
    home.mkdir(parents=True, exist_ok=True)
    return home


def folder_name_for(title: str) -> str:
    name = _BAD_CHARS.sub("", title).strip().rstrip(". ")
    if not name:
        raise ProjectError("片名裡至少要有一個可以當資料夾名稱的字")
    if name.split(".")[0].upper() in _RESERVED:
        name = f"{name}_"
    return name[:80]


@dataclass
class Project:
    path: Path
    title: str
    created: str
    stage: str

    def to_json(self) -> dict:
        return {
            "path": str(self.path),
            "title": self.title,
            "created": self.created,
            "stage": self.stage,
            "stage_label": STAGE_LABELS[self.stage],
            "status": "ok",
            # 腳本已定稿＝專案資料夾裡有定稿的腳本表（LK-02 按「定稿」才會寫這份）
            "script_final": (self.path / SCRIPT_SHEET_FILE).exists(),
        }


def read_project(folder: Path) -> Project:
    data = jsonfile.read_json(Path(folder) / PROJECT_FILE)
    keys = ("format", "version", "title", "created", "stage")
    if not isinstance(data, dict) or any(k not in data for k in keys) or data["format"] != PROJECT_FORMAT:
        raise FormatError("專案檔內容不對")
    if data["version"] != VERSION or data["stage"] not in STAGES:
        raise FormatError("專案檔的版本或進度看不懂")
    return Project(path=Path(folder), title=str(data["title"]), created=str(data["created"]), stage=data["stage"])


def write_project(p: Project) -> None:
    jsonfile.write_json(
        p.path / PROJECT_FILE,
        {"format": PROJECT_FORMAT, "version": VERSION, "title": p.title, "created": p.created, "stage": p.stage},
    )


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _list_path(home: Path | None) -> Path:
    return (home or app_home()) / LIST_FILE


def _read_list(home: Path | None) -> list[str]:
    path = _list_path(home)
    if not path.exists():
        return []
    try:
        data = jsonfile.read_json(path)
        return [str(p) for p in data["projects"]]
    except (FormatError, KeyError, TypeError):
        # 清單壞掉不能讓整個程式打不開：先留一份壞檔備查，當作空清單
        path.replace(path.with_name(LIST_FILE + ".broken"))
        return []


def _write_list(paths: list[str], home: Path | None) -> None:
    jsonfile.write_json(_list_path(home), {"format": LIST_FORMAT, "version": VERSION, "projects": paths})


def _remember(folder: Path, home: Path | None) -> None:
    with _lock:
        paths = _read_list(home)
        if _key(folder) not in {_key(p) for p in paths}:
            paths.insert(0, str(folder))
            _write_list(paths, home)


def list_projects(home: Path | None = None) -> list[dict]:
    """清單上的每個專案；資料夾不見或壞掉的也列出來，標上狀態。"""
    out = []
    for p in _read_list(home):
        folder = Path(p)
        if not (folder / PROJECT_FILE).exists():
            out.append({"path": p, "title": folder.name, "status": "missing"})
            continue
        try:
            out.append(read_project(folder).to_json())
        except FormatError:
            out.append({"path": p, "title": folder.name, "status": "broken"})
    return out


def create_project(title: str, parent: str, home: Path | None = None, today: date | None = None) -> Project:
    title = (title or "").strip()
    if not title:
        raise ProjectError("請輸入片名")
    if not parent or not parent.strip():
        raise ProjectError("請選擇存放的資料夾")
    parent_dir = Path(parent.strip())
    if not parent_dir.is_absolute():
        raise ProjectError("存放位置要是完整的資料夾路徑，例如 D:\\影片")
    if not parent_dir.is_dir():
        raise ProjectError(f"找不到這個資料夾：{parent_dir}")
    folder = parent_dir / folder_name_for(title)
    if (folder / PROJECT_FILE).exists():
        raise ProjectError(f"這裡已經有一個同名的專案：{folder}。要用它請按「打開既有專案」")
    if folder.exists() and any(folder.iterdir()):
        raise ProjectError(f"這裡已經有一個同名的資料夾，而且裡面有東西：{folder}。請換一個片名或位置")
    try:
        folder.mkdir(exist_ok=True)
    except OSError as exc:
        raise ProjectError(f"沒辦法在這裡建立資料夾：{folder}（{exc.strerror or exc}）") from None
    project = Project(path=folder, title=title, created=(today or date.today()).isoformat(), stage="script")
    write_project(project)
    _remember(folder, home)
    return project


def open_project(path: str, home: Path | None = None) -> Project:
    if not path or not path.strip():
        raise ProjectError("請選擇專案資料夾")
    folder = Path(path.strip())
    if not folder.is_dir():
        raise ProjectError(f"找不到這個資料夾：{folder}")
    if not (folder / PROJECT_FILE).exists():
        raise ProjectError("這個資料夾不是 kuencut 專案")
    try:
        project = read_project(folder)
    except FormatError:
        raise ProjectError("這個專案的設定檔壞掉了，打不開") from None
    _remember(folder, home)
    return project


def forget_project(path: str, home: Path | None = None) -> None:
    """從清單移除（不刪資料夾）。"""
    with _lock:
        paths = _read_list(home)
        kept = [p for p in paths if _key(p) != _key(path)]
        if len(kept) != len(paths):
            _write_list(kept, home)
