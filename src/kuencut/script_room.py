"""腳本頁（LK-02）：跟 Claude 討論 Reels 腳本、編輯腳本表、找參考、定稿、匯出拍攝清單。

存在專案資料夾裡：
- `script_sheet.json`：**定稿**的腳本表（共用格式，後面的匯入、剪輯都讀這份）。只有按「定稿」才會寫。
- `kuencut-script/draft.json`：正在改的腳本表（同一個共用格式）。對話與直接改表格都存在這裡。
- `kuencut-script/chat.json`：跟 Claude 的對話紀錄。
- `kuencut-script/references.json`：「找參考」找到的 Reels。
- `kuencut-script/versions/v001.json`…：每次定稿留一份，定稿後再改再定稿就多一版。
- `拍攝清單.html`：匯出的拍攝清單（一頁、能印、手機能看）。
"""

from __future__ import annotations

import html
import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from kuencut import claude_cli, jsonfile, projects
from kuencut.formats import script_sheet as ss
from kuencut.jsonfile import FormatError

WORK_DIR = "kuencut-script"
DRAFT_FILE = "draft.json"
CHAT_FILE = "chat.json"
REFS_FILE = "references.json"
VERSIONS_DIR = "versions"
CHECKLIST_FILE = "拍攝清單.html"

CHAT_FORMAT = "kuencut.script_chat"
REFS_FORMAT = "kuencut.script_references"
VERSION = 1

SECTIONS = ("開頭吸引", "主體", "結尾行動")
SHOT_LABELS = {"narration": "口播", "broll": "B-roll", "photo": "照片"}
ROW_FIELDS = ("section", "line", "shot_type", "shooting_tip", "est_seconds", "presentation")
HISTORY_LIMIT = 30  # 帶給 Claude 的最近幾則對話
MAX_MESSAGE = 4000

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class ScriptError(Exception):
    """給使用者看的白話錯誤。"""


def _lock_for(folder: Path) -> threading.Lock:
    key = str(Path(folder).resolve()).lower()
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ── 找專案、讀寫檔 ──


def project_folder(path: str) -> Path:
    if not path or not str(path).strip():
        raise ScriptError("沒有指定專案")
    folder = Path(str(path).strip())
    if not (folder / projects.PROJECT_FILE).exists():
        raise ScriptError(f"找不到這個專案的資料夾：{folder}。可能被搬走或刪掉了，請回專案清單重新打開")
    return folder


def _work(folder: Path) -> Path:
    return folder / WORK_DIR


def _final_path(folder: Path) -> Path:
    return folder / ss.FILENAME


def _versions(folder: Path) -> list[Path]:
    vdir = _work(folder) / VERSIONS_DIR
    return sorted(vdir.glob("v*.json")) if vdir.is_dir() else []


def _project_title(folder: Path) -> str:
    try:
        return projects.read_project(folder).title
    except FormatError:
        return folder.name


def _load_sheet(path: Path) -> ss.ScriptSheet | None:
    if not path.exists():
        return None
    try:
        return ss.load(path)
    except FormatError as exc:
        raise ScriptError(f"腳本表檔案讀不出來（{exc}）：{path}") from None


def current_sheet(folder: Path) -> ss.ScriptSheet:
    """正在改的腳本表：有草稿用草稿，沒有就用定稿，都沒有就是空表。"""
    sheet = _load_sheet(_work(folder) / DRAFT_FILE) or _load_sheet(_final_path(folder))
    return sheet or ss.ScriptSheet(title=_project_title(folder), rows=[])


def _save_draft(folder: Path, sheet: ss.ScriptSheet) -> None:
    ss.save(sheet, _work(folder) / DRAFT_FILE)


