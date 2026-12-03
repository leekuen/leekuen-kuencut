"""多版本與輸出 mp4（LK-06）：用 test_pipeline 的小素材剪好一版，再產生 A／B／C 三個版本。

轉逐字稿、Claude 都用假的。驗證用真的 LK-05 引擎（只把轉逐字稿換成空的），確認每一版各自驗證（W1）、
剪輯頁那份剪輯清單完全不動（W2）、B 換了開場、C 比較長、輸出的 mp4 是 1080×1920。
"""

import time
import urllib.parse

import pytest
from test_pipeline import env  # noqa: F401  共用同一份小素材
from test_server import call

from kuencut import claude_cli, cutting, footage, jobs, media, projects, server, versions, versions_api
from kuencut.formats import edit_list
from kuencut.verify import engine, report, rules


def advice(**over):
    base = {"hook_row": 3, "hook_reason": "結尾很有記憶點", "suits_a": "平常發", "suits_b": "要搶眼",
            "suits_c": "要慢慢講"}
    return {**base, **over}


def real_verify(folder, name, progress=None):
    return engine.run_verification(folder, name, transcriber=lambda wav, prompt: [],
                                   asker=lambda prompt, **kw: "整體不錯", progress=progress)


def cut_ready(env):  # noqa: F811
    home, shoot, proj = env
    footage.import_files(proj, [str(shoot)])
    st = footage.state(proj)
    broll = next(i for i in st["items"] if i["kind"] == "broll")
    footage.set_row(proj, broll["id"], 2)
    cutting.build(proj, home=home, render_preview=False)
    return home, proj


def narr_rows(el):
    return [c.script_row for c in sorted(el.clips, key=lambda c: c.timeline_in) if c.track == "narration"]


def test_three_versions_each_verified_and_cut_untouched(env):  # noqa: F811
    home, proj = cut_ready(env)
    base = proj / edit_list.FILENAME
    cut_file = proj / cutting.CUT_FILE
    before = (base.read_bytes(), base.stat().st_mtime_ns, cut_file.read_bytes())
    asked = []

    def asker(prompt, **kw):
        asked.append(prompt)
        return advice()

    seen = []
    res = versions.generate(proj, lambda m, f: seen.append(f), home, asker=asker, verify=real_verify)
    assert [v["id"] for v in res["versions"]] == ["A", "B", "C"]
    assert seen == sorted(seen) and seen[-1] == 1.0
    assert "第 1 列：大家好" in asked[0]

    # W2：剪輯頁那份一個位元都沒變
    assert (base.read_bytes(), base.stat().st_mtime_ns, cut_file.read_bytes()) == before

    a = edit_list.load(proj / versions.edit_list_name("A"))
    b = edit_list.load(proj / versions.edit_list_name("B"))
    c = edit_list.load(proj / versions.edit_list_name("C"))
    assert (proj / versions.edit_list_name("A")).read_bytes() == before[0]  # A＝剪輯頁那一版
    assert narr_rows(a)[0] == 1 and narr_rows(b)[0] == 3  # B 開場換成第 3 列
    dur = {v["id"]: v["duration"] for v in res["versions"]}
    assert dur["C"] > dur["A"]  # C 留著第 2 列中間 0.8 秒的停頓與換氣
    assert dur["B"] <= dur["A"]
    meta = versions.load_meta(proj)
    b_meta = next(v for v in meta.versions if v.id == "B")
    assert "第 3 列" in b_meta.diffs[0] and "結尾很有記憶點" in b_meta.diffs[0]
    assert b_meta.suits == "要搶眼"
    assert next(v for v in meta.versions if v.id == "C").style == "box"
    # B-roll 跟著那一句走（B 換了順序也一樣）
    for el in (a, b, c):
        br = next(x for x in el.clips if x.track == "broll")
        row2 = min(x.timeline_in for x in el.clips if x.track == "narration" and x.script_row == 2)
        assert br.script_row == 2 and br.timeline_in == row2

    # 預覽各一支，長度對得上
    for v in meta.versions:
        probe = media.probe(proj / v.preview)
        assert (probe.width, probe.height) == (720, 1280)
        assert probe.duration == pytest.approx(v.duration, abs=0.1)

    # W1：三份驗證結果各自對應自己的剪輯清單，內容不同
    reports = {vid: report.load_report(proj, versions.edit_list_name(vid)) for vid in "ABC"}
    for vid, r in reports.items():
        assert r.edit_list == versions.edit_list_name(vid)
        assert r.edit_list_hash == report.file_hash(proj / r.edit_list)
        assert r.duration == pytest.approx(dur[vid], abs=0.05)
    assert any(i.kind == rules.ORDER for i in reports["B"].issues)
    assert not any(i.kind == rules.ORDER for i in reports["A"].issues)
    assert report.load_report(proj, edit_list.FILENAME) is None  # 剪輯頁那份的驗證結果沒被寫到

    st = versions.status(proj)
    assert not st["meta"]["stale"] and all(v["preview_ok"] and v["report"] for v in st["versions"])

    # 輸出 mp4：1080×1920、長度對得上；再輸出一次不覆蓋
    out = versions.export_mp4(proj, "B", "測試片")
    probe = media.probe(out["file"])
    assert (probe.width, probe.height) == (1080, 1920)
    assert probe.duration == pytest.approx(dur["B"], abs=0.1)
    assert out["label"].startswith("export/mp4/測試片_B版_")
    out2 = versions.export_mp4(proj, "B", "測試片")
    assert out2["file"] != out["file"]

    # 同樣的腳本再產生一次不重問 Claude
    versions.generate(proj, None, home, asker=asker, verify=lambda *a, **k: None, render_previews=False)
    assert len(asked) == 1

    # 剪輯頁改過 → 版本標成舊的
    cutting.update_choices(proj, {"skip_rows": [3]}, home)
    cutting.build(proj, home=home, render_preview=False)
    assert versions.status(proj)["meta"]["stale"]


