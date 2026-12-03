"""腳本頁（LK-02）：對話改表、直接改表、重開還在、找參考、定稿記版本、匯出拍攝清單。用假的 Claude。"""

import json
import subprocess

import pytest

from kuencut import claude_cli, projects, script_room
from kuencut.formats import script_sheet as ss
from kuencut.script_room import ScriptError

ROWS = [
    {"section": "開頭吸引", "line": "你每天早上的第一杯咖啡，其實喝錯了", "shot_type": "narration",
     "shooting_tip": "近景、平視、手拿咖啡", "est_seconds": 3, "presentation": "特寫＋放大字卡「喝錯了」"},
    {"section": "主體", "line": "起床先喝水，九點半後再喝咖啡，因為皮質醇在早上最高，這時候喝效果會打折",
     "shot_type": "narration", "shooting_tip": "中景、平視", "est_seconds": 8, "presentation": "關鍵字字卡「九點半」"},
    {"section": "主體", "line": "", "shot_type": "broll",
     "shooting_tip": "俯拍手沖咖啡", "est_seconds": 2.5, "presentation": "B-roll 疊口白"},
    {"section": "結尾行動", "line": "你幾點喝第一杯？留言告訴我", "shot_type": "narration",
     "shooting_tip": "近景、微笑", "est_seconds": 3, "presentation": "圖卡：留言箭頭"},
]


class FakeClaude:
    """假的 claude 命令列：依序回傳預先準備好的結構化結果，記下每次的參數與輸入。"""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        out = self.results.pop(0)
        payload = {"type": "result", "is_error": False, "result": json.dumps(out, ensure_ascii=False),
                   "structured_output": out}
        return subprocess.CompletedProcess(args, 0, json.dumps(payload, ensure_ascii=False), "")


def reply(text="好", action="none", rows=(), updates=()):
    return {"reply": text, "action": action, "rows": list(rows), "updates": list(updates)}


def plain_rows(folder):
    return [{k: v for k, v in r.items() if k != "row"} for r in script_room.state(folder)["rows"]]


@pytest.fixture(autouse=True)
def fake_exe(tmp_path, monkeypatch):
    exe = tmp_path / "claude.exe"
    exe.write_text("")
    monkeypatch.setenv("KUENCUT_CLAUDE_BIN", str(exe))


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def folder(tmp_path, home):
    parent = tmp_path / "videos"
    parent.mkdir()
    return projects.create_project("早晨咖啡", str(parent), home).path


def drafted(folder):
    script_room.discuss(folder, "幫我寫早晨咖啡的腳本", runner=FakeClaude(reply("寫好了", "replace", ROWS)))


def test_empty_project_has_empty_sheet(folder):
    st = script_room.state(folder)
    assert st["title"] == "早晨咖啡" and st["rows"] == [] and st["chat"] == [] and not st["finalized"]


def test_discussion_creates_sheet_with_sections_and_all_fields(folder):
    fake = FakeClaude(reply("寫好了，開頭用反差", "replace", ROWS))
    st = script_room.discuss(folder, "幫我寫早晨咖啡的腳本", runner=fake)
    assert [r["row"] for r in st["rows"]] == [1, 2, 3, 4]
    assert {r["section"] for r in st["rows"]} == {"開頭吸引", "主體", "結尾行動"}
    assert st["total_seconds"] == 16.5
    assert st["changed_rows"] == []  # 第一版不逐列標示
    assert [m["role"] for m in st["chat"]] == ["user", "claude"]
    assert st["chat"][1]["created"] is True and st["chat"][1]["changed_rows"] == [1, 2, 3, 4]
    # 送給 Claude 的是目前的表、對話與這句話；不給任何工具、不帶 API 金鑰
    args, kwargs = fake.calls[0]
    sent = json.loads(kwargs["input"])
    assert sent["message"] == "幫我寫早晨咖啡的腳本" and sent["rows"] == []
    assert args[args.index("--tools") + 1] == ""
    assert "--json-schema" in args and "--allowedTools" not in args
    assert "ANTHROPIC_API_KEY" not in kwargs["env"]


