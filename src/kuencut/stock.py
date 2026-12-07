"""找免費素材（LK-09）：腳本表還缺畫面的列，上 Pixabay／Coverr 找免費可商用的影片或照片
（LK-15 拿掉 Pexels、加 Coverr；Coverr 只有影片）。

- 搜尋字由 Claude 依那一列的台詞、拍攝建議、呈現建議寫成英文（素材站用英文搜比較準），使用者可以改字重找。
- 每列給 3～5 個候選、直式優先；使用者挑一個才下載（不自動挑、不自動放）。
- 下載到專案資料夾的 stock/，之後走 footage.add_stock：跟匯入一樣做工作檔、放到那一列，剪輯與輸出不另寫規則。
- 金鑰存在本機設定資料夾（%APPDATA%\\kuencut\\stock-keys.json），不放專案資料夾；只填一家也能用。
- 連外只有兩家素材站：搜尋用它們的 API，下載只接受這兩家網域的 https 網址。
- Coverr 免費金鑰的規定：候選要標「Video by 作者 on Coverr」；挑了要回報一次下載（用它的下載網址抓檔就算數）。
- 候選清單存在專案資料夾的 kuencut-stock.json（kuencut 自己用的檔），重開畫面還看得到。

測試把 HTTP_GET、DOWNLOAD、WRITE_QUERIES 換成假的，不打真的網站、不問 Claude。
"""

from __future__ import annotations

import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from kuencut import claude_cli, footage, jsonfile, projects
from kuencut.formats import script_sheet
from kuencut.jsonfile import FormatError

FILE = "kuencut-stock.json"
FORMAT_ID = "kuencut.stock"
VERSION = 1
KEYS_FILE = "stock-keys.json"
PROVIDERS = ("pixabay", "coverr")
# 拿掉的素材站（Pexels）留著名字：舊專案已挑進來的素材照樣顯示「免費素材・Pexels」
LABELS = {"pixabay": "Pixabay", "coverr": "Coverr", "pexels": "Pexels"}
SIGNUP = {"pixabay": "https://pixabay.com/api/docs/", "coverr": "https://coverr.co/developers"}
MAX_CANDIDATES = 5
PER_PAGE = 8  # 每家每次多拿幾個，才挑得出直式的
TIMEOUT = 20
MAX_DOWNLOAD_BYTES = 400 * 1024 * 1024
ALLOWED_HOSTS = ("pixabay.com", "coverr.co")
UA = "kuencut (personal Reels editor)"
NO_KEYS = "還沒填素材站金鑰：先按「素材站金鑰」貼上 Pixabay 或 Coverr 的免費金鑰（填一家就能用）"


class StockError(Exception):
    """給使用者看的白話錯誤。"""


class ProviderError(Exception):
    """某一家素材站出問題（kind：key｜limit｜network｜other），message 是白話。"""

    def __init__(self, provider: str, kind: str, message: str):
        super().__init__(message)
        self.provider = provider
        self.kind = kind


# ── 金鑰（本機設定，不放專案資料夾） ──


def _keys_path(home: Path | None) -> Path:
    return Path(home or projects.app_home()) / KEYS_FILE


def load_keys(home: Path | None = None) -> dict[str, str]:
    path = _keys_path(home)
    if not path.exists():
        return {}
    try:
        data = jsonfile.read_json(path)
    except FormatError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {p: str(data.get(p) or "").strip() for p in PROVIDERS if str(data.get(p) or "").strip()}


def save_keys(home: Path | None, keys: dict) -> dict[str, str]:
    """存金鑰。送空字串＝清掉那一家；沒送的那一家不動。"""
    cur = load_keys(home)
    for p in PROVIDERS:
        if p in keys:
            val = str(keys.get(p) or "").strip()
            if len(val) > 200 or any(c.isspace() for c in val):
                raise StockError(f"{LABELS[p]} 的金鑰格式看起來不對（中間不能有空白），請重新複製一次")
            if val:
                cur[p] = val
            else:
                cur.pop(p, None)
    jsonfile.write_json(_keys_path(home), cur)
    return cur


def keys_status(home: Path | None = None) -> dict:
    """給畫面：哪一家填了（只給最後 4 碼，不把整把金鑰送回畫面）。"""
    keys = load_keys(home)
    return {p: {"set": p in keys, "hint": ("…" + keys[p][-4:]) if p in keys else "", "label": LABELS[p],
                "signup": SIGNUP[p]} for p in PROVIDERS}


# ── 連外（測試換成假的） ──


def _http_get(url: str, headers: dict) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **headers})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310  只會是兩家素材站的 https 網址
        return resp.read()


