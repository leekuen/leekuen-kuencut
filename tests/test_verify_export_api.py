"""畫面呼叫的驗證／輸出功能：背景驗證與進度、修正、輸出前提醒、輸出到 Resolve、只能打開輸出資料夾裡的東西。"""

import json
import shutil
import time
import urllib.parse
from pathlib import Path

import pytest
from test_server import call  # noqa: E402  共用同一個呼叫小工具

from kuencut import projects, server, verify_export_api
from kuencut.formats import edit_list as elf
from kuencut.verify import report
from kuencut.verify.report import Issue, Report, Review

SAMPLE = Path(elf.__file__).parent / "samples" / "edit_list.json"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    app = server.App(home=tmp_path / "home")
    (tmp_path / "home").mkdir()
    httpd, _url = server.start(app)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    proj = projects.create_project("測試片", str(tmp_path), app.home)
    yield app, base, proj
    httpd.shutdown()


def fake_run(issues):
    def run(project, name, progress=None, **_kw):
        progress("重新轉一次逐字稿")
        time.sleep(0.2)
        r = Report(edit_list=name, edit_list_hash=report.file_hash(Path(project) / name), media="", created="now",
                   duration=13.0, issues=issues, review=Review(summary="好"), notes=[])
        report.save_report(Path(project), r)
        return r
    return run


def wait_done(app, base, proj):
    for _ in range(50):
        st = call(base, "/api/verify?project=" + urllib.parse.quote(str(proj.path)), app.token)[1]
        if st["job"]["state"] != "running":
            return st
        time.sleep(0.1)
    raise AssertionError("驗證沒有結束")


def test_no_edit_list_shows_empty_and_cannot_start(svc):
    app, base, proj = svc
    st = call(base, "/api/verify?project=" + urllib.parse.quote(str(proj.path)), app.token)
    assert st == (200, {"has_edit_list": False, "job": {"state": "idle"}, "report": None})
    status, data = call(base, "/api/verify/start", app.token, {"project": str(proj.path)})
    assert status == 400 and "還沒有剪輯結果" in data["error"]


def test_unknown_project_is_refused(svc, tmp_path):
    app, base, _ = svc
    status, data = call(base, "/api/verify?project=" + urllib.parse.quote(str(tmp_path / "nope")), app.token)
    assert status == 400 and "找不到" in data["error"]


def test_real_project_not_in_list_is_refused(svc, tmp_path):
    # 資料夾真的是 kuencut 專案，但不在這台的專案清單上：一樣不讀不寫（跟 server.py 同一條規則）
    app, base, _ = svc
    (tmp_path / "elsewhere").mkdir()
    other = projects.create_project("別的片", str(tmp_path / "elsewhere"), tmp_path / "other-home")
    for path in ("/api/verify/start", "/api/resolve/export"):
        status, data = call(base, path, app.token, {"project": str(other.path)})
        assert status == 400 and "專案清單" in data["error"]
    assert not (other.path / "verify").exists() and not (other.path / "export").exists()


def test_verify_runs_in_background_and_moves_stage(svc, monkeypatch):
    app, base, proj = svc
    shutil.copy(SAMPLE, proj.path / "edit_list.json")
    monkeypatch.setattr(verify_export_api, "RUN", fake_run([]))
    status, st = call(base, "/api/verify/start", app.token, {"project": str(proj.path)})
    assert status == 200 and st["job"]["state"] == "running"
    st = wait_done(app, base, proj)
    assert st["job"]["state"] == "done" and st["report"]["review"]["summary"] == "好"
    assert st["report"]["stale"] is False
    assert projects.read_project(proj.path).stage == "verify"


def test_fix_then_reverify(svc, monkeypatch):
    app, base, proj = svc
    shutil.copy(SAMPLE, proj.path / "edit_list.json")
    issue = Issue(id="sub-sync:c3:1", kind="subtitle_sync", seconds=4.5, problem="晚", suggestion="提早",
                  fix={"clip": "c3", "subtitle": 1, "start": 120, "end": 210,
                       "previous": {"clip": "c3", "subtitle": 0, "end": 120}})
    monkeypatch.setattr(verify_export_api, "RUN", fake_run([issue]))
    call(base, "/api/verify/start", app.token, {"project": str(proj.path)})
    wait_done(app, base, proj)
    monkeypatch.setattr(verify_export_api, "RUN", fake_run([]))
    status, st = call(base, "/api/verify/fix", app.token, {"project": str(proj.path), "issue": "sub-sync:c3:1"})
    assert status == 200 and "提早 0.20 秒" in st["job"]["fixed"]
    st = wait_done(app, base, proj)
    assert st["report"]["issues"] == []
    el = elf.load(proj.path / "edit_list.json")
    assert (el.clips[2].subtitles[0].end, el.clips[2].subtitles[1].start) == (120, 120)


