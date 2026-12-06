"""多版本與輸出 mp4（LK-06）。

同一份內容（同樣的句子、同樣的重錄選擇與字幕修改）做出三個版本，差在開場句、節奏、字幕樣式：
- A 基準：跟剪輯頁那一版一模一樣（直接複製 edit_list.json），@kuenatwork 字幕。
- B 換開場、節奏緊湊：Claude 從腳本裡挑一句最抓人的搬到最前面；句子中間超過 0.25 秒的停頓都剪。
- C 保留停頓、換字幕樣式：句子中間 1 秒以內的停頓留著、每句講完多留一點換氣；黃字黑底框字幕。

每個版本各存一份剪輯清單（`versions/<代號>.edit_list.json`），各自跑一次二次驗證（LK-05），
驗證結果存在 `verify/<代號>.edit_list.json`，不會跟剪輯頁那份混在一起。
剪輯頁的 `edit_list.json` 只讀不寫。挑定一版後輸出 1080×1920 的 mp4 到 `export/mp4/`。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from kuencut import cards, claude_cli, cutting, jsonfile, render
from kuencut.formats import edit_list as edit_list_fmt
from kuencut.jsonfile import FormatError
from kuencut.verify import engine, report

DIRNAME = "versions"
META = "versions/versions.json"
META_FORMAT = "kuencut.versions"
META_VERSION = 1
EXPORT_DIR = ("export", "mp4")
FINAL_SIZE = (1080, 1920)
IDS = ("A", "B", "C")

TIGHT = cutting.Pacing(max_pause=0.25, sure_pause=0.25, use_habits=False)
LOOSE = cutting.Pacing(max_pause=1.0, sure_pause=1.0, row_tail=0.25)

DEFAULT_SUITS = {
    "A": "想維持平常的風格，最穩的選擇",
    "B": "想讓開頭更抓人、節奏更快，給習慣快速滑的觀眾",
    "C": "內容需要消化、想讓觀眾跟上，或想讓字幕更醒目",
}

Progress = Callable[[str, float], None]
Asker = Callable[..., dict]


class VersionError(Exception):
    """給使用者看的白話錯誤。"""


@dataclass
class Version:
    id: str  # A｜B｜C
    name: str
    diffs: list[str]  # 這版跟 A 差在哪（白話）
    suits: str  # 這版適合什麼情況
    style: str  # render.STYLES 的鍵
    duration: float = 0.0
    edit_list: str = ""  # 相對專案資料夾
    preview: str = ""

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class Meta:
    created: str
    base_hash: str  # 產生版本當時 edit_list.json 的指紋；剪輯頁改過就是「舊的」
    claude_error: str = ""
    versions: list[Version] = field(default_factory=list)


def edit_list_name(vid: str) -> str:
    return f"{DIRNAME}/{vid}.edit_list.json"


def preview_name(vid: str) -> str:
    return f"{DIRNAME}/{vid}.preview.mp4"


# ── 存檔 ──


def load_meta(folder: Path) -> Meta | None:
    path = Path(folder) / META
    if not path.exists():
        return None
    try:
        data = jsonfile.read_json(path)
        if data.get("format") != META_FORMAT or data.get("version") != META_VERSION:
            return None
        return Meta(created=data["created"], base_hash=data["base_hash"], claude_error=data.get("claude_error", ""),
                    versions=[Version(**v) for v in data["versions"]])
    except (FormatError, KeyError, TypeError, AttributeError):
        return None


def save_meta(folder: Path, meta: Meta) -> None:
    jsonfile.write_json(Path(folder) / META, {
        "format": META_FORMAT, "version": META_VERSION, "created": meta.created, "base_hash": meta.base_hash,
        "claude_error": meta.claude_error, "versions": [v.to_json() for v in meta.versions],
    })


def base_hash(folder: Path) -> str:
    """剪輯頁那一版的指紋：剪輯清單，加上圖卡（LK-10；有圖卡才算，沒有圖卡的片指紋跟以前一樣）。"""
    h = report.file_hash(Path(folder) / edit_list_fmt.FILENAME)
    try:
        cs = cards.load(folder)
    except FormatError:
        cs = None
    if cs is not None and cs.cards:
        raw = json.dumps(cards.to_dict(cs)["cards"], ensure_ascii=False, sort_keys=True)
        h += "+" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return h


def is_stale(folder: Path, meta: Meta) -> bool:
    """剪輯頁在產生版本之後又剪過、改過圖卡（或剪輯清單不見了）。"""
    base = Path(folder) / edit_list_fmt.FILENAME
    return not base.exists() or base_hash(folder) != meta.base_hash


def get_version(folder: Path, vid: str) -> Version:
    meta = load_meta(folder)
    v = next((v for v in meta.versions if v.id == vid), None) if meta else None
    if v is None:
        raise VersionError("找不到這個版本，請重新產生版本")
    return v


# ── 請 Claude 挑開場句、寫每版適合什麼情況 ──

SCHEMA = {
    "type": "object",
    "properties": {
        "hook_row": {"type": "integer", "description": "要搬到最前面當開場的那一列的列號"},
        "hook_reason": {"type": "string", "description": "為什麼這句適合當開場（20 字以內）"},
        "suits_a": {"type": "string"},
        "suits_b": {"type": "string"},
        "suits_c": {"type": "string"},
    },
    "required": ["hook_row", "hook_reason", "suits_a", "suits_b", "suits_c"],
}

SYSTEM = (
    "你是 Instagram Reels 的剪輯顧問。使用者會給你一支短影片的口播腳本（每列有列號），"
    "以及三個版本的做法。請從腳本裡挑一句最能在前 3 秒抓住觀眾的句子當新的開場，"
    "不能挑第一句（那本來就是開場）。另外各用一句話（25 字以內）寫三個版本各適合什麼情況。"
    "全部用繁體中文、白話、不用術語。"
)


def build_prompt(rows: list[tuple[int, str]]) -> str:
    lines = "\n".join(f"第 {n} 列：{text}" for n, text in rows)
    return (
        f"腳本（照順序）：\n{lines}\n\n"
        "三個版本：\n"
        "A 基準：照腳本順序，平常的節奏，白字黑邊字幕。\n"
        "B 換開場、節奏緊湊：把你挑的那句搬到最前面，句子中間的停頓都剪掉。\n"
        "C 保留停頓、換字幕樣式：照腳本順序，留著停頓與換氣，黃字黑底框字幕。\n"
    )


def _ask_claude(folder: Path, rows: list[tuple[int, str]], asker: Asker | None) -> tuple[dict | None, str]:
    """回傳 (Claude 的建議, 沒拿到時的白話原因)。同樣的腳本不重問（存在 versions/claude-<指紋>.json）。"""
    prompt = build_prompt(rows)
    key = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
    cache = Path(folder) / DIRNAME / f"claude-{key}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8")), ""
        except ValueError:
            pass
    try:
        reply = (asker or claude_cli.ask_structured)(prompt, schema=SCHEMA, system_prompt=SYSTEM, cwd=folder,
                                                     timeout=300)
    except claude_cli.ClaudeError as exc:
        return None, f"這次沒拿到 Claude 的建議（{exc.status.message}），B 版的開場沒有換"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
    return reply, ""


def _short(text: str, n: int = 14) -> str:
    text = text.strip().rstrip("，。")
    return text if len(text) <= n else text[:n] + "…"


def _duration(el: edit_list_fmt.EditList) -> float:
    return round(el.frames_to_seconds(max(c.timeline_out for c in el.clips)), 1)


def _than_a(d: float, a: float) -> str:
    diff = round(d - a, 1)
    if abs(diff) < 0.1:
        return f"全長 {d:.1f} 秒，跟 A 一樣"
    return f"全長 {d:.1f} 秒，比 A {'短' if diff < 0 else '長'} {abs(diff):.1f} 秒"


# ── 產生版本 ──


def generate(folder: Path, progress: Progress | None = None, home: Path | None = None, *,
             asker: Asker | None = None, verify: Callable | None = None, render_previews: bool = True) -> dict:
    """產生 A／B／C 三個版本：剪輯清單、預覽影片、各自的二次驗證。剪輯頁的 edit_list.json 不動。"""
    folder = Path(folder)
    say = progress or (lambda msg, frac: None)
    base = folder / edit_list_fmt.FILENAME
    if not base.exists():
        raise VersionError("還沒有剪輯結果，先到「剪輯」按「開始剪輯」")
    try:
        base_el = edit_list_fmt.load(base)
    except FormatError as exc:
        raise VersionError(f"剪輯清單讀不了：{exc}") from None
    if not base_el.clips:
        raise VersionError("剪輯清單是空的，沒有東西可以做版本")
    first_hash = base_hash(folder)

    say("讀逐字稿與聲音", 0.02)
    try:
        inp = cutting.load_inputs(folder, home)
    except cutting.CutError as exc:
        raise VersionError(str(exc)) from None

    # 開場能挑的列：A 裡真的有剪進去的口播列，照出現順序
    order: list[int] = []
    for c in sorted((c for c in base_el.clips if c.track == "narration"), key=lambda c: c.timeline_in):
        if c.script_row is not None and c.script_row not in order:
            order.append(c.script_row)
    lines = {r.row: r.line for r in inp.sheet.rows}
    rows = [(n, lines.get(n, "")) for n in order]

    say("請 Claude 挑開場句", 0.06)
    advice, claude_error = _ask_claude(folder, rows, asker)
    hook = None
    hook_reason = ""
    if advice is not None:
        try:
            pick = int(advice.get("hook_row"))
        except (TypeError, ValueError):
            pick = None
        if pick in order[1:]:
            hook, hook_reason = pick, str(advice.get("hook_reason", "")).strip()
        else:
            claude_error = "Claude 挑的開場句不在這支片裡，B 版的開場沒有換"
    suits = dict(DEFAULT_SUITS)
    if advice is not None:
        for vid in suits:
            text = str(advice.get(f"suits_{vid.lower()}", "")).strip()
            if text:
                suits[vid] = text

    (folder / DIRNAME).mkdir(parents=True, exist_ok=True)
    for vid in IDS:  # 舊的預覽先拿掉，免得新版本配到舊影片
        (folder / preview_name(vid)).unlink(missing_ok=True)
    a_dur = _duration(base_el)

    # A：跟剪輯頁一模一樣
    shutil.copyfile(base, folder / edit_list_name("A"))
    a = Version("A", "A 基準", [
        "跟「剪輯」頁那一版一樣：照腳本順序、停頓超過 0.4 秒剪掉",
        f"字幕：{render.STYLE_NAMES['house']}",
        f"全長 {a_dur:.1f} 秒",
    ], suits["A"], "house", a_dur)

    say("排 B 版：換開場、節奏緊湊", 0.1)
    el_b = cutting.assemble(inp, TIGHT, hook)[0]
    edit_list_fmt.save(el_b, folder / edit_list_name("B"))
    b_dur = _duration(el_b)
    if hook is not None:
        opening = f"開場改成第 {hook} 列「{_short(lines.get(hook, ''))}」" + (f"（{hook_reason}）" if hook_reason else "")
    else:
        opening = "開場沒有換，跟 A 一樣"
    b = Version("B", "B 換開場・節奏緊湊" if hook is not None else "B 節奏緊湊", [
        opening,
        "句子中間超過 0.25 秒的停頓都剪掉（A 要超過 0.4 秒才剪）",
        "字幕：同 A",
        _than_a(b_dur, a_dur),
    ], suits["B"], "house", b_dur)

    say("排 C 版：保留停頓、換字幕樣式", 0.14)
    el_c = cutting.assemble(inp, LOOSE)[0]
    edit_list_fmt.save(el_c, folder / edit_list_name("C"))
    c_dur = _duration(el_c)
    c = Version("C", "C 保留停頓・換字幕樣式", [
        "句子中間 1 秒以內的停頓都留著（A 超過 0.4 秒就剪），每句講完多留 0.25 秒換氣",
        f"字幕：{render.STYLE_NAMES['box']}",
        _than_a(c_dur, a_dur),
    ], suits["C"], "box", c_dur)

    versions = [a, b, c]
    for v in versions:
        v.edit_list = edit_list_name(v.id)
    # 先存一次：預覽或驗證中途失敗，剪輯清單與說明也看得到
    meta = Meta(created=datetime.now().isoformat(timespec="seconds"), base_hash=first_hash,
                claude_error=claude_error, versions=versions)
    save_meta(folder, meta)

    if render_previews:
        span = 0.5 / len(versions)
        for k, v in enumerate(versions):
            start = 0.18 + k * span
            label = f"做 {v.id} 版的預覽影片"
            say(label, start)
            el = edit_list_fmt.load(folder / v.edit_list)
            render.preview(folder, el, lambda f, s=start, lb=label: say(lb, s + span * f),
                           out=preview_name(v.id), style=v.style)
            v.preview = preview_name(v.id)
            save_meta(folder, meta)

    run = verify or engine.run_verification
    failed = []
    for k, v in enumerate(versions):
        start = 0.7 + k * 0.1
        say(f"驗證 {v.id} 版", start)
        try:
            run(folder, v.edit_list, progress=lambda msg, vid=v.id, s=start: say(f"驗證 {vid} 版：{msg}", s))
        except engine.VerifyError as exc:
            failed.append(f"{v.id} 版：{exc}")
    say("完成", 1.0)
    if failed:  # 版本都做好了，只是有版本沒驗成：畫面上那一版會顯示「還沒驗證」
        raise VersionError("版本做好了，但有版本沒驗證成功（" + "；".join(failed) + "），可以按那一版的「重新驗證」")
    return {"versions": [v.to_json() for v in versions]}


def refresh_preview(folder: Path, vid: str, progress: Progress | None = None) -> None:
    """按了「修正」之後重做那一版的預覽（字幕燒在畫面上，不重做就還是修正前的）。"""
    folder = Path(folder)
    v = get_version(folder, vid)
    say = progress or (lambda msg, frac: None)
    el = edit_list_fmt.load(folder / v.edit_list)
    label = f"重做 {vid} 版的預覽影片"
    render.preview(folder, el, lambda f: say(label, 0.05 + 0.6 * f), out=preview_name(vid), style=v.style)
    meta = load_meta(folder)
    for m in meta.versions:
        if m.id == vid:
            m.preview = preview_name(vid)
            m.duration = _duration(el)
    save_meta(folder, meta)


def verify_one(folder: Path, vid: str, progress: Progress | None = None, verify: Callable | None = None) -> dict:
    v = get_version(folder, vid)
    say = progress or (lambda msg, frac: None)
    try:
        (verify or engine.run_verification)(Path(folder), v.edit_list,
                                            progress=lambda msg: say(f"驗證 {vid} 版：{msg}", 0.7))
    except engine.VerifyError as exc:
        raise VersionError(str(exc)) from None
    return {"version": vid}


# ── 輸出 mp4 ──


def _safe_name(title: str) -> str:
    name = "".join(ch for ch in title if ch not in '<>:"/\\|?*\'' and ord(ch) >= 32).strip().rstrip(". ")
    return name[:60] or "kuencut"


def export_mp4(folder: Path, vid: str, title: str, progress: Progress | None = None,
               now: datetime | None = None) -> dict:
    """輸出 1080×1920 的 mp4（字幕燒進畫面）到 export/mp4/，檔名帶版本與時間，不覆蓋舊檔。"""
    folder = Path(folder)
    say = progress or (lambda msg, frac: None)
    v = get_version(folder, vid)
    try:
        el = edit_list_fmt.load(folder / v.edit_list)
    except FormatError as exc:
        raise VersionError(f"這個版本的剪輯清單讀不了：{exc}") from None
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    name = f"{_safe_name(title or folder.name)}_{vid}版_{stamp}"
    rel = Path(*EXPORT_DIR, f"{name}.mp4")
    n = 2
    while (folder / rel).exists():
        rel = Path(*EXPORT_DIR, f"{name}_{n}.mp4")
        n += 1
    label = f"輸出 {vid} 版 mp4"
    say(label, 0.02)
    render.preview(folder, el, lambda f: say(label, 0.02 + 0.97 * f), out=rel.as_posix(), size=FINAL_SIZE,
                   style=v.style)
    out = folder / rel
    return {"version": vid, "file": str(out), "folder": str(out.parent), "label": rel.as_posix()}


def status(folder: Path) -> dict:
    """畫面要的：有沒有剪輯結果、版本說明、各版本的驗證結果。"""
    folder = Path(folder)
    out: dict = {"has_edit_list": (folder / edit_list_fmt.FILENAME).exists(), "meta": None, "versions": []}
    meta = load_meta(folder)
    if meta is None:
        return out
    out["meta"] = {"created": meta.created, "stale": is_stale(folder, meta), "claude_error": meta.claude_error}
    for v in meta.versions:
        r = report.load_report(folder, v.edit_list) if (folder / v.edit_list).exists() else None
        item = v.to_json()
        item["preview_ok"] = bool(v.preview) and (folder / v.preview).exists()
        item["report"] = {**asdict(r), "stale": report.is_stale(folder, r)} if r else None
        out["versions"].append(item)
    return out
