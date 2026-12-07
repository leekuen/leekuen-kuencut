"""找免費素材（LK-09）：金鑰、兩家素材站的候選、找不到／金鑰錯／斷線的白話說明、挑一個放進專案再剪進去。

不打真的網站、不問 Claude：HTTP_GET、DOWNLOAD、WRITE_QUERIES 都換成假的；下載的「素材」是 ffmpeg 現做的小檔。
"""

import io
import json
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import pytest

from kuencut import claude_cli, cutting, footage, media, projects, resolve_export, server, stock, transcribe
from kuencut.formats import edit_list, script_sheet
from kuencut.transcribe import Word

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")

SCRIPT = [("大家好", "narration", "對鏡頭打招呼", ""), ("黑膠在轉", "broll", "黑膠唱片轉動特寫", "慢動作"),
          ("這台唱機", "photo", "唱機照片", ""), ("", "broll", "店門口外觀", "")]


def coverr_video(vid, w, h, *, premium=False):
    return {"id": f"cv{vid}", "title": "Vinyl", "slug": f"vinyl-{vid}", "is_premium": premium, "is_vertical": h > w,
            "max_width": w * 2, "max_height": h * 2, "duration": 11.6, "author": {"name": "Ann", "username": "ann"},
            "thumbnail": f"https://storage.coverr.co/t/cv{vid}", "poster": f"https://storage.coverr.co/p/cv{vid}",
            "urls": {"mp4": f"https://storage.coverr.co/videos/cv{vid}?token=t",
                     "mp4_preview": f"https://storage.coverr.co/videos/cv{vid}/preview?token=t",
                     "mp4_download": f"https://storage.coverr.co/videos/cv{vid}/download?token=t&filename=Vinyl"}}