def _download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as fh:  # noqa: S310  已檢查網域
        got = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            got += len(chunk)
            if got > MAX_DOWNLOAD_BYTES:
                raise StockError("這個檔案太大了（超過 400MB），請換一個候選")
            fh.write(chunk)


HTTP_GET: Callable[[str, dict], bytes] = _http_get
DOWNLOAD: Callable[[str, Path], None] = _download


def _get_json(provider: str, url: str, headers: dict) -> dict:
    label = LABELS[provider]
    try:
        raw = HTTP_GET(url, headers)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403) or (provider == "pixabay" and exc.code == 400):
            raise ProviderError(provider, "key", f"{label} 的金鑰不對，請按「素材站金鑰」重新貼一次") from None
        if exc.code == 429:
            raise ProviderError(provider, "limit", f"{label} 這段時間找太多次了，等一小時再找（或先用另一家）") from None
        raise ProviderError(provider, "other", f"{label} 暫時有問題（錯誤 {exc.code}），等一下再試") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ProviderError(provider, "network", f"連不上 {label}，請確認電腦有連上網路") from None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        raise ProviderError(provider, "other", f"{label} 回來的資料看不懂，等一下再試")
    return data


# ── 兩家素材站 → 統一的候選格式 ──


def _cand(provider: str, kind: str, sid, *, width, height, thumb: str, preview: str, download: str,
          duration, author, author_url, page_url) -> dict:
    w, h = int(width or 0), int(height or 0)
    return {
        "id": f"{provider}-{kind}-{sid}", "provider": provider, "provider_label": LABELS[provider], "kind": kind,
        "width": w, "height": h, "portrait": bool(w and h and h > w),
        "thumb": thumb or "", "preview": preview or "", "download": download, "duration": round(float(duration or 0), 1),
        "author": str(author or ""), "author_url": str(author_url or ""), "page_url": str(page_url or ""),
    }


def _pick_file(files: list[tuple[int, int, str]]) -> tuple[int, int, str] | None:
    """挑最接近 1080×1920 的檔（不用 4K：檔案太大，Reels 也用不到）。"""
    files = [f for f in files if f[2]]
    if not files:
        return None
    return min(files, key=lambda f: (max(f[0], f[1]) > 2200, abs(max(f[0], f[1]) - 1920)))


def _smallest(files: list[tuple[int, int, str]]) -> tuple[int, int, str] | None:
    files = [f for f in files if f[2]]
    return min(files, key=lambda f: max(f[0], f[1]) or 10**9) if files else None


def _pixabay_user(user, user_id) -> str:
    return f"https://pixabay.com/users/{user}-{user_id}/" if user else ""


def _pixabay(kind: str, query: str, page: int, key: str) -> list[dict]:
    params = {"key": key, "q": query[:100], "per_page": PER_PAGE, "page": page, "safesearch": "true"}
    out = []
    if kind == "video":
        data = _get_json("pixabay", "https://pixabay.com/api/videos/?" + urllib.parse.urlencode(params), {})
        for v in data.get("hits") or []:
            vids = v.get("videos") or {}
            sizes = [vids.get(s) or {} for s in ("large", "medium", "small", "tiny")]
            files = [(s.get("width") or 0, s.get("height") or 0, s.get("url") or "") for s in sizes]
            best, small = _pick_file(files), _smallest(files)
            if not best:
                continue
            thumb = next((s.get("thumbnail") for s in sizes if s.get("thumbnail")), "")
            out.append(_cand("pixabay", "video", v.get("id"), width=best[0], height=best[1], thumb=thumb,
                             preview=(small or best)[2], download=best[2], duration=v.get("duration"),
                             author=v.get("user"), author_url=_pixabay_user(v.get("user"), v.get("user_id")),
                             page_url=v.get("pageURL")))
        return out
    params.update({"image_type": "photo", "orientation": "vertical"})
    data = _get_json("pixabay", "https://pixabay.com/api/?" + urllib.parse.urlencode(params), {})
    for p in data.get("hits") or []:
        dl = p.get("largeImageURL") or p.get("webformatURL")
        if not dl:
            continue
        out.append(_cand("pixabay", "photo", p.get("id"), width=p.get("imageWidth"), height=p.get("imageHeight"),
                         thumb=p.get("webformatURL") or p.get("previewURL") or dl, preview=p.get("webformatURL") or dl,
                         download=dl, duration=0, author=p.get("user"),
                         author_url=_pixabay_user(p.get("user"), p.get("user_id")), page_url=p.get("pageURL")))
    return out


