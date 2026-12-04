"""專案頁步驟條的打勾（LK-08）：看每一步的實際狀態，讀不出來就當作還沒做完。"""

from datetime import date

import pytest

from kuencut import cutting, footage, progress, projects, script_room
from kuencut.formats import script_sheet


@pytest.fixture
def proj(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    parent = tmp_path / "videos"
    parent.mkdir()
    return projects.create_project("測試片", str(parent), home, today=date(2026, 12, 4)).path


def finalize_sheet(folder):
    rows = [script_sheet.ScriptRow(1, "開場", "大家好", "narration", "對鏡頭", 2, "")]
    script_sheet.save(script_sheet.ScriptSheet("測試片", rows), folder / script_sheet.FILENAME)


def test_new_project_has_nothing_done(proj):
    assert progress.steps(proj) == {
        "script": False, "footage": False, "cut": False, "verify": False, "versions": False, "has_footage": False,
    }


def test_script_done_only_while_unchanged_since_final(proj):
    finalize_sheet(proj)
    assert progress.steps(proj)["script"] is True
    rows = script_room.state(proj)["rows"]
    rows[0]["line"] = "大家好，我是阿堃"
    script_room.save_rows(proj, rows)
    assert progress.steps(proj)["script"] is False  # 定稿後改過：綠勾拿掉


def fake_footage(missing, mismatch=0, items=1, rows=1):
    return lambda folder: {
        "items": [{"id": i} for i in range(items)], "has_sheet": True, "rows": [{"row": r} for r in range(rows)],
        "counts": {"missing": missing, "mismatch": mismatch},
    }


def test_footage_done_means_nothing_missing(proj, monkeypatch):
    monkeypatch.setattr(footage, "state", fake_footage(missing=2))
    s = progress.steps(proj)
    assert s["footage"] is False and s["has_footage"] is True  # 只放了一部分：不打勾，但剪輯頁可以開始
    monkeypatch.setattr(footage, "state", fake_footage(missing=0, mismatch=3))
    assert progress.steps(proj)["footage"] is True  # 對不太上不擋，只看還缺幾列
    monkeypatch.setattr(footage, "state", fake_footage(missing=0, items=0))
    assert progress.steps(proj)["footage"] is False  # 還沒放素材


def test_cut_and_versions(proj, monkeypatch):
    monkeypatch.setattr(cutting, "load_cut", lambda folder: {"result": {"preview": "x.mp4"}})
    assert progress.steps(proj)["cut"] is True
    p = projects.read_project(proj)
    p.stage = "export"
    projects.write_project(p)
    assert progress.steps(proj)["versions"] is True


def test_broken_step_counts_as_not_done(proj, monkeypatch):
    finalize_sheet(proj)

    def boom(folder):
        raise ValueError("壞掉的檔案")

    monkeypatch.setattr(footage, "state", boom)
    monkeypatch.setattr(cutting, "load_cut", boom)
    s = progress.steps(proj)
    assert s["script"] is True  # 其他步驟照常
    assert s["footage"] is False and s["has_footage"] is False and s["cut"] is False