def _read_list_file(path: Path, fmt: str, key: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = jsonfile.read_json(path)
        if data.get("format") == fmt and isinstance(data.get(key), list):
            return [x for x in data[key] if isinstance(x, dict)]
    except (FormatError, AttributeError):
        pass
    # 壞掉的檔不能讓腳本頁打不開：留一份備查，當作空的
    path.replace(path.with_name(path.name + ".broken"))
    return []


def load_chat(folder: Path) -> list[dict]:
    return _read_list_file(_work(folder) / CHAT_FILE, CHAT_FORMAT, "messages")


def _save_chat(folder: Path, messages: list[dict]) -> None:
    jsonfile.write_json(_work(folder) / CHAT_FILE, {"format": CHAT_FORMAT, "version": VERSION, "messages": messages})


def load_references(folder: Path) -> list[dict]:
    return _read_list_file(_work(folder) / REFS_FILE, REFS_FORMAT, "items")


def sheet_rows_json(sheet: ss.ScriptSheet) -> list[dict]:
    return ss.to_dict(sheet)["rows"]


def state(folder: Path) -> dict:
    """腳本頁要顯示的全部東西。"""
    sheet = current_sheet(folder)
    final = _load_sheet(_final_path(folder))
    versions = _versions(folder)
    rows = sheet_rows_json(sheet)
    try:
        stage = projects.read_project(folder).stage
    except FormatError:
        stage = "script"
    return {
        "title": sheet.title,
        "stage": stage,
        "rows": rows,
        "total_seconds": sheet.total_seconds(),
        "chat": load_chat(folder),
        "references": load_references(folder),
        "finalized": final is not None,
        "final_version": len(versions),
        "changed_since_final": final is not None and sheet_rows_json(final) != rows,
        "checklist": str(folder / CHECKLIST_FILE) if (folder / CHECKLIST_FILE).exists() else "",
    }


# ── 直接改表格 ──


def _rows_from_input(raw: Any, title: str) -> ss.ScriptSheet:
    """畫面送來的列（不含列號）→ 檢查過的腳本表。列號一律照順序重編。"""
    if not isinstance(raw, list):
        raise ScriptError("腳本表的資料格式不對")
    rows = []
    for i, r in enumerate(raw, start=1):
        if not isinstance(r, dict):
            raise ScriptError(f"第 {i} 列的資料格式不對")
        rows.append({"row": i, **{k: r.get(k) for k in ROW_FIELDS}})
    try:
        return ss.from_dict({"format": ss.FORMAT_ID, "version": ss.VERSION, "title": title, "rows": rows})
    except FormatError as exc:
        raise ScriptError(str(exc)) from None


def save_rows(folder: Path, raw_rows: Any) -> dict:
    with _lock_for(folder):
        sheet = _rows_from_input(raw_rows, current_sheet(folder).title)
        _save_draft(folder, sheet)
    return state(folder)


# ── 跟 Claude 討論 ──

SYSTEM_PROMPT = """你是 kuencut 裡的 Reels 腳本夥伴，幫一位台灣創作者（IG 帳號 @kuenatwork）把想法寫成直式 IG Reels 的逐句腳本表。
用繁體中文、口語、簡短地回覆（大約 3～6 行），像一起討論的編劇夥伴；回覆裡不要貼整張表（表格會另外顯示在畫面右邊）。
回覆是純文字，畫面不會轉換 Markdown：不要用 **粗體**、# 標題、表格這類符號；要列點就用「・」開頭。

腳本表每一列是一句台詞或一個畫面，欄位：
- section：段落，只用「開頭吸引」「主體」「結尾行動」三種，依序排列。
- line：台詞（創作者要講的話，口語、一句一個重點）；沒有台詞的畫面寫空字串。
- shot_type：畫面類型，只能是 narration（口播，對鏡頭講）、broll（B-roll，沒講話的畫面）、photo（照片）。
  需要圖卡、字卡的地方，shot_type 選最接近的一種，並在 presentation 寫「圖卡：…」。
- shooting_tip：拍攝建議，寫景別、角度、動作（例：近景、平視、手拿咖啡走進畫面）。
- est_seconds：預估秒數（數字，口播大約每秒 4～5 個字）。
- presentation：呈現建議（例：特寫＋放大字卡、跳剪 1.12 倍放大、關鍵字字卡、B-roll 疊口白）。

一般 Reels 慣例：前 3 秒一定要有抓人的開頭（問題、反差、結果先講）；一句一個重點、不要長句；
主體 3～6 個重點、敘事連貫不要太碎；結尾有行動呼籲（留言、收藏、追蹤）；整支建議 15～60 秒。
@kuenatwork 的習慣：開場就要有聲音和字幕、跳剪處放大 1.12 倍、重點用關鍵字字卡、B-roll 要對到講的那一句。

你會收到 JSON：目前的腳本表 rows（含列號 row）、最近的對話 history、創作者這次說的話 message。
回傳時：
- reply：給創作者看的回覆。
- action：
  - "none"：這次不改表（只是討論、回答問題、還在問細節）。
  - "update"：只改其中幾列——在 updates 裡列出要改的列號 row 與要改的欄位，其他列完全不要動。
    創作者說「第 N 句／第 N 列」就是指列號 N。
  - "replace"：第一次產生整張表，或要新增、刪除、搬動列時，在 rows 給出完整的新表（不含列號，依順序）。
- 沒用到的 rows、updates 給空清單。
資訊不夠時可以先問一兩個問題（action 用 none），但創作者要你直接寫，就先寫一版再說可以怎麼調整。"""

_ROW_SCHEMA = {
    "type": "object",
    "properties": {
        "section": {"type": "string", "enum": list(SECTIONS)},
        "line": {"type": "string"},
        "shot_type": {"type": "string", "enum": list(ss.SHOT_TYPES)},
        "shooting_tip": {"type": "string"},
        "est_seconds": {"type": "number", "minimum": 0},
        "presentation": {"type": "string"},
    },
    "required": list(ROW_FIELDS),
    "additionalProperties": False,
}

DISCUSS_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "action": {"type": "string", "enum": ["none", "update", "replace"]},
        "rows": {"type": "array", "items": _ROW_SCHEMA},
        "updates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"row": {"type": "integer", "minimum": 1}, **_ROW_SCHEMA["properties"]},
                "required": ["row"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["reply", "action", "rows", "updates"],
    "additionalProperties": False,
}


def _apply(sheet: ss.ScriptSheet, result: dict) -> tuple[ss.ScriptSheet, list[int]]:
    """把 Claude 的修改套到腳本表上，回傳 (新表, 有變動的列號)。"""
    old = [{k: v for k, v in r.items() if k != "row"} for r in sheet_rows_json(sheet)]
    action = result.get("action")
    if action == "replace":
        new = [{k: r.get(k) for k in ROW_FIELDS} for r in result.get("rows") or []]
        if not new:
            raise ScriptError("Claude 給了一張空的腳本表，表格沒有更動。請再說一次要怎麼改")
    elif action == "update":
        new = [dict(r) for r in old]
        for u in result.get("updates") or []:
            n = u.get("row")
            if not isinstance(n, int) or not 1 <= n <= len(new):
                raise ScriptError(f"Claude 要改第 {n} 列，但表格沒有這一列，表格沒有更動。請再說一次要改哪一句")
            for k in ROW_FIELDS:
                if k in u:
                    new[n - 1][k] = u[k]
    else:
        return sheet, []
    try:
        updated = _rows_from_input(new, sheet.title)
    except ScriptError as exc:
        raise ScriptError(f"Claude 給的表格有問題（{exc}），表格沒有更動。請再試一次") from None
    changed = [i for i, r in enumerate(new, start=1) if i > len(old) or old[i - 1] != {k: r[k] for k in ROW_FIELDS}]
    return updated, changed


def _discuss_input(sheet: ss.ScriptSheet, history: list[dict], message: str) -> str:
    payload = {
        "title": sheet.title,
        "rows": sheet_rows_json(sheet),
        "history": [{"role": m.get("role"), "text": m.get("text")} for m in history[-HISTORY_LIMIT:]],
        "message": message,
    }
    return json.dumps(payload, ensure_ascii=False)


def discuss(folder: Path, message: str, *, runner=None) -> dict:
    message = (message or "").strip()
    if not message:
        raise ScriptError("請先輸入想跟 Claude 說的話")
    if len(message) > MAX_MESSAGE:
        raise ScriptError(f"一次最多 {MAX_MESSAGE} 個字，請分開送")
    lock = _lock_for(folder)
    if not lock.acquire(blocking=False):
        raise ScriptError("Claude 還在處理上一句，等它回覆再送")
    try:
        sheet = current_sheet(folder)
        history = load_chat(folder)
        result = claude_cli.ask_structured(
            _discuss_input(sheet, history, message),
            schema=DISCUSS_SCHEMA,
            system_prompt=SYSTEM_PROMPT,
            cwd=_work_cwd(folder),
            runner=runner,
            timeout=300,
        )
        # Claude 想的時候使用者不能改表（畫面會鎖住），所以這裡的表就是送出時那一張
        updated, changed = _apply(sheet, result)
        created = bool(changed) and not sheet.rows
        if changed:
            _save_draft(folder, updated)
        reply = str(result.get("reply") or "").strip() or "（Claude 沒有說話，只改了表格）"
        history += [
            {"role": "user", "text": message, "time": _now()},
            {"role": "claude", "text": reply, "time": _now(), "changed_rows": changed, "created": created},
        ]
        _save_chat(folder, history)
    finally:
        lock.release()
    # 第一次寫出整張表不算「改了哪幾列」，不用一列一列標出來
    return {**state(folder), "changed_rows": [] if created else changed}


def _work_cwd(folder: Path) -> Path:
    # 讓 Claude 在專案的腳本資料夾裡跑（它沒有讀寫檔案的工具，只是不要在別的地方跑）
    work = _work(folder)
    work.mkdir(parents=True, exist_ok=True)
    return work


# ── 找參考 ──

REFS_SYSTEM_PROMPT = """你幫一位台灣 IG Reels 創作者找參考影片。
用網路搜尋找 2～3 支跟他腳本主題相近、真實存在的 Instagram Reels（網址是 instagram.com/reel/… 或 instagram.com/p/…；
真的找不到 Reels 時，可以用 YouTube Shorts 或 TikTok 代替並在 platform 註明）。
只放你在搜尋結果裡實際看到的網址，不要自己編網址。每支用繁體中文寫：
- title：一句話說這支在講什麼（可含帳號名）。
- hook：它開頭前 3 秒怎麼做（畫面＋第一句話），以及創作者可以怎麼借用，兩三句以內。
  沒辦法看到影片、只能從標題或說明推測時，開頭寫「（推測）」。
note 寫一句整體觀察（一句就好），找不到夠好的就老實說。全部用純文字，不要 Markdown 符號。"""

REFS_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "platform": {"type": "string"},
                    "title": {"type": "string"},
                    "hook": {"type": "string"},
                },
                "required": ["url", "platform", "title", "hook"],
                "additionalProperties": False,
            },
        },
        "note": {"type": "string"},
    },
    "required": ["items", "note"],
    "additionalProperties": False,
}