def test_change_second_line_only_touches_row_two(folder):
    drafted(folder)
    before = script_room.state(folder)["rows"]
    fake = FakeClaude(reply("改短了", "update", updates=[{"row": 2, "line": "九點半後再喝咖啡", "est_seconds": 3}]))
    st = script_room.discuss(folder, "第二句改短一點", runner=fake)
    assert st["changed_rows"] == [2]
    assert st["rows"][1]["line"] == "九點半後再喝咖啡" and st["rows"][1]["est_seconds"] == 3
    assert st["rows"][1]["shooting_tip"] == before[1]["shooting_tip"]
    assert [st["rows"][i] for i in (0, 2, 3)] == [before[i] for i in (0, 2, 3)]
    # 第二次送出時，Claude 拿得到列號與上一輪對話
    sent = json.loads(fake.calls[0][1]["input"])
    assert sent["rows"][1]["row"] == 2 and sent["history"][0]["text"] == "幫我寫早晨咖啡的腳本"


def test_talk_without_change_keeps_table(folder):
    drafted(folder)
    before = script_room.state(folder)["rows"]
    st = script_room.discuss(folder, "你覺得開頭夠吸引人嗎", runner=FakeClaude(reply("還可以更強烈")))
    assert st["rows"] == before and st["changed_rows"] == []
    assert st["chat"][-1]["text"] == "還可以更強烈"


@pytest.mark.parametrize(
    "bad",
    [
        reply("x", "update", updates=[{"row": 9, "line": "沒有這列"}]),
        reply("x", "replace", rows=[]),
        reply("x", "update", updates=[{"row": 1, "shot_type": "card"}]),
    ],
)
def test_bad_claude_edit_leaves_table_alone(folder, bad):
    drafted(folder)
    before = script_room.state(folder)["rows"]
    with pytest.raises(ScriptError, match="表格沒有更動"):
        script_room.discuss(folder, "改一下", runner=FakeClaude(bad))
    assert script_room.state(folder)["rows"] == before


def test_claude_login_problem_is_reported(folder):
    def runner(args, **kwargs):
        out = json.dumps({"is_error": True, "result": "Not logged in · Please run /login"})
        return subprocess.CompletedProcess(args, 1, out, "")

    with pytest.raises(claude_cli.ClaudeError) as err:
        script_room.discuss(folder, "嗨", runner=runner)
    assert err.value.status.state == claude_cli.NOT_LOGGED_IN
    assert script_room.state(folder)["chat"] == []


def test_empty_message_refused(folder):
    with pytest.raises(ScriptError, match="請先輸入"):
        script_room.discuss(folder, "   ", runner=FakeClaude())


def test_direct_edit_survives_reopen(folder):
    drafted(folder)
    rows = plain_rows(folder)
    rows[0]["shooting_tip"] = "特寫、低角度"
    script_room.save_rows(folder, rows)
    # 關掉重開＝重新從磁碟讀
    assert script_room.state(folder)["rows"][0]["shooting_tip"] == "特寫、低角度"


def test_direct_edit_renumbers_and_validates(folder):
    drafted(folder)
    rows = plain_rows(folder)
    script_room.save_rows(folder, rows[1:])
    assert [r["row"] for r in script_room.state(folder)["rows"]] == [1, 2, 3]
    rows[0]["est_seconds"] = -1
    with pytest.raises(ScriptError, match="預估秒數"):
        script_room.save_rows(folder, rows)


def test_finalize_writes_shared_format_and_advances_project(folder, home, tmp_path):
    other = projects.create_project("另一支", str(tmp_path / "videos"), home)
    drafted(folder)
    st = script_room.finalize(folder)
    assert st["finalized"] and st["final_version"] == 1 and not st["changed_since_final"]
    sheet = ss.load(folder / ss.FILENAME)
    assert sheet.title == "早晨咖啡" and len(sheet.rows) == 4
    listed = {p["title"]: p for p in projects.list_projects(home)}
    assert listed["早晨咖啡"]["script_final"] is True and listed["早晨咖啡"]["stage"] == "footage"
    assert listed["另一支"]["script_final"] is False and listed["另一支"]["stage"] == "script"
    assert projects.read_project(other.path).stage == "script"