def pixabay_video(vid, w, h):
    return {"id": vid, "pageURL": f"https://pixabay.com/videos/x-{vid}/", "duration": 9, "user": "cy", "user_id": 7,
            "videos": {"large": {"url": f"https://cdn.pixabay.com/video/{vid}/large.mp4", "width": w, "height": h, "thumbnail": f"https://cdn.pixabay.com/video/{vid}/l.jpg"},
                       "medium": {"url": f"https://cdn.pixabay.com/video/{vid}/medium.mp4", "width": w // 2,
                                  "height": h // 2, "thumbnail": ""},
                       "small": {"url": "", "width": 0, "height": 0}, "tiny": {"url": "", "width": 0, "height": 0}}}


def pixabay_photo(pid, w, h):
    return {"id": pid, "pageURL": f"https://pixabay.com/photos/x-{pid}/", "imageWidth": w, "imageHeight": h, "user": "dee",
            "user_id": 9, "webformatURL": f"https://pixabay.com/get/{pid}_640.jpg", "largeImageURL": f"https://pixabay.com/get/{pid}_1280.png"}


class FakeWeb:
    """假的兩家素材站：記下每次被問什麼；fail[provider] 設成錯誤就丟那個錯。"""

    def __init__(self):
        self.calls = []
        self.fail = {}
        self.empty_after_page = 99

    def __call__(self, url, headers):
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        provider = "coverr" if "coverr" in u.hostname else "pixabay"
        self.calls.append((provider, u.path, q, headers))
        err = self.fail.get(provider)
        if err == "network":
            raise urllib.error.URLError("no route")
        if isinstance(err, int):
            raise urllib.error.HTTPError(url, err, "x", {}, io.BytesIO(b""))
        page = int(q.get("page", 1)) + (1 if provider == "coverr" else 0)  # Coverr 頁數從 0 算
        if page > self.empty_after_page:
            return json.dumps({"videos": [], "photos": [], "hits": []}).encode()
        base = page * 100
        if provider == "coverr":
            data = {"page": page - 1, "hits": [coverr_video(base + 1, 1920, 1080), coverr_video(base + 2, 1080, 1920),
                                              coverr_video(base + 3, 1080, 1920, premium=True)]}
        elif u.path.startswith("/api/videos"):
            data = {"hits": [pixabay_video(base + 4, 1080, 1920), pixabay_video(base + 5, 1920, 1080)]}
        else:
            data = {"hits": [pixabay_photo(base + 6, 1000, 1500)]}
        return json.dumps(data).encode()


@pytest.fixture
def web(monkeypatch):
    fake = FakeWeb()
    monkeypatch.setattr(stock, "HTTP_GET", fake)
    return fake


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def fake_queries(title, rows, runner=None):
        calls.append([r.row for r in rows])
        return {r.row: {2: "vinyl record spinning close up", 3: "turntable photo"}.get(r.row, "shop front") for r in rows}

    monkeypatch.setattr(stock, "WRITE_QUERIES", fake_queries)
    return calls


@pytest.fixture
def proj(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("KUENCUT_HOME", str(home))
    parent = tmp_path / "videos"
    parent.mkdir()
    folder = projects.create_project("黑膠錄音亭", str(parent), home, today=date(2026, 12, 4)).path
    rows = [script_sheet.ScriptRow(i + 1, "段", line, kind, tip, 2, pres) for i, (line, kind, tip, pres) in enumerate(SCRIPT)]
    script_sheet.save(script_sheet.ScriptSheet("黑膠錄音亭", rows), folder / script_sheet.FILENAME)
    return home, folder


# ── 金鑰 ──


def test_keys_live_in_app_home_not_project(proj):
    home, folder = proj
    assert stock.keys_status(home)["coverr"]["set"] is False
    stock.save_keys(home, {"coverr": "  abcd1234wxyz  "})
    assert stock.load_keys(home) == {"coverr": "abcd1234wxyz"}
    st = stock.keys_status(home)
    assert st["coverr"] == {"set": True, "hint": "…wxyz", "label": "Coverr", "signup": "https://coverr.co/developers"}
    assert "abcd1234wxyz" not in json.dumps(st)  # 整把金鑰不送回畫面
    assert (home / stock.KEYS_FILE).exists() and not list(folder.glob("*keys*"))
    stock.save_keys(home, {"pixabay": "p1"})
    assert stock.load_keys(home) == {"coverr": "abcd1234wxyz", "pixabay": "p1"}  # 沒送的那家不動
    stock.save_keys(home, {"coverr": ""})
    assert stock.load_keys(home) == {"pixabay": "p1"}
    with pytest.raises(stock.StockError, match="空白"):
        stock.save_keys(home, {"pixabay": "a b"})


# ── 搜尋 ──


def test_search_both_sites_portrait_first(web):
    cands, notes = stock.search("vinyl record", "broll", 1, {"coverr": "k1", "pixabay": "k2"})
    assert notes == []
    assert 3 <= len(cands) <= 5
    assert {c["provider_label"] for c in cands} == {"Coverr", "Pixabay"}
    assert [c["portrait"] for c in cands[:2]] == [True, True]  # 直式優先
    assert [c["kind"] for c in cands[:2]] == ["video", "video"]  # B-roll 列：直式影片最前面
    ports = [c["portrait"] for c in cands]
    assert ports == sorted(ports, reverse=True)  # 直式全部排在橫式前面
    assert "coverr-video-cv103" not in [c["id"] for c in cands]  # 付費片（免費金鑰會有浮水印）不給
    cv = next(c for c in cands if c["id"] == "coverr-video-cv102")
    assert cv["download"].startswith("https://storage.coverr.co/") and "/download" in cv["download"]  # 用下載網址＝回報下載
    assert "/preview" in cv["preview"] and cv["thumb"] and cv["author"] == "Ann" and cv["duration"] == 11.6
    assert cv["author_url"] == "https://coverr.co/@ann" and cv["page_url"] == "https://coverr.co/videos/vinyl-102"
    cv_call = next(c for c in web.calls if c[0] == "coverr")
    assert cv_call[1] == "/videos" and cv_call[3] == {"x-api-key": "k1"}
    assert cv_call[2]["page"] == "0" and cv_call[2]["urls"] == "true" and cv_call[2]["filter"] == "is_premium:false"
    pix_call = next(c for c in web.calls if c[0] == "pixabay")
    assert pix_call[2]["key"] == "k2"


def test_coverr_more_asks_next_page(web):
    stock.search("vinyl", "broll", 2, {"coverr": "k1"})
    assert web.calls[-1][2]["page"] == "1"


def test_photo_row_gets_photos_first_and_tops_up_with_video(web):
    cands, _ = stock.search("turntable", "photo", 1, {"coverr": "k1", "pixabay": "k2"})
    assert cands[0]["kind"] == "photo"
    assert len(cands) >= 3  # 照片只有 1 張，補影片到 3 個以上
    assert next(c for c in cands if c["provider"] == "pixabay" and c["kind"] == "photo")["download"].endswith(".png")


def test_coverr_only_photo_row_tops_up_with_video(web):
    cands, _ = stock.search("turntable", "photo", 1, {"coverr": "k1"})
    assert cands and {c["kind"] for c in cands} == {"video"}  # Coverr 沒有照片，直接給影片


def test_one_site_is_enough(web):
    cands, notes = stock.search("vinyl", "broll", 1, {"pixabay": "k2"})
    assert len(cands) >= 3 and {c["provider"] for c in cands} == {"pixabay"} and notes == []
    assert all(c[0] == "pixabay" for c in web.calls)


@pytest.mark.parametrize(("fail", "words"), [(401, "金鑰不對"), (429, "找太多次"), ("network", "連上網路"), (500, "暫時有問題")])
def test_one_site_failing_is_explained_and_other_still_works(web, fail, words):
    web.fail["coverr"] = fail
    cands, notes = stock.search("vinyl", "broll", 1, {"coverr": "bad", "pixabay": "k2"})
    assert cands and all(c["provider"] == "pixabay" for c in cands)
    assert len(notes) == 1 and "Coverr" in notes[0] and words in notes[0]


def test_pixabay_bad_key_is_400(web):
    web.fail["pixabay"] = 400
    with pytest.raises(stock.StockError, match="Pixabay 的金鑰不對"):
        stock.search("vinyl", "broll", 1, {"pixabay": "bad"})


def test_offline_everywhere_says_so(web):
    web.fail = {"coverr": "network", "pixabay": "network"}
    with pytest.raises(stock.StockError) as exc:
        stock.search("vinyl", "broll", 1, {"coverr": "k1", "pixabay": "k2"})
    assert "連不上 Coverr" in str(exc.value) and "連不上 Pixabay" in str(exc.value)


def test_no_keys_explains_where_to_get_them(proj, web, asked):
    home, folder = proj
    with pytest.raises(stock.StockError, match="素材站金鑰"):
        stock.find(folder, None, home=home)
    assert web.calls == [] and asked == []


# ── 找候選（存在專案裡） ──


def test_find_all_missing_rows_asks_claude_once(proj, web, asked):
    home, folder = proj
    stock.save_keys(home, {"coverr": "k1", "pixabay": "k2"})
    res = stock.find(folder, None, home=home)
    assert sorted(res["rows"]) == ["2", "3", "4"]  # 只找缺 B-roll／照片的列，口播列不找
    assert asked == [[2, 3, 4]]  # 一次問完
    assert res["rows"]["2"]["query"] == "vinyl record spinning close up"
    assert all(len(r["candidates"]) >= 3 for r in res["rows"].values())
    assert stock.state(folder, home)["rows"]["2"]["page"] == 1
    assert json.loads((folder / stock.FILE).read_text(encoding="utf-8"))["format"] == "kuencut.stock"

    # 再找一批：同一組字、下一頁，不再問 Claude
    more = stock.find(folder, [2], more=True, home=home)
    assert more["rows"]["2"]["page"] == 2 and asked == [[2, 3, 4]]
    assert more["rows"]["2"]["candidates"][0]["id"] != res["rows"]["2"]["candidates"][0]["id"]

    # 改字重找：用新的字、從第一批
    new = stock.find(folder, [2], query="old record player!!", home=home)
    assert new["rows"]["2"]["query"] == "old record player" and new["rows"]["2"]["page"] == 1
    assert web.calls[-1][2].get("query", web.calls[-1][2].get("q")) == "old record player"


def test_more_past_the_end_wraps_to_first_batch(proj, web, asked):
    home, folder = proj
    stock.save_keys(home, {"coverr": "k1"})
    stock.find(folder, [2], home=home)
    web.empty_after_page = 1
    res = stock.find(folder, [2], more=True, home=home)
    assert res["rows"]["2"]["page"] == 1 and res["rows"]["2"]["candidates"]
    assert "沒有更多" in res["rows"]["2"]["notes"][0]


def test_failed_row_keeps_previous_candidates(proj, web, asked):
    home, folder = proj
    stock.save_keys(home, {"coverr": "k1"})
    first = stock.find(folder, [2], home=home)["rows"]["2"]["candidates"]
    web.fail["coverr"] = "network"
    res = stock.find(folder, [2], more=True, home=home)
    assert res["errors"] and "連不上" in res["errors"][0]
    assert res["rows"]["2"]["candidates"] == first and "連不上" in res["rows"]["2"]["error"]


def test_find_rejects_unknown_row(proj, web, asked):
    home, folder = proj
    stock.save_keys(home, {"coverr": "k1"})
    with pytest.raises(stock.StockError, match="第 9 列"):
        stock.find(folder, [9], home=home)


# ── 挑一個 → 放進專案 → 剪進去 ──


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    """假的下載：影片給 16 秒、有聲音的直式小檔（確認不會被當成口播），照片給一張 png。"""
    src = tmp_path / "fake-net"
    src.mkdir()
    media.run(["ffmpeg", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=16", "-f", "lavfi", "-i",
               "sine=f=440:sample_rate=48000:d=16", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
               "-c:a", "aac", str(src / "v.mp4")])
    media.run(["ffmpeg", "-f", "lavfi", "-i", "color=c=blue:s=200x300", "-frames:v", "1", str(src / "p.png")])
    got = []

    def fake_download(url, dest):
        got.append(url)
        shutil.copy(src / ("v.mp4" if ".mp4" in Path(dest).name else "p.png"), dest)

    monkeypatch.setattr(stock, "DOWNLOAD", fake_download)
    return got


SPOKEN = [("大家好", 1.0), ("黑膠在轉", 2.5), ("這台唱機", 4.0)]


@pytest.fixture
def narrated(proj, tmp_path, monkeypatch):
    """匯入一支自己拍的口播（剪輯要有口播才剪得出來）：有字的地方才有嗶聲，逐字稿用假的。"""
    home, folder = proj
    words = [Word(ch, s + i * 0.2, s + (i + 1) * 0.2) for text, s in SPOKEN for i, ch in enumerate(text)]
    monkeypatch.setenv("KUENCUT_SENSEVOICE_DIR", str(tmp_path / "no-model"))
    monkeypatch.setattr(transcribe, "transcribe", lambda path, prompt="", on_progress=None: words)
    monkeypatch.setattr(footage, "NARRATION_MIN_SECONDS", 4.0)
    beeps = "+".join(f"between(t,{s:.2f},{s + len(x) * 0.2:.2f})" for x, s in SPOKEN)
    shoot = tmp_path / "拍好的"
    shoot.mkdir()
    media.run(["ffmpeg", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=6", "-f", "lavfi", "-i",
               "sine=f=330:sample_rate=48000:d=6", "-af", f"volume='if({beeps},1,0)':eval=frame", "-shortest",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(shoot / "口播.mp4")])
    footage.import_files(folder, [str(shoot / "口播.mp4")])
    return home, folder


@needs_ffmpeg
def test_pick_puts_it_in_the_row_and_cut_uses_it(narrated, web, asked, downloads):
    home, folder = narrated
    stock.save_keys(home, {"coverr": "k1", "pixabay": "k2"})
    found = stock.find(folder, None, home=home)["rows"]
    before = {r["row"]: r["status"] for r in footage.state(folder)["rows"]}
    assert before[2] == "missing"

    cand = found["2"]["candidates"][0]
    res = stock.pick(folder, 2, cand["id"])
    assert downloads == [cand["download"]]
    st = footage.state(folder)
    item = next(i for i in st["items"] if i["id"] == res["item"])
    assert item["kind"] == "broll" and item["row"] == 2  # 16 秒有聲音也不會被當口播
    assert item["stock"]["provider_label"] == cand["provider_label"] and item["stock"]["page_url"] == cand["page_url"]
    assert item["stock"]["author"] == cand["author"]
    assert Path(item["original"]).parent == folder / footage.STOCK_DIR  # 原始檔在專案資料夾裡
    assert media.probe(folder / item["working"]).avg_fps == "30"  # 跟匯入一樣做工作檔
    row2 = next(r for r in st["rows"] if r["row"] == 2)
    assert row2["assigned"] == [item["id"]] and row2["lacks"] == []
    assert stock.missing_rows(folder) == [3, 4]
    assert projects.read_project(folder).stage == "edit"

    # 照片列挑照片
    photo = next(c for c in found["3"]["candidates"] if c["kind"] == "photo")
    pres = stock.pick(folder, 3, photo["id"])
    pitem = next(i for i in footage.state(folder)["items"] if i["id"] == pres["item"])
    assert pitem["kind"] == "photo" and pitem["working"].endswith(".jpg")

    # 剪輯：放在對應那一列底下（剪輯不另寫規則）
    cutting.build(folder, home=home, render_preview=False)
    el = edit_list.load(folder / edit_list.FILENAME)
    clips = {(c.track, c.script_row): c.source for c in el.clips}
    assert clips[("broll", 2)] == item["working"] and clips[("photo", 3)] == pitem["working"]

    # 換一個：同一列原本挑的被換掉、舊檔清掉
    other = found["2"]["candidates"][1]
    old_files = [Path(item["original"]), folder / item["working"]]
    new = stock.pick(folder, 2, other["id"])
    st = footage.state(folder)
    assert next(r for r in st["rows"] if r["row"] == 2)["assigned"] == [new["item"]]
    assert not any(p.exists() for p in old_files)

    # 同一個再挑一次：不重下載
    n = len(downloads)
    assert stock.pick(folder, 2, other["id"])["already"] is True and len(downloads) == n

    # 拿掉：那一列回到還缺，下載的檔也刪掉
    nitem = next(i for i in st["items"] if i["id"] == new["item"])
    footage.remove(folder, new["item"])
    assert not Path(nitem["original"]).exists()
    assert stock.missing_rows(folder) == [2, 4]


@needs_ffmpeg
def test_resolve_timeline_points_at_stock_files(narrated, web, asked, downloads):
    home, folder = narrated
    stock.save_keys(home, {"coverr": "k1"})
    found = stock.find(folder, [2], home=home)["rows"]
    stock.pick(folder, 2, found["2"]["candidates"][0]["id"])
    cutting.build(folder, home=home, render_preview=False)
    out = resolve_export.export(folder)
    xml = (Path(out["folder"]) / out["files"]["fcpxml"]).read_text(encoding="utf-8")
    item = next(i for i in footage.state(folder)["items"] if i["stock"])
    uri = (folder / item["working"]).resolve().as_uri()
    assert uri in xml.replace("&amp;", "&")  # 時間軸檔指向專案裡的工作檔
    assert (folder / item["working"]).is_file()  # Resolve 匯入時找得到檔


def test_pick_refuses_non_stock_site_url(proj, web, asked, monkeypatch):
    home, folder = proj
    stock.save_keys(home, {"coverr": "k1"})
    stock.find(folder, [2], home=home)
    data = stock.load(folder)
    cand = data["rows"]["2"]["candidates"][0]
    cand["download"] = "https://evil.example.com/x.mp4"
    (folder / stock.FILE).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(stock, "DOWNLOAD", lambda url, dest: pytest.fail("不該下載"))
    with pytest.raises(stock.StockError, match="不是素材站"):
        stock.pick(folder, 2, cand["id"])


def test_pick_offline_explains_and_leaves_nothing(proj, web, asked, monkeypatch):
    home, folder = proj
    stock.save_keys(home, {"coverr": "k1"})
    cand = stock.find(folder, [2], home=home)["rows"]["2"]["candidates"][0]

    def offline(url, dest):
        Path(dest).write_bytes(b"half")
        raise urllib.error.URLError("down")

    monkeypatch.setattr(stock, "DOWNLOAD", offline)
    with pytest.raises(stock.StockError, match="斷線"):
        stock.pick(folder, 2, cand["id"])
    assert not list((folder / footage.STOCK_DIR).iterdir())
    assert footage.load(folder)["items"] == []


def test_pick_unknown_candidate(proj):
    home, folder = proj
    with pytest.raises(stock.StockError, match="找不到這個候選"):
        stock.pick(folder, 2, "coverr-video-cv1")


# ── 畫面呼叫的功能 ──


def _call(base, path, token, body=None):
    req = urllib.request.Request(base + path, method="POST" if body is not None else "GET")
    req.add_header("X-Kuencut-Token", token)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def _wait(base, token, job_id):
    for _ in range(200):
        j = _call(base, "/api/job?id=" + job_id, token)[1]["job"]
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("工作一直沒做完")


@pytest.fixture
def svc(proj):
    home, folder = proj
    app = server.App(home=home)
    httpd, _ = server.start(app)
    yield app, f"http://127.0.0.1:{httpd.server_address[1]}", home, folder
    httpd.shutdown()


def test_api_keys_find_and_errors(svc, web, asked):
    app, base, home, folder = svc
    t = app.token
    code, st = _call(base, "/api/stock?path=" + urllib.parse.quote(str(folder)), t)
    assert code == 200 and st["keys"]["coverr"]["set"] is False and st["rows"] == {} and st["job"] is None

    # 沒填金鑰：白話說明，不會卡住
    code, data = _call(base, "/api/stock/find", t, {"path": str(folder)})
    j = _wait(base, t, data["job"]["id"])
    assert j["state"] == "error" and "素材站金鑰" in j["error"]

    code, data = _call(base, "/api/stock/keys", t, {"keys": {"coverr": "secret-key-9876", "evil": "x"}})
    assert code == 200 and data["keys"]["coverr"] == {**data["keys"]["coverr"], "set": True, "hint": "…9876"}
    assert "secret-key-9876" not in json.dumps(data)

    code, data = _call(base, "/api/stock/find", t, {"path": str(folder), "rows": [2]})
    assert code == 202
    j = _wait(base, t, data["job"]["id"])
    assert j["state"] == "done" and j["result"]["rows"]["2"]["candidates"]
    st = _call(base, "/api/stock?path=" + urllib.parse.quote(str(folder)), t)[1]
    assert st["rows"]["2"]["query"] == "vinyl record spinning close up" and st["job"]["kind"] == "stock-find"

    # 金鑰錯：那一列記下白話錯誤
    web.fail["coverr"] = 401
    data = _call(base, "/api/stock/find", t, {"path": str(folder), "rows": [2], "query": "vinyl"})[1]
    j = _wait(base, t, data["job"]["id"])
    assert j["state"] == "done" and "金鑰不對" in j["result"]["rows"]["2"]["error"]

    assert _call(base, "/api/stock/find", t, {"path": str(folder), "rows": "2"})[0] == 400
    assert _call(base, "/api/stock/pick", t, {"path": str(folder), "row": 2})[0] == 400
    assert _call(base, "/api/stock/find", t, {"path": str(folder / "別的"), "rows": [2]})[0] == 400


def test_api_claude_problem_is_explained(svc, web, monkeypatch):
    app, base, home, folder = svc
    stock.save_keys(home, {"coverr": "k"})

    def broken(title, rows, runner=None):
        raise claude_cli.ClaudeError(claude_cli.Status(claude_cli.NOT_LOGGED_IN, "Claude Code 還沒登入，或登入已過期"))

    monkeypatch.setattr(stock, "WRITE_QUERIES", broken)
    data = _call(base, "/api/stock/find", app.token, {"path": str(folder), "rows": [2]})[1]
    j = _wait(base, app.token, data["job"]["id"])
    assert j["state"] == "error" and "還沒登入" in j["error"]


@needs_ffmpeg
def test_api_pick(svc, web, asked, downloads):
    app, base, home, folder = svc
    stock.save_keys(home, {"coverr": "k"})
    cand = stock.find(folder, [2], home=home)["rows"]["2"]["candidates"][0]
    data = _call(base, "/api/stock/pick", app.token, {"path": str(folder), "row": 2, "candidate": cand["id"]})[1]
    j = _wait(base, app.token, data["job"]["id"])
    assert j["state"] == "done"
    fs = _call(base, "/api/footage?path=" + urllib.parse.quote(str(folder)), app.token)[1]
    row2 = next(r for r in fs["rows"] if r["row"] == 2)
    item = next(i for i in fs["items"] if i["id"] == row2["assigned"][0])
    assert item["stock"]["provider_label"] == "Coverr" and "download_url" not in item["stock"]


# ── LK-15：拿掉 Pexels ──


def test_old_pexels_key_is_ignored_and_dropped_on_next_save(proj):
    home, _ = proj
    (home / stock.KEYS_FILE).write_text(json.dumps({"pexels": "old", "pixabay": "p1"}), encoding="utf-8")
    assert stock.load_keys(home) == {"pixabay": "p1"}
    assert set(stock.keys_status(home)) == {"pixabay", "coverr"}
    stock.save_keys(home, {"coverr": "c1"})
    assert json.loads((home / stock.KEYS_FILE).read_text(encoding="utf-8")) == {"pixabay": "p1", "coverr": "c1"}


def test_old_pexels_candidates_are_hidden_and_cannot_be_picked(proj, web, asked, monkeypatch):
    home, folder = proj
    stock.save_keys(home, {"pixabay": "k2"})
    stock.find(folder, [2], home=home)
    data = stock.load(folder)
    old = {**data["rows"]["2"]["candidates"][0], "id": "pexels-video-9", "provider": "pexels", "provider_label": "Pexels",
           "download": "https://videos.pexels.com/9/hd.mp4"}
    data["rows"]["2"]["candidates"].insert(0, old)
    (folder / stock.FILE).write_text(json.dumps(data), encoding="utf-8")
    shown = stock.state(folder, home)["rows"]["2"]["candidates"]
    assert shown and all(c["provider"] != "pexels" for c in shown)
    monkeypatch.setattr(stock, "DOWNLOAD", lambda url, dest: pytest.fail("不該下載"))
    with pytest.raises(stock.StockError, match="找不到這個候選"):
        stock.pick(folder, 2, "pexels-video-9")
