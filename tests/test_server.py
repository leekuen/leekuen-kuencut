"""本機服務：只認帶通行碼的請求，畫面拿得到資料，錯誤回白話。"""

import json
import subprocess
import urllib.error
import urllib.parse
import urllib.request

import pytest

from kuencut import server


class FakeRunner:
    def __init__(self, stdout):
        self.stdout = stdout

    def __call__(self, args, **kwargs):
        return subprocess.CompletedProcess(args, 0, self.stdout, "")


@pytest.fixture
def svc(tmp_path, monkeypatch):
    exe = tmp_path / "claude.exe"
    exe.write_text("")
    monkeypatch.setenv("KUENCUT_CLAUDE_BIN", str(exe))
    home = tmp_path / "home"
    home.mkdir()
    app = server.App(home=home, claude_runner=FakeRunner(json.dumps({"authMethod": "claude.ai"})))
    httpd, url = server.start(app)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield app, base, url, tmp_path
    httpd.shutdown()


def call(base, path, token, body=None, host=None):
    req = urllib.request.Request(base + path, method="POST" if body is not None else "GET")
    if token:
        req.add_header("X-Kuencut-Token", token)
    if host:
        req.add_header("Host", host)
    data = json.dumps(body).encode() if body is not None else None
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_url_carries_token_in_fragment(svc):
    app, base, url, _ = svc
    assert url.startswith(base) and url.endswith("#token=" + app.token)


def test_port_in_use_is_not_shared(svc):
    _, base, _, _ = svc
    port = int(base.rsplit(":", 1)[1])
    with pytest.raises(OSError):
        server.start(server.App(), port=port)


def test_api_requires_token(svc):
    _, base, _, _ = svc
    assert call(base, "/api/projects", None)[0] == 403
    assert call(base, "/api/projects", "wrong")[0] == 403


def test_api_rejects_foreign_host(svc):
    app, base, _, _ = svc
    assert call(base, "/api/projects", app.token, host="evil.example")[0] == 403


def test_index_served(svc):
    _, base, _, _ = svc
    with urllib.request.urlopen(base + "/", timeout=5) as resp:
        assert resp.status == 200
        assert "kuencut" in resp.read().decode("utf-8")


def test_static_path_traversal_blocked(svc):
    _, base, _, _ = svc
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(base + "/../server.py", timeout=5)
    assert ei.value.code == 404


def test_project_flow(svc):
    app, base, _, tmp = svc
    parent = tmp / "videos"
    parent.mkdir()
    assert call(base, "/api/projects", app.token) == (200, {"projects": []})
    status, data = call(base, "/api/projects", app.token, {"title": "第一支", "parent": str(parent)})
    assert status == 201 and data["project"]["stage_label"] == "腳本"
    status, data = call(base, "/api/projects", app.token, {"title": "第一支", "parent": str(parent)})
    assert status == 400 and "同名" in data["error"]
    assert len(call(base, "/api/projects", app.token)[1]["projects"]) == 1
    path = str(parent / "第一支")
    assert call(base, "/api/projects/forget", app.token, {"path": path})[0] == 200
    assert call(base, "/api/projects/open", app.token, {"path": path})[0] == 200


def test_claude_status_and_ask(svc):
    app, base, _, _ = svc
    assert call(base, "/api/claude/status", app.token)[1]["state"] == "connected"
    app.claude_runner = FakeRunner(json.dumps({"is_error": False, "result": "收到囉"}))
    assert call(base, "/api/claude/ask", app.token, {"message": "嗨"}) == (200, {"reply": "收到囉"})
    assert call(base, "/api/claude/ask", app.token, {"message": "  "})[0] == 400


def test_claude_ask_not_logged_in_returns_status(svc):
    app, base, _, _ = svc
    app.claude_runner = FakeRunner(json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}))
    status, data = call(base, "/api/claude/ask", app.token, {"message": "嗨"})
    assert status == 502 and data["claude"]["state"] == "not_logged_in"


def test_bad_body(svc):
    app, base, _, _ = svc
    req = urllib.request.Request(base + "/api/projects", data=b"[1,2]", method="POST")
    req.add_header("X-Kuencut-Token", app.token)
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req, timeout=5)
    assert ei.value.code == 400


# ── 素材與剪輯（LK-03／LK-04） ──


def make_project(base, url, tmp_path):
    token = url.split("token=")[1]
    parent = tmp_path / "videos"
    parent.mkdir(exist_ok=True)
    status, data = call(base, "/api/projects", token, {"title": "測試片", "parent": str(parent)})
    assert status == 201
    return token, data["project"]["path"]


def test_footage_only_for_projects_on_the_list(svc):
    app, base, url, tmp_path = svc
    token, path = make_project(base, url, tmp_path)
    status, data = call(base, "/api/footage?path=" + urllib.parse.quote(path), token)
    assert status == 200 and data["items"] == [] and data["has_sheet"] is False
    status, data = call(base, "/api/footage?path=" + urllib.parse.quote(str(tmp_path)), token)
    assert status == 400 and "找不到這個專案" in data["error"]
    status, _ = call(base, "/api/footage?path=" + urllib.parse.quote(path), None)
    assert status == 403


def test_import_needs_files(svc):
    app, base, url, tmp_path = svc
    token, path = make_project(base, url, tmp_path)
    status, data = call(base, "/api/footage/import", token, {"path": path, "files": []})
    assert status == 400


def get_raw(base, path, headers=None):
    req = urllib.request.Request(base + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers


def test_media_serves_only_preview_and_working_files(svc):
    app, base, url, tmp_path = svc
    token, path = make_project(base, url, tmp_path)
    from pathlib import Path

    (Path(path) / "cut").mkdir()
    (Path(path) / "cut" / "preview.mp4").write_bytes(b"0123456789")
    q = "/media?path=" + urllib.parse.quote(path) + "&token=" + token
    status, body, _ = get_raw(base, q + "&file=cut/preview.mp4")
    assert status == 200 and body == b"0123456789"
    status, body, headers = get_raw(base, q + "&file=cut/preview.mp4", {"Range": "bytes=2-4"})
    assert status == 206 and body == b"234" and headers["Content-Range"] == "bytes 2-4/10"
    # 專案檔、跳出專案資料夾、沒帶通行碼都拿不到
    assert get_raw(base, q + "&file=kuencut-project.json")[0] == 404
    assert get_raw(base, q + "&file=cut/../kuencut-project.json")[0] == 404
    assert get_raw(base, "/media?path=" + urllib.parse.quote(path) + "&file=cut/preview.mp4")[0] == 403


def test_progress_for_listed_projects_only(svc):
    app, base, _, tmp = svc
    parent = tmp / "videos"
    parent.mkdir()
    call(base, "/api/projects", app.token, {"title": "第一支", "parent": str(parent)})
    listed = call(base, "/api/projects", app.token)[1]["projects"][0]
    assert listed["steps"]["script"] is False  # 首頁卡片拿得到步驟（LK-08）
    path = urllib.parse.quote(str(parent / "第一支"))
    status, data = call(base, "/api/progress?path=" + path, app.token)
    assert status == 200 and set(data["steps"]) == {"script", "footage", "cut", "verify", "versions", "has_footage"}
    other = tmp / "別人的資料夾"
    other.mkdir()
    assert call(base, "/api/progress?path=" + urllib.parse.quote(str(other)), app.token)[0] >= 400