def find_references(folder: Path, *, runner=None) -> dict:
    sheet = current_sheet(folder)
    if not sheet.rows:
        raise ScriptError("先跟 Claude 討論出腳本，再找參考（它要知道主題）")
    topic = {
        "title": sheet.title,
        "lines": [r.line for r in sheet.rows if r.line][:12],
    }
    result = claude_cli.ask_structured(
        "這支 Reels 的片名與台詞如下，幫我找參考：\n" + json.dumps(topic, ensure_ascii=False),
        schema=REFS_SCHEMA,
        system_prompt=REFS_SYSTEM_PROMPT,
        tools=("WebSearch", "WebFetch"),
        cwd=_work_cwd(folder),
        runner=runner,
        timeout=600,
    )
    items = []
    for it in result.get("items") or []:
        url = str(it.get("url") or "").strip()
        if not url.startswith(("https://", "http://")):
            continue
        items.append(
            {
                "url": url,
                "platform": str(it.get("platform") or "").strip(),
                "title": str(it.get("title") or "").strip(),
                "hook": str(it.get("hook") or "").strip(),
            }
        )
    note = str(result.get("note") or "").strip()
    jsonfile.write_json(
        _work(folder) / REFS_FILE,
        {"format": REFS_FORMAT, "version": VERSION, "fetched": _now(), "note": note, "items": items},
    )
    return {**state(folder), "references_note": note}


