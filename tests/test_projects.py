"""專案資料夾：新增、重開還在、帶到別台電腦能開、資料夾不見時不當掉。"""

import shutil
from datetime import date

import pytest

from kuencut import projects
from kuencut.projects import ProjectError


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def parent(tmp_path):
    p = tmp_path / "videos"
    p.mkdir()
    return p


def test_empty_list(home):
    assert projects.list_projects(home) == []


def test_create_then_list_survives_restart(home, parent):
    p = projects.create_project("早晨 Vlog", str(parent), home, today=date(2026, 12, 3))
    assert p.path == parent / "早晨 Vlog"
    assert (p.path / projects.PROJECT_FILE).exists()
    # 「關掉再打開」＝重新從磁碟讀
    listed = projects.list_projects(home)
    assert listed == [
        {
            "path": str(p.path),
            "title": "早晨 Vlog",
            "created": "2026-12-03",
            "stage": "script",
            "stage_label": "腳本",
            "status": "ok",
            "script_final": False,
        }
    ]


def test_create_twice_is_refused(home, parent):
    projects.create_project("A", str(parent), home)
    with pytest.raises(ProjectError, match="同名的專案"):
        projects.create_project("A", str(parent), home)
    assert len(projects.list_projects(home)) == 1


def test_create_into_nonempty_folder_refused(home, parent):
    (parent / "B").mkdir()
    (parent / "B" / "x.txt").write_text("x")
    with pytest.raises(ProjectError, match="裡面有東西"):
        projects.create_project("B", str(parent), home)


@pytest.mark.parametrize(
    "title,parent_kind,expect",
    [("", "ok", "請輸入片名"), ("  ", "ok", "請輸入片名"), ("x", "empty", "請選擇"),
     ("x", "relative", "完整的資料夾路徑"), ("x", "missing", "找不到"), ("???", "ok", "至少要有一個")],
)
def test_create_validation(home, parent, title, parent_kind, expect):
    where = {"ok": str(parent), "empty": "", "relative": "videos", "missing": str(parent / "nope")}[parent_kind]
    with pytest.raises(ProjectError, match=expect):
        projects.create_project(title, where, home)


def test_folder_name_sanitized():
    assert projects.folder_name_for('a/b:c*?"<>|.') == "abc"
    assert projects.folder_name_for("con") == "con_"


def test_moved_folder_opens_on_another_machine(home, parent, tmp_path):
    p = projects.create_project("搬家", str(parent), home)
    moved = tmp_path / "other-pc" / "搬家"
    shutil.copytree(p.path, moved)
    other_home = tmp_path / "other-home"
    other_home.mkdir()
    opened = projects.open_project(str(moved), other_home)
    assert opened.title == "搬家"
    assert [x["path"] for x in projects.list_projects(other_home)] == [str(moved)]


def test_open_is_idempotent(home, parent):
    p = projects.create_project("C", str(parent), home)
    projects.open_project(str(p.path), home)
    projects.open_project(str(p.path) + "\\" if "\\" in str(p.path) else str(p.path), home)
    assert len(projects.list_projects(home)) == 1


def test_open_non_project_refused(home, parent):
    with pytest.raises(ProjectError, match="不是 kuencut 專案"):
        projects.open_project(str(parent), home)


def test_missing_and_broken_folders_listed_not_crash(home, parent):
    a = projects.create_project("A", str(parent), home)
    b = projects.create_project("B", str(parent), home)
    shutil.rmtree(a.path)
    (b.path / projects.PROJECT_FILE).write_text("garbage", encoding="utf-8")
    status = {x["title"]: x["status"] for x in projects.list_projects(home)}
    assert status == {"A": "missing", "B": "broken"}


def test_forget_keeps_folder(home, parent):
    p = projects.create_project("D", str(parent), home)
    projects.forget_project(str(p.path), home)
    assert projects.list_projects(home) == []
    assert p.path.exists()


def test_corrupt_list_file_does_not_block_start(home):
    (home / projects.LIST_FILE).write_text("{broken", encoding="utf-8")
    assert projects.list_projects(home) == []
    assert (home / (projects.LIST_FILE + ".broken")).exists()