def test_edit_after_finalize_keeps_final_until_refinalized(folder):
    drafted(folder)
    script_room.finalize(folder)
    rows = plain_rows(folder)
    rows[2]["shooting_tip"] = "側拍手沖"
    st = script_room.save_rows(folder, rows)
    assert st["changed_since_final"]
    assert ss.load(folder / ss.FILENAME).rows[2].shooting_tip == "俯拍手沖咖啡"  # 定稿那份沒被動到
    st = script_room.finalize(folder)
    assert st["final_version"] == 2 and not st["changed_since_final"]
    assert ss.load(folder / ss.FILENAME).rows[2].shooting_tip == "側拍手沖"
    v1 = ss.load(folder / "kuencut-script" / "versions" / "v001.json")
    assert v1.rows[2].shooting_tip == "俯拍手沖咖啡"
    with pytest.raises(ScriptError, match="沒有要存的修改"):
        script_room.finalize(folder)


def test_finalize_needs_filled_rows(folder):
    with pytest.raises(ScriptError, match="空的"):
        script_room.finalize(folder)
    drafted(folder)
    rows = plain_rows(folder)
    rows[1]["presentation"] = ""
    script_room.save_rows(folder, rows)
    with pytest.raises(ScriptError, match="第 2 列的呈現建議"):
        script_room.finalize(folder)
    assert not (folder / ss.FILENAME).exists()


def test_finalize_does_not_move_later_stage_back(folder):
    drafted(folder)
    p = projects.read_project(folder)
    p.stage = "edit"
    projects.write_project(p)
    script_room.finalize(folder)
    assert projects.read_project(folder).stage == "edit"


def test_references_use_web_tools_and_keep_only_links(folder):
    drafted(folder)
    fake = FakeClaude({"note": "找到兩支", "items": [
        {"url": "https://www.instagram.com/reel/abc/", "platform": "Instagram", "title": "咖啡迷思",
         "hook": "第一句就說你喝錯了"},
        {"url": "https://www.instagram.com/reel/def/", "platform": "Instagram", "title": "早晨習慣", "hook": "結果先講"},
        {"url": "javascript:alert(1)", "platform": "?", "title": "壞的", "hook": "x"},
    ]})
    st = script_room.find_references(folder, runner=fake)
    assert [r["url"] for r in st["references"]] == [
        "https://www.instagram.com/reel/abc/", "https://www.instagram.com/reel/def/",
    ]
    assert st["references_note"] == "找到兩支"
    args = fake.calls[0][0]
    assert args[args.index("--tools") + 1] == "WebSearch,WebFetch"
    i = args.index("--allowedTools")
    assert args[i + 1:i + 3] == ["WebSearch", "WebFetch"]
    assert script_room.state(folder)["references"][0]["hook"] == "第一句就說你喝錯了"


def test_references_need_a_script_first(folder):
    with pytest.raises(ScriptError, match="先跟 Claude"):
        script_room.find_references(folder, runner=FakeClaude())


def test_export_checklist_is_one_readable_page(folder):
    drafted(folder)
    rows = plain_rows(folder)
    rows[0]["line"] = "<b>不是標籤</b>"
    script_room.save_rows(folder, rows)
    st = script_room.export_checklist(folder)
    page = (folder / "拍攝清單.html").read_text(encoding="utf-8")
    assert st["checklist"].endswith("拍攝清單.html")
    assert "width=device-width" in page and "草稿（還沒定稿）" in page
    assert "&lt;b&gt;不是標籤&lt;/b&gt;" in page and "<b>不是標籤" not in page
    assert page.count("<li>") == 4 and "開頭吸引" in page and "結尾行動" in page
    script_room.finalize(folder)
    script_room.export_checklist(folder)
    assert "定稿第 1 版" in (folder / "拍攝清單.html").read_text(encoding="utf-8")


def test_broken_chat_file_does_not_block_page(folder):
    work = folder / "kuencut-script"
    work.mkdir()
    (work / "chat.json").write_text("{壞掉", encoding="utf-8")
    assert script_room.state(folder)["chat"] == []
    assert (work / "chat.json.broken").exists()


def test_missing_project_folder(tmp_path):
    with pytest.raises(ScriptError, match="找不到"):
        script_room.project_folder(str(tmp_path / "nope"))