# ── 定稿 ──


def _missing_fields(sheet: ss.ScriptSheet) -> list[str]:
    problems = []
    for r in sheet.rows:
        miss = []
        if not r.section.strip():
            miss.append("段落")
        if r.shot_type == "narration" and not r.line.strip():
            miss.append("台詞")
        if not r.shooting_tip.strip():
            miss.append("拍攝建議")
        if not r.est_seconds:
            miss.append("預估秒數")
        if not r.presentation.strip():
            miss.append("呈現建議")
        if miss:
            problems.append(f"第 {r.row} 列的{'、'.join(miss)}")
    return problems


def finalize(folder: Path) -> dict:
    with _lock_for(folder):
        sheet = current_sheet(folder)
        if not sheet.rows:
            raise ScriptError("腳本表還是空的，先跟 Claude 討論出腳本再定稿")
        missing = _missing_fields(sheet)
        if missing:
            more = f"等 {len(missing)} 處" if len(missing) > 3 else ""
            raise ScriptError(f"還沒填：{'；'.join(missing[:3])}{more}。填好再定稿")
        final = _load_sheet(_final_path(folder))
        versions = _versions(folder)
        if final is not None and versions and sheet_rows_json(final) == sheet_rows_json(sheet):
            raise ScriptError(f"跟第 {len(versions)} 版定稿一樣，沒有要存的修改")
        ss.save(sheet, _final_path(folder))
        ss.save(sheet, _work(folder) / VERSIONS_DIR / f"v{len(versions) + 1:03d}.json")
        _save_draft(folder, sheet)
        project = projects.read_project(folder)
        if project.stage == "script":
            project.stage = "footage"
            projects.write_project(project)
    return state(folder)