COVERR_API = "https://api.coverr.co/videos"
COVERR_HOME = "https://coverr.co"


def _coverr_author(v: dict) -> tuple[str, str]:
    """作者欄位 Coverr 文件沒寫死，常見幾種寫法都認；找不到就空白（畫面照樣標「on Coverr」）。"""
    for k in ("author", "creator", "user", "uploader"):
        a = v.get(k)
        if isinstance(a, str) and a.strip():
            return a.strip(), ""
        if isinstance(a, dict):
            name = a.get("name") or a.get("display_name") or a.get("username") or ""
            url = a.get("url") or a.get("profile_url") or a.get("link") or ""
            if not url and a.get("username"):
                url = f"{COVERR_HOME}/@{a['username']}"
            if name:
                return str(name), str(url) if str(url).startswith("https://") else ""
    return "", ""


def _coverr(kind: str, query: str, page: int, key: str) -> list[dict]:
    """Coverr 只有影片；照片列不找它。頁數從 0 算。免費金鑰的付費片會有浮水印，所以只找免費的。"""
    if kind != "video":
        return []
    q = urllib.parse.urlencode({"query": query[:100], "page": max(page - 1, 0), "page_size": PER_PAGE,
                                "urls": "true", "filter": "is_premium:false"})
    data = _get_json("coverr", f"{COVERR_API}?{q}", {"x-api-key": key})
    out = []
    for v in data.get("hits") or []:
        if v.get("is_premium") or v.get("premium"):
            continue
        urls = v.get("urls") or {}
        dl = urls.get("mp4_download")  # 用它的下載網址抓檔，Coverr 就算一次下載（免費金鑰要回報下載）
        if not dl:
            continue
        w, h = v.get("max_width") or 0, v.get("max_height") or 0
        if not (w and h):
            w, h = (1080, 1920) if v.get("is_vertical") else (1920, 1080)
        author, author_url = _coverr_author(v)
        slug = v.get("slug") or ""
        page_url = v.get("url") or v.get("page_url") or (f"{COVERR_HOME}/videos/{slug}" if slug else COVERR_HOME)
        out.append(_cand("coverr", "video", v.get("id"), width=w, height=h,
                         thumb=v.get("thumbnail") or v.get("poster") or "",
                         preview=urls.get("mp4_preview") or urls.get("mp4") or dl, download=dl,
                         duration=v.get("duration"), author=author, author_url=author_url,
                         page_url=page_url if str(page_url).startswith("https://") else COVERR_HOME))
    return out


_SEARCH = {"pixabay": _pixabay, "coverr": _coverr}


def search(query: str, shot_type: str, page: int, keys: dict) -> tuple[list[dict], list[str]]:
    """填了金鑰的每一家都找，回傳（最多 5 個候選, 白話提醒）。每一家都出錯才丟 StockError。

    先找跟那一列同類型的（B-roll 列找影片、照片列找照片），不夠 5 個再補另一種。
    """
    query = query.strip()
    if not query:
        raise StockError("搜尋字是空的，請先打幾個英文字")
    active = [p for p in PROVIDERS if keys.get(p)]
    if not active:
        raise StockError(NO_KEYS)
    primary = "photo" if shot_type == "photo" else "video"
    other = "video" if primary == "photo" else "photo"
    found: dict[str, list[dict]] = {p: [] for p in active}
    errors: dict[str, ProviderError] = {}
    for kind in (primary, other):
        if kind == other and sum(len(v) for v in found.values()) >= MAX_CANDIDATES:
            break
        for p in active:
            if p in errors:
                continue
            try:
                found[p] += _SEARCH[p](kind, query, page, keys[p])
            except ProviderError as exc:
                errors[p] = exc
    notes = [str(e) for e in errors.values()]
    merged = _rank(found, primary)
    if not merged and len(errors) == len(active):
        raise StockError("；".join(notes))
    return merged[:MAX_CANDIDATES], notes


def _rank(found: dict[str, list[dict]], primary: str) -> list[dict]:
    """直式優先、跟那一列同類型（影片／照片）優先；同分時兩家輪流放。"""
    def score(c: dict) -> tuple:
        return (not c["portrait"], c["kind"] != primary)

    queues = {p: sorted(v, key=score) for p, v in found.items()}
    out: list[dict] = []
    seen: set[str] = set()
    turn = 0
    while any(queues.values()):
        live = [p for p in queues if queues[p]]
        best = min(score(queues[p][0]) for p in live)
        tied = [p for p in live if score(queues[p][0]) == best]
        p = tied[turn % len(tied)]
        turn += 1
        c = queues[p].pop(0)
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return out


