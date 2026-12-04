"""素材（LK-03）：匯入、轉逐字稿、對到腳本表、齊全檢查。

- 原始檔不搬、不改名、不改內容：只記位置、大小、修改時間。
- 剪輯用的是放在專案資料夾 media/ 裡的「工作檔」：影片轉成固定 30 格／秒（手機錄影每秒張數會浮動，
  不轉的話剪點會落在錯的那一格）、照片轉成 jpg。剪輯清單的素材路徑指向工作檔（要相對專案資料夾）。
- 素材清單存在專案資料夾的 kuencut-footage.json（kuencut 自己用的檔，不是共用格式）。
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path

from kuencut import jsonfile, matching, media, projects, transcribe
from kuencut.formats import script_sheet
from kuencut.jsonfile import FormatError

FILE = "kuencut-footage.json"
FORMAT_ID = "kuencut.footage"
VERSION = 1
MEDIA_DIR = "media"
TRANSCRIPT_DIR = "transcripts"
NARRATION_MIN_SECONDS = 15.0  # 有聲音而且至少這麼長的影片，先當口播（可以改）
KINDS = ("narration", "broll", "photo")
KIND_LABELS = {"narration": "口播", "broll": "B-roll", "photo": "照片"}

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class FootageError(Exception):
    """給使用者看的白話錯誤。"""


def project_lock(folder: Path) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(folder))
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


# ── 存檔 ──


def load(folder: Path) -> dict:
    path = Path(folder) / FILE
    if not path.exists():
        return {"format": FORMAT_ID, "version": VERSION, "items": [], "matches": {}}
    data = jsonfile.read_json(path)
    if not isinstance(data, dict) or data.get("format") != FORMAT_ID or data.get("version") != VERSION:
        raise FormatError("素材清單（kuencut-footage.json）看不懂")
    return data


def save(folder: Path, data: dict) -> None:
    jsonfile.write_json(Path(folder) / FILE, data)


def read_sheet(folder: Path) -> script_sheet.ScriptSheet | None:
    path = Path(folder) / script_sheet.FILENAME
    if not path.exists():
        return None
    return script_sheet.load(path)


def _key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _sig(path: Path) -> dict:
    st = path.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


# ── 匯入 ──


def collect(paths: list[str], project_folder: Path) -> tuple[list[Path], list[str]]:
    """把拖進來／選的檔案與資料夾展開成支援的素材檔。回傳（檔案, 略過的說明）。"""
    found: list[Path] = []
    skipped: list[str] = []
    own = _key(project_folder)
    for raw in paths:
        p = Path(str(raw).strip().strip('"'))
        if not str(raw).strip():
            continue
        if not p.is_absolute():
            skipped.append(f"{raw}：要完整路徑")
            continue
        if p.is_dir():
            for root, dirs, files in os.walk(p):
                # 不掃專案資料夾自己（工作檔在裡面）、不掃隱藏與暫存資料夾
                dirs[:] = [d for d in dirs if not d.startswith((".", "_")) and _key(Path(root) / d) != own]
                for f in sorted(files):
                    fp = Path(root) / f
                    if fp.suffix.lower() in media.SUPPORTED_EXTS and not f.startswith("."):
                        found.append(fp)
        elif p.is_file():
            if p.suffix.lower() in media.SUPPORTED_EXTS:
                found.append(p)
            else:
                skipped.append(f"{p.name}：不支援這種檔案（支援 mp4、mov、jpg、png、heic）")
        else:
            skipped.append(f"{raw}：找不到")
    uniq: dict[str, Path] = {}
    for f in found:
        uniq.setdefault(_key(f), f)
    return list(uniq.values()), skipped


_ROW_HINT = re.compile(r"^(?:第)?(\d{1,3})(?:列)?[_\-\s.]")


def row_hint(name: str, sheet: script_sheet.ScriptSheet | None) -> int | None:
    """檔名開頭是列號（例：03_咖啡.mov、第3列 店門口.jpg）→ 放到那一列。"""
    m = _ROW_HINT.match(name)
    if not m or sheet is None:
        return None
    row = int(m.group(1))
    return row if any(r.row == row for r in sheet.rows) else None


def _next_id(data: dict) -> str:
    used = {it["id"] for it in data["items"]}
    n = 1
    while f"m{n:03d}" in used:
        n += 1
    return f"m{n:03d}"


Progress = Callable[[str, float], None]  # (現在在做什麼, 0～1)


def import_files(folder: Path, paths: list[str], progress: Progress | None = None, today: date | None = None) -> dict:
    """匯入素材（背景工作裡跑）。回傳 {"added": n, "skipped": [...]}。"""
    folder = Path(folder)
    progress = progress or (lambda msg, frac: None)
    sheet = read_sheet(folder)
    files, skipped = collect(paths, folder)
    with project_lock(folder):
        data = load(folder)
        known = {_key(it["original"]) for it in data["items"]}
    new = [f for f in files if _key(f) not in known]
    skipped += [f"{f.name}：已經匯入過" for f in files if _key(f) in known]
    if not new and not files:
        raise FootageError("沒有找到可以匯入的影片或照片（支援 mp4、mov、jpg、png、heic）")
    added: list[dict] = []
    for i, f in enumerate(new):
        base = i / max(len(new), 1)
        step = 1 / max(len(new), 1)
        progress(f"準備素材 {i + 1}／{len(new)}：{f.name}", base * 0.5)
        try:
            before = _sig(f)
            info = media.probe(f)
        except (OSError, media.MediaError) as exc:
            skipped.append(f"{f.name}：讀不出來（{exc}）")
            continue
        with project_lock(folder):
            data = load(folder)
            item_id = _next_id(data)
            data["items"].append({"id": item_id, "original": str(f), "name": f.name, "pending": True})
            save(folder, data)
        kind = "photo" if info.kind == "photo" else (
            "narration" if info.has_audio and info.duration >= NARRATION_MIN_SECONDS else "broll")
        ext = ".jpg" if kind == "photo" else ".mp4"
        working = f"{MEDIA_DIR}/{item_id}_{media.safe_stem(f.name)}{ext}"
        try:
            if kind == "photo":
                media.make_working_photo(f, folder / working)
            else:
                media.make_working_video(f, folder / working)
        except media.MediaError as exc:
            _drop(folder, item_id)
            skipped.append(f"{f.name}：轉成工作檔失敗（{exc}）")
            continue
        if _sig(f) != before:  # 防呆：原始檔一定不能被動到
            raise FootageError(f"原始檔在匯入時被改到了：{f}")
        item = {
            "id": item_id, "original": str(f), "name": f.name, **before, "kind": kind,
            "probe": info.to_json(), "working": working, "row": row_hint(f.name, sheet) if kind != "narration" else None,
            "transcript": None, "imported": (today or date.today()).isoformat(),
        }
        with project_lock(folder):
            data = load(folder)
            data["items"] = [item if it["id"] == item_id else it for it in data["items"]]
            save(folder, data)
        added.append(item)
        progress(f"準備素材 {i + 1}／{len(new)}：{f.name}", (base + step) * 0.5)
    transcribe_pending(folder, lambda msg, frac: progress(msg, 0.5 + frac * 0.45))
    progress("對照腳本表", 0.97)
    rematch(folder)
    _advance_stage(folder)
    progress("完成", 1.0)
    return {"added": len(added), "skipped": skipped}


STOCK_DIR = "stock"  # LK-09：上網找來的免費素材，原始檔下載到專案資料夾的這裡


def add_stock(folder: Path, path: Path, row: int, source: dict, today: date | None = None) -> dict:
    """LK-09：把下載好的免費素材放進專案、放到那一列（跟匯入一樣做工作檔，類型固定是 B-roll／照片）。

    source：{"provider", "provider_label", "author", "author_url", "page_url", "download_url"}，記住來源與作者。
    """
    folder = Path(folder)
    sheet = read_sheet(folder)
    if sheet is None or not any(r.row == row for r in sheet.rows):
        raise FootageError(f"腳本表沒有第 {row} 列")
    info = media.probe(path)
    kind = "photo" if info.kind == "photo" else "broll"  # 素材站的影片常有配樂，也不能被當成口播
    with project_lock(folder):
        data = load(folder)
        item_id = _next_id(data)
        data["items"].append({"id": item_id, "original": str(path), "name": path.name, "pending": True})
        save(folder, data)
    working = f"{MEDIA_DIR}/{item_id}_{media.safe_stem(path.name)}{'.jpg' if kind == 'photo' else '.mp4'}"
    try:
        if kind == "photo":
            media.make_working_photo(path, folder / working)
        else:
            media.make_working_video(path, folder / working)
    except media.MediaError:
        _drop(folder, item_id)
        raise
    item = {
        "id": item_id, "original": str(path), "name": path.name, **_sig(path), "kind": kind,
        "probe": info.to_json(), "working": working, "row": row, "transcript": None,
        "imported": (today or date.today()).isoformat(), "stock": dict(source),
    }
    with project_lock(folder):
        data = load(folder)
        data["items"] = [item if it["id"] == item_id else it for it in data["items"]]
        save(folder, data)
    _advance_stage(folder)
    return item


def _drop(folder: Path, item_id: str) -> None:
    with project_lock(folder):
        data = load(folder)
        data["items"] = [it for it in data["items"] if it["id"] != item_id]
        save(folder, data)


def transcribe_pending(folder: Path, progress: Progress) -> None:
    """還沒轉逐字稿的口播都轉一次。"""
    sheet = read_sheet(folder)
    prompt = transcribe.prompt_for([r.line for r in sheet.rows] if sheet else [])
    data = load(folder)
    todo = [it for it in data["items"] if it.get("kind") == "narration" and not it.get("transcript")]
    for i, it in enumerate(todo):
        label = f"轉逐字稿 {i + 1}／{len(todo)}：{it['name']}"
        progress(label, i / len(todo))
        cache = f"{TRANSCRIPT_DIR}/{it['id']}.json"
        transcribe.transcribe_cached(folder / it["working"], folder / cache, prompt,
                                     lambda f, i=i, label=label: progress(label, (i + f) / len(todo)))
        with project_lock(folder):
            data = load(folder)
            for x in data["items"]:
                if x["id"] == it["id"]:
                    x["transcript"] = cache
            save(folder, data)


def narration_words(folder: Path, data: dict) -> dict[str, list[transcribe.Word]]:
    """每支口播的逐字稿（對時的做法改過會自動重新對時；工作檔不見了就略過）。"""
    out: dict[str, list[transcribe.Word]] = {}
    for it in data["items"]:
        if it.get("kind") == "narration" and it.get("transcript"):
            src = folder / it["working"]
            if not src.exists():
                continue
            words = transcribe.load_cached(folder / it["transcript"], src)
            if words is None:
                words = transcribe.transcribe_cached(src, folder / it["transcript"])
            out[it["id"]] = words
    return out


def rematch(folder: Path) -> None:
    """重新把口播對到腳本表（匯入、改類型、腳本表改了之後）。"""
    sheet = read_sheet(folder)
    with project_lock(folder):
        data = load(folder)
        # 有台詞的列都要找口播（B-roll 列的台詞是畫外音，一樣要講）
        lines = sheet_lines(sheet)
        result = matching.match_rows(lines, narration_words(folder, data)) if lines else {}
        data["matches"] = {str(row): [t.to_json() for t in takes] for row, takes in result.items()}
        data["matched_lines"] = {str(k): v for k, v in lines.items()}  # 對的是哪一版台詞（腳本重新定稿就要重對）
        save(folder, data)


def sheet_lines(sheet: script_sheet.ScriptSheet | None) -> dict[int, str]:
    return {r.row: r.line for r in sheet.rows if r.line.strip()} if sheet else {}


def _advance_stage(folder: Path) -> None:
    """有腳本表、也有素材 → 專案進度推到「剪輯」（清單顯示素材已匯入）。不會往回退。"""
    try:
        p = projects.read_project(folder)
    except FormatError:
        return
    if read_sheet(folder) is None or not load(folder)["items"]:
        return
    if projects.STAGES.index(p.stage) < projects.STAGES.index("edit"):
        p.stage = "edit"
        projects.write_project(p)


# ── 修改 ──


def _find(data: dict, item_id: str) -> dict:
    for it in data["items"]:
        if it["id"] == item_id:
            return it
    raise FootageError("找不到這個素材，請重新整理")


def set_row(folder: Path, item_id: str, row: int | None) -> None:
    sheet = read_sheet(folder)
    if row is not None and (sheet is None or not any(r.row == row for r in sheet.rows)):
        raise FootageError(f"腳本表沒有第 {row} 列")
    with project_lock(folder):
        data = load(folder)
        it = _find(data, item_id)
        if it["kind"] == "narration":
            raise FootageError("口播會自動對到句子，不用指定列；要當 B-roll 用，先把類型改成 B-roll")
        it["row"] = row
        save(folder, data)


def set_kind(folder: Path, item_id: str, kind: str) -> bool:
    """改類型（口播／B-roll）。回傳是不是要轉逐字稿。"""
    if kind not in ("narration", "broll"):
        raise FootageError("類型只能改成口播或 B-roll")
    with project_lock(folder):
        data = load(folder)
        it = _find(data, item_id)
        if it["kind"] == "photo":
            raise FootageError("照片不能改成影片類型")
        if kind == "narration" and not it["probe"]["has_audio"]:
            raise FootageError("這支影片沒有聲音，不能當口播")
        it["kind"] = kind
        if kind == "narration":
            it["row"] = None
        save(folder, data)
    return kind == "narration" and not it.get("transcript")


def remove(folder: Path, item_id: str) -> None:
    """從專案拿掉（原始檔不動；刪掉 kuencut 自己做的工作檔與逐字稿）。

    LK-09：免費素材的原始檔是 kuencut 自己下載進專案 stock/ 的，一起刪掉。
    """
    with project_lock(folder):
        data = load(folder)
        it = _find(data, item_id)
        data["items"] = [x for x in data["items"] if x["id"] != item_id]
        save(folder, data)
    for rel in (it.get("working"), it.get("transcript")):
        if rel:
            (Path(folder) / rel).unlink(missing_ok=True)
    if it.get("stock"):
        orig = Path(it["original"]).resolve()
        if (Path(folder) / STOCK_DIR).resolve() in orig.parents:
            orig.unlink(missing_ok=True)


def relink(folder: Path, item_id: str, new_path: str) -> None:
    """素材被移走後重新指定位置。換成內容不同的檔（大小不同）會擋下，請改用匯入。"""
    p = Path(str(new_path).strip().strip('"'))
    if not p.is_absolute() or not p.is_file():
        raise FootageError(f"找不到這個檔案：{new_path}")
    with project_lock(folder):
        data = load(folder)
        it = _find(data, item_id)
        if p.stat().st_size != it["size"]:
            raise FootageError(f"這個檔案的大小跟原本的「{it['name']}」不一樣，不像同一個檔。要換素材請用匯入")
        it["original"] = str(p)
        it["name"] = p.name
        it.update(_sig(p))
        save(folder, data)


# ── 給畫面的狀態 ──


def _stock_json(src: dict | None) -> dict | None:
    if not src:
        return None
    return {k: src.get(k, "") for k in ("provider_label", "author", "author_url", "page_url", "candidate")}


def state(folder: Path) -> dict:
    """素材清單（含找不到的）與齊全檢查。"""
    folder = Path(folder)
    sheet_error = None
    try:
        sheet = read_sheet(folder)
    except FormatError as exc:
        sheet, sheet_error = None, str(exc)
    data = load(folder)
    busy = any(it.get("pending") for it in data["items"])  # 匯入還在跑：等它自己對
    if sheet and data["items"] and not busy and data.get("matched_lines") != {str(k): v for k, v in sheet_lines(sheet).items()}:
        rematch(folder)  # 匯入之後腳本又改過、重新定稿：照新的台詞重對一次
        data = load(folder)
    items = []
    for it in data["items"]:
        if it.get("pending"):
            continue
        orig = Path(it["original"])
        if not orig.exists():
            status = "missing"
        elif _sig(orig) != {"size": it["size"], "mtime_ns": it["mtime_ns"]}:
            status = "changed"
        else:
            status = "ok"
        items.append({
            "id": it["id"], "name": it["name"], "original": it["original"], "kind": it["kind"],
            "kind_label": KIND_LABELS[it["kind"]], "row": it["row"], "status": status,
            "duration": round(it["probe"]["duration"], 2), "vfr": it["probe"]["vfr"],
            "transcribed": bool(it.get("transcript")), "working": it["working"],
            "stock": _stock_json(it.get("stock")),
        })
    rows = []
    if sheet:
        names = {it["id"]: it["name"] for it in data["items"]}
        for r in sheet.rows:
            takes = data["matches"].get(str(r.row), [])
            assigned = [i["id"] for i in items if i["row"] == r.row]
            need_voice = bool(r.line.strip())
            need_visual = r.shot_type in ("broll", "photo")
            voice = matching.row_status([matching.Take(row=r.row, **t) for t in takes]) if need_voice else "shot"
            visual = ("shot" if assigned else "missing") if need_visual else "shot"
            st = "missing" if "missing" in (voice, visual) else ("unsure" if "unsure" in (voice, visual) else "shot")
            lacks = ([] if voice != "missing" else ["口播"]) + ([] if visual != "missing" else [KIND_LABELS[r.shot_type]])
            best = max(takes, key=lambda t: t["score"]) if takes else None
            rows.append({
                "row": r.row, "section": r.section, "line": r.line, "shot_type": r.shot_type,
                "shooting_tip": r.shooting_tip, "status": st, "lacks": lacks, "voice": voice,
                "takes": [{**t, "name": names.get(t["source"], t["source"])} for t in takes],
                "diff": matching.diff(r.line, best["spoken"]) if best and r.line.strip() else [],
                "assigned": assigned,
            })
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in ("shot", "unsure", "missing")}
    return {"has_sheet": sheet is not None, "sheet_error": sheet_error, "items": items, "rows": rows, "counts": counts}