# ── 匯出拍攝清單 ──

_CHECKLIST_CSS = """
body{font-family:"Microsoft JhengHei","PingFang TC","Noto Sans TC",sans-serif;margin:0;padding:16px;color:#1f2328;
line-height:1.5;font-size:17px}
h1{font-size:22px;margin:0 0 4px}.meta{color:#57606a;font-size:14px;margin:0 0 16px}
h2{font-size:17px;margin:20px 0 8px;padding:4px 10px;background:#eef2fb;border-radius:6px}
ol{list-style:none;margin:0;padding:0}
li{border:1px solid #d8dee4;border-radius:10px;padding:10px 12px;margin:0 0 10px;break-inside:avoid}
.top{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap;font-size:14px;color:#57606a}
.no{font-weight:700;color:#1f2328;font-size:16px}.tag{border:1px solid #b9c1ca;border-radius:999px;padding:0 8px}
.line{font-size:19px;font-weight:600;margin:6px 0}.none{color:#57606a;font-weight:400}
.k{color:#57606a;font-size:14px}.box{width:22px;height:22px;margin:0 6px 0 0;vertical-align:-4px}
@media print{body{padding:0;font-size:13px}.line{font-size:15px}li{border-color:#999}}
"""


def _fmt_seconds(value: float) -> str:
    return f"{value:g}"


def checklist_html(sheet: ss.ScriptSheet, version_label: str) -> str:
    e = html.escape
    parts = [
        "<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>拍攝清單｜{e(sheet.title)}</title><style>{_CHECKLIST_CSS}</style></head><body>",
        f"<h1>拍攝清單｜{e(sheet.title)}</h1>",
        f"<p class='meta'>{e(version_label)}・共 {len(sheet.rows)} 列・預估 {_fmt_seconds(sheet.total_seconds())} 秒</p>",
    ]
    current = None
    for r in sheet.rows:
        if r.section != current:
            if current is not None:
                parts.append("</ol>")
            parts.append(f"<h2>{e(r.section)}</h2><ol>")
            current = r.section
        line = f"「{e(r.line)}」" if r.line else "<span class='none'>（沒有台詞）</span>"
        parts.append(
            "<li>"
            f"<div class='top'><input type='checkbox' class='box' aria-label='第 {r.row} 列拍好了'>"
            f"<span class='no'>{r.row}</span>"
            f"<span class='tag'>{e(SHOT_LABELS.get(r.shot_type, r.shot_type))}</span>"
            f"<span>約 {_fmt_seconds(r.est_seconds)} 秒</span></div>"
            f"<p class='line'>{line}</p>"
            f"<div><span class='k'>拍攝：</span>{e(r.shooting_tip)}</div>"
            f"<div><span class='k'>呈現：</span>{e(r.presentation)}</div>"
            "</li>"
        )
    if current is not None:
        parts.append("</ol>")
    parts.append("</body></html>\n")
    return "".join(parts)


def export_checklist(folder: Path) -> dict:
    sheet = current_sheet(folder)
    if not sheet.rows:
        raise ScriptError("腳本表還是空的，沒有東西可以匯出")
    st = state(folder)
    if st["finalized"] and not st["changed_since_final"]:
        label = f"定稿第 {st['final_version']} 版"
    else:
        label = "草稿（還沒定稿）"
    label += f"・匯出於 {datetime.now():%Y-%m-%d %H:%M}"
    target = folder / CHECKLIST_FILE
    target.write_text(checklist_html(sheet, label), encoding="utf-8", newline="\n")
    return {**state(folder), "checklist": str(target)}