def test_without_claude_b_keeps_opening(env):  # noqa: F811
    home, proj = cut_ready(env)

    def broken(prompt, **kw):
        raise claude_cli.ClaudeError(claude_cli.Status(claude_cli.NOT_LOGGED_IN, "還沒登入", "去登入"))

    versions.generate(proj, None, home, asker=broken, verify=lambda *a, **k: None, render_previews=False)
    meta = versions.load_meta(proj)
    assert "還沒登入" in meta.claude_error
    b = edit_list.load(proj / versions.edit_list_name("B"))
    assert narr_rows(b)[0] == 1
    assert "開場沒有換" in next(v for v in meta.versions if v.id == "B").diffs[0]
    assert next(v for v in meta.versions if v.id == "A").suits == versions.DEFAULT_SUITS["A"]


def test_claude_picking_first_or_unknown_row_is_ignored(env):  # noqa: F811
    home, proj = cut_ready(env)
    versions.generate(proj, None, home, asker=lambda p, **k: advice(hook_row=1), verify=lambda *a, **k: None,
                      render_previews=False)
    assert narr_rows(edit_list.load(proj / versions.edit_list_name("B")))[0] == 1
    assert "不在這支片裡" in versions.load_meta(proj).claude_error


def test_generate_needs_a_cut(tmp_path):
    with pytest.raises(versions.VersionError, match="開始剪輯"):
        versions.generate(tmp_path)


# ── 畫面呼叫的 API ──


@pytest.fixture
def svc(tmp_path, monkeypatch):
    app = server.App(home=tmp_path / "home")
    (tmp_path / "home").mkdir()
    httpd, _url = server.start(app)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    proj = projects.create_project("測試片", str(tmp_path), app.home)
    opened = []
    monkeypatch.setattr(versions_api, "OPEN", opened.append)
    yield app, base, proj, opened
    httpd.shutdown()


def wait_job(base, token, job_id):
    for _ in range(100):
        j = call(base, "/api/job?id=" + job_id, token)[1]["job"]
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("工作沒有結束")


def q(proj):
    return urllib.parse.quote(str(proj.path))