# ── 搜尋字（Claude 寫英文） ──

_QUERY_SCHEMA = {
    "type": "object",
    "properties": {"queries": {"type": "array", "items": {
        "type": "object", "properties": {"row": {"type": "integer"}, "query": {"type": "string"}},
        "required": ["row", "query"]}}},
    "required": ["queries"],
}
_QUERY_SYSTEM = (
    "你幫一位 Reels 創作者到免費素材站（Pixabay、Coverr）找畫面。每一列給你段落、台詞、拍攝建議、呈現建議，"
    "請為每一列寫一組英文搜尋字：2 到 5 個英文單字，描述畫面裡看得到的東西（主體＋動作或場景），"
    "不要抽象詞、不要品牌、不要人名、不要標點。例：vinyl record close up、coffee pour slow motion。"
)


def _write_queries(title: str, rows: list[script_sheet.ScriptRow], runner=None) -> dict[int, str]:
    lines = [f"片名：{title}"] + [
        f"第 {r.row} 列｜段落：{r.section}｜台詞：{r.line or '（沒有台詞）'}｜拍攝建議：{r.shooting_tip}"
        f"｜呈現建議：{r.presentation}" for r in rows]
    data = claude_cli.ask_structured("\n".join(lines), schema=_QUERY_SCHEMA, system_prompt=_QUERY_SYSTEM,
                                     runner=runner, timeout=180)
    out: dict[int, str] = {}
    for q in data.get("queries") or []:
        if isinstance(q, dict) and isinstance(q.get("row"), int):
            out[q["row"]] = clean_query(str(q.get("query", "")))
    return out


WRITE_QUERIES = _write_queries


def clean_query(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s\-]", " ", q)).strip()[:80]


# ── 專案裡的候選清單 ──


def load(folder: Path) -> dict:
    path = Path(folder) / FILE
    if not path.exists():
        return {"format": FORMAT_ID, "version": VERSION, "rows": {}}
    data = jsonfile.read_json(path)
    if not isinstance(data, dict) or data.get("format") != FORMAT_ID or data.get("version") != VERSION:
        raise FormatError("免費素材清單（kuencut-stock.json）看不懂")
    return data


def _save_row(folder: Path, row: int, entry: dict) -> None:
    with footage.project_lock(folder):
        data = load(folder)
        data["rows"][str(row)] = entry
        jsonfile.write_json(Path(folder) / FILE, data)


def missing_rows(folder: Path) -> list[int]:
    """齊全檢查裡還缺 B-roll／照片畫面的列（口播沒錄到的不算：那要自己錄）。"""
    return [r["row"] for r in footage.state(folder)["rows"] if r["shot_type"] in ("broll", "photo") and not r["assigned"]]


def _current(entry: dict) -> dict:
    """拿掉的素材站（Pexels）以前找到的候選不再給（已經不能下載）；其餘照舊。"""
    cands = entry.get("candidates") or []
    keep = [c for c in cands if c.get("provider") in PROVIDERS]
    return entry if len(keep) == len(cands) else {**entry, "candidates": keep}


def state(folder: Path, home: Path | None = None) -> dict:
    return {"keys": keys_status(home), "rows": {r: _current(e) for r, e in load(folder)["rows"].items()}}


Progress = Callable[[str, float], None]