def test_reminder_and_resolve_export(svc, monkeypatch):
    app, base, proj = svc
    q = "?project=" + urllib.parse.quote(str(proj.path))
    shutil.copy(SAMPLE, proj.path / "edit_list.json")
    assert call(base, "/api/export/reminder" + q, app.token)[1]["state"] == "unverified"
    # 素材不在：白話說哪個檔找不到
    status, data = call(base, "/api/resolve/export", app.token, {"project": str(proj.path)})
    assert status == 400 and "footage/A001.mp4" in data["error"]


def test_open_only_inside_export_folder(svc, monkeypatch):
    app, base, proj = svc
    opened = []
    monkeypatch.setattr(verify_export_api, "OPEN", opened.append)
    out = proj.path / "export" / "resolve" / "x"
    out.mkdir(parents=True)
    assert call(base, "/api/open", app.token, {"project": str(proj.path), "path": str(out)})[0] == 200
    assert opened == [str(out.resolve())]
    inside_project = str(proj.path / "kuencut-project.json")
    status, data = call(base, "/api/open", app.token, {"project": str(proj.path), "path": inside_project})
    assert status == 400 and "只能打開" in data["error"]
    status, _ = call(base, "/api/open", app.token, {"project": str(proj.path), "path": str(out / ".." / ".." / "..")})
    assert status == 400


def test_requires_token(svc):
    _app, base, proj = svc
    assert call(base, "/api/verify?project=" + urllib.parse.quote(str(proj.path)), None)[0] == 403
    assert call(base, "/api/resolve/export", "wrong", {"project": str(proj.path)})[0] == 403


def test_json_roundtrip_of_report(tmp_path):
    shutil.copy(SAMPLE, tmp_path / "edit_list.json")
    r = Report(edit_list="edit_list.json", edit_list_hash=report.file_hash(tmp_path / "edit_list.json"), media="",
               created="x", duration=1.0, issues=[Issue("a", "k", 1.0, "p", "s")], review=Review(), notes=["n"])
    report.save_report(tmp_path, r)
    assert report.load_report(tmp_path, "edit_list.json") == r
    assert json.loads((tmp_path / "verify" / "edit_list.json").read_text(encoding="utf-8"))["format"] == "kuencut.verify_report"


def test_reminder_when_part_was_not_verified(tmp_path):
    from kuencut.verify import engine

    shutil.copy(SAMPLE, tmp_path / "edit_list.json")
    r = Report(edit_list="edit_list.json", edit_list_hash=report.file_hash(tmp_path / "edit_list.json"), media="",
               created="x", duration=1.0, issues=[], review=Review(), notes=["字幕沒有對過：轉逐字稿失敗（…）"])
    report.save_report(tmp_path, r)
    rem = engine.export_reminder(tmp_path)
    assert rem["remind"] and "1 項沒驗到" in rem["message"] and "字幕沒有對過" in rem["message"]


def test_stage_write_retries_when_windows_has_the_file_open(svc, monkeypatch):
    # 畫面輪詢時正在讀專案檔，Windows 會拒絕換檔（WinError 5）：要重試，不能讓進度停在前一步
    app, base, proj = svc
    shutil.copy(SAMPLE, proj.path / "edit_list.json")
    monkeypatch.setattr(verify_export_api, "RUN", fake_run([]))
    real, fails = projects.write_project, [2]

    def flaky(p):
        if fails[0]:
            fails[0] -= 1
            raise PermissionError(5, "存取被拒")
        real(p)

    monkeypatch.setattr(projects, "write_project", flaky)
    call(base, "/api/verify/start", app.token, {"project": str(proj.path)})
    st = wait_done(app, base, proj)
    assert st["job"]["state"] == "done" and fails[0] == 0
    assert projects.read_project(proj.path).stage == "verify"