def test_api_build_verify_export(svc, monkeypatch):
    app, base, proj, opened = svc
    calls = []

    def fake_generate(folder, pr, home):
        calls.append(("gen", folder))
        pr("做 A 版的預覽影片", 0.5)
        return {"versions": []}

    def fake_export(folder, vid, title, pr):
        calls.append(("mp4", vid, title))
        out = folder / "export" / "mp4"
        out.mkdir(parents=True, exist_ok=True)
        return {"version": vid, "file": str(out / "x.mp4"), "folder": str(out), "label": "export/mp4/x.mp4"}

    monkeypatch.setattr(versions_api, "GENERATE", fake_generate)
    monkeypatch.setattr(versions_api, "EXPORT", fake_export)
    monkeypatch.setattr(versions_api, "VERIFY_ONE", lambda folder, vid, pr: calls.append(("verify", vid)) or {})

    st = call(base, "/api/versions?project=" + q(proj), app.token)[1]
    assert st["meta"] is None and not st["has_edit_list"]

    code, data = call(base, "/api/versions/build", app.token, {"project": str(proj.path)})
    assert code == 200 and wait_job(base, app.token, data["job"]["id"])["state"] == "done"
    assert calls[0] == ("gen", proj.path)

    code, data = call(base, "/api/versions/verify", app.token, {"project": str(proj.path), "version": "c"})
    assert code == 200 and wait_job(base, app.token, data["job"]["id"])["state"] == "done"
    assert ("verify", "C") in calls

    code, data = call(base, "/api/versions/mp4", app.token, {"project": str(proj.path), "version": "B"})
    j = wait_job(base, app.token, data["job"]["id"])
    assert j["state"] == "done" and j["result"]["label"] == "export/mp4/x.mp4"
    assert ("mp4", "B", "測試片") in calls
    assert opened == [str(proj.path / "export" / "mp4")]  # 輸出完打開資料夾
    assert projects.read_project(proj.path).stage == "export"

    # 沒有這個版本、打開輸出資料夾以外的東西 → 擋下
    assert call(base, "/api/versions/mp4", app.token, {"project": str(proj.path), "version": "Z"})[0] == 400
    code, data = call(base, "/api/versions/open", app.token, {"project": str(proj.path), "path": str(proj.path)})
    assert code == 400 and "輸出資料夾" in data["error"]
    code, _ = call(base, "/api/versions/open", app.token,
                   {"project": str(proj.path), "path": str(proj.path / "export" / "mp4")})
    assert code == 200


def test_api_rejects_when_busy_and_unknown_project(svc, monkeypatch):
    app, base, proj, _ = svc
    gate = []
    job = jobs.start("cut", str(proj.path), lambda pr: gate.append(1) or time.sleep(0.5) or {})
    st = call(base, "/api/versions?project=" + q(proj), app.token)[1]
    assert st["busy_other"] == "剪輯" and st["job"] is None
    code, data = call(base, "/api/versions/build", app.token, {"project": str(proj.path)})
    assert code == 409
    wait_job(base, app.token, job.id)
    code, data = call(base, "/api/versions/build", app.token, {"project": "C:/不存在"})
    assert code == 400 and "找不到這個專案" in data["error"]


def test_api_reminder_per_version(svc):
    app, base, proj, _ = svc
    code, data = call(base, "/api/versions/reminder?project=" + q(proj) + "&version=A", app.token)
    assert code == 200 and data["state"] == "unverified"


def test_refresh_preview_after_fix(env):  # noqa: F811
    home, proj = cut_ready(env)
    versions.generate(proj, None, home, asker=lambda p, **k: advice(), verify=lambda *a, **k: None,
                      render_previews=False)
    assert not (proj / versions.preview_name("C")).exists()
    versions.refresh_preview(proj, "C")
    assert media.probe(str(proj / versions.preview_name("C"))).width == 720
    st = versions.status(proj)
    assert next(v for v in st["versions"] if v["id"] == "C")["preview_ok"]


def test_api_fix_rerenders_then_reverifies(svc, monkeypatch):
    app, base, proj, _ = svc
    calls = []
    monkeypatch.setattr(versions_api.fixes, "apply_fix", lambda folder, name, issue: calls.append(("fix", name, issue))
                        or "「大家好」提早 0.30 秒")
    monkeypatch.setattr(versions_api, "REFRESH", lambda folder, vid, pr: calls.append(("refresh", vid)))
    monkeypatch.setattr(versions_api, "VERIFY_ONE", lambda folder, vid, pr: calls.append(("verify", vid)) or {})
    code, data = call(base, "/api/versions/fix", app.token, {"project": str(proj.path), "version": "B", "issue": "s1"})
    assert code == 200 and data["fixed"] == "「大家好」提早 0.30 秒"
    j = wait_job(base, app.token, data["job"]["id"])
    assert j["state"] == "done" and j["result"]["fixed"] == "「大家好」提早 0.30 秒"
    assert calls == [("fix", versions.edit_list_name("B"), "s1"), ("refresh", "B"), ("verify", "B")]


def test_api_reminder_warns_when_versions_are_old(svc, monkeypatch):
    app, base, proj, _ = svc
    monkeypatch.setattr(versions_api.versions, "load_meta", lambda folder: object())
    monkeypatch.setattr(versions_api.versions, "is_stale", lambda folder, meta: True)
    code, data = call(base, "/api/versions/reminder?project=" + q(proj) + "&version=B", app.token)
    assert code == 200 and data["remind"] and data["state"] == "versions_stale"
    assert data["message"].startswith("「剪輯」頁在產生這些版本之後又改過")