def find(folder: Path, rows: list[int] | None, *, query: str | None = None, more: bool = False,
         home: Path | None = None, runner=None, progress: Progress | None = None) -> dict:
    """幫這幾列找候選（rows=None：所有還缺畫面的列）。

    query：只用在單一列（使用者改字重找）；沒給就用上次的字，從沒找過才請 Claude 寫。
    more=True：同一組字找下一批。每一列各自存，某一列失敗不影響別列。回傳 {"rows": {...}, "errors": [...]}。
    """
    folder = Path(folder)
    progress = progress or (lambda m, f: None)
    sheet = footage.read_sheet(folder)
    if sheet is None:
        raise StockError("還沒有腳本表，先到「腳本」頁定稿")
    by_row = {r.row: r for r in sheet.rows}
    targets = missing_rows(folder) if rows is None else list(rows)
    if not targets:
        raise StockError("沒有還缺畫面的列，不用找")
    for r in targets:
        if r not in by_row:
            raise StockError(f"腳本表沒有第 {r} 列")
    keys = load_keys(home)
    if not keys:
        raise StockError(NO_KEYS)
    saved = load(folder)["rows"]
    queries: dict[int, str] = {}
    if query is not None:
        if len(targets) != 1:
            raise StockError("改字重找一次只能找一列")
        queries[targets[0]] = clean_query(query)
        if not queries[targets[0]]:
            raise StockError("搜尋字是空的，請先打幾個英文字")
    for r in targets:
        if r not in queries and saved.get(str(r), {}).get("query"):
            queries[r] = saved[str(r)]["query"]
    need = [r for r in targets if r not in queries]
    if need:
        progress("請 Claude 想英文搜尋字", 0.05)
        written = WRITE_QUERIES(sheet.title, [by_row[r] for r in need], runner)
        for r in need:
            queries[r] = written.get(r) or clean_query(by_row[r].shooting_tip) or "b roll"
    out: dict[str, dict] = {}
    errors: list[str] = []
    for i, r in enumerate(targets):
        progress(f"找第 {r} 列：{queries[r]}", 0.1 + 0.9 * i / len(targets))
        prev = saved.get(str(r), {})
        same = prev.get("query") == queries[r]
        page = prev.get("page", 1) + 1 if (more and same) else 1
        try:
            cands, notes = search(queries[r], by_row[r].shot_type, page, keys)
            if not cands and page > 1:
                page = 1
                cands, notes = search(queries[r], by_row[r].shot_type, 1, keys)
                notes = ["這組字已經沒有更多了，回到第一批", *notes]
        except StockError as exc:
            errors.append(f"第 {r} 列：{exc}")
            entry = {"query": queries[r], "page": prev.get("page", 1) if same else 1,
                     "candidates": prev.get("candidates", []) if same else [], "notes": [], "error": str(exc)}
        else:
            entry = {"query": queries[r], "page": page, "candidates": cands, "notes": notes, "error": ""}
        _save_row(folder, r, entry)
        out[str(r)] = entry
    progress("完成", 1.0)
    return {"rows": out, "errors": errors}


def _safe_url(url: str) -> str:
    u = urllib.parse.urlsplit(url or "")
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS):
        raise StockError("這個候選的下載位置不是素材站，不下載；請按「再找一批」換一批")
    return url


def _ext(cand: dict) -> str:
    if cand["kind"] == "video":
        return ".mp4"
    return ".png" if urllib.parse.urlsplit(cand["download"]).path.lower().endswith(".png") else ".jpg"


def pick(folder: Path, row: int, cand_id: str, progress: Progress | None = None) -> dict:
    """下載使用者挑的候選、放進專案那一列。那一列原本挑的免費素材會被換掉（自己拍的不動）。"""
    folder = Path(folder)
    progress = progress or (lambda m, f: None)
    entry = _current(load(folder)["rows"].get(str(row)) or {})
    cand = next((c for c in entry.get("candidates", []) if c.get("id") == cand_id), None)
    if cand is None:
        raise StockError("找不到這個候選，請重新找一次")
    if any(it.get("row") == row and (it.get("stock") or {}).get("candidate") == cand_id
           for it in footage.load(folder)["items"]):
        return {"item": None, "row": row, "already": True}  # 已經是這一個，不用重下載
    url = _safe_url(cand["download"])
    dest_dir = folder / footage.STOCK_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{row:02d}_{re.sub(r'[^A-Za-z0-9_-]', '_', cand_id)}{_ext(cand)}"
    tmp = dest.with_name(dest.name + ".part")
    progress(f"下載 {cand['provider_label']} 的{'影片' if cand['kind'] == 'video' else '照片'}", 0.1)
    try:
        DOWNLOAD(url, tmp)
    except StockError:
        tmp.unlink(missing_ok=True)
        raise
    except urllib.error.HTTPError as exc:
        tmp.unlink(missing_ok=True)
        raise StockError(f"{cand['provider_label']} 下載失敗（錯誤 {exc.code}），請換一個候選或等一下再試") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        tmp.unlink(missing_ok=True)
        raise StockError("下載到一半斷線了，請確認電腦有連上網路再挑一次") from None
    shutil.move(str(tmp), str(dest))
    progress("做成工作檔", 0.6)
    old = [it["id"] for it in footage.load(folder)["items"]
           if it.get("stock") and it.get("row") == row and it.get("original") != str(dest)]
    source = {"provider": cand["provider"], "provider_label": cand["provider_label"], "author": cand["author"],
              "author_url": cand["author_url"], "page_url": cand["page_url"], "download_url": url,
              "candidate": cand_id}
    try:
        item = footage.add_stock(folder, dest, row, source)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    for oid in old:
        footage.remove(folder, oid)
    progress("完成", 1.0)
    return {"item": item["id"], "row": row}
