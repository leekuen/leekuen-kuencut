"""用背景瀏覽器看 kuencut 的畫面（v6.1.0）：不開任何視窗，不佔用使用者的螢幕。

起一份 kuencut 本機服務＋背景（headless）Chrome，截圖存檔給 agent 自己用 Read 看。
會出現在使用者畫面上的瀏覽器工具由 scripts/visible-browser-gate-hook.sh 擋下，走查一律用這支。

第一次用：python -m pip install --user playwright（用電腦上已有的 Chrome／Edge，不另外下載瀏覽器）

命令列：
    python scripts/headless_app.py --shot 首頁.png                  # 用暫存示範專案（scripts/demo_project.py）
    python scripts/headless_app.py --home <家目錄> --shot 首頁.png  # 指定 KUENCUT 家目錄（只看，不要按會改東西的按鈕）
    python scripts/headless_app.py --shot 剪輯.png --open 示範片 --step tab-cut

寫走查腳本（要點按鈕、換頁、量版面時）：
    import sys; sys.path.insert(0, "scripts")
    from headless_app import open_app
    with open_app() as app:                       # app.page 是 Playwright 的 Page；app.home、app.url
        app.open_project("示範片")
        app.page.click("#tab-cut")
        app.shot("剪輯.png")
        print(app.page.locator("#btn-main").inner_text())

注意：
- 背景瀏覽器裡**沒有 kuencut 視窗（pywebview）才有的東西**：選檔／選資料夾按鈕、把檔案拖進視窗、「打開」叫出的 Windows 視窗。
  這些在這裡看不到，走查紀錄要列成「沒有被人眼看過」，或請使用者同意後用 computer-use 看 kuencut 視窗。
- 產品本來會打開資料夾／檔案的地方只記在 app.opened，不真的開（不在使用者桌面跳出檔案總管）。
- 主控台訊息在 app.console，命令列會印出有沒有錯誤。
- 預設 1440×900（user-walkthrough：桌機截圖 ≥1440，縮圖不能當證據）。
- 頁面的 confirm()／alert() 預設回答「取消」，要按「確定」就先 `app.page.once("dialog", lambda d: d.accept())`。
- 指定 --home 時是使用者的真資料：只看、不要按會改檔或花 Claude 額度的按鈕，除非使用者同意。
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

INSTALL_HINT = "還沒裝 Playwright：python -m pip install --user playwright（用電腦上已有的 Chrome，不另外下載瀏覽器）"


def _launch(pw):
    errors = []
    for channel in ("chrome", "msedge", None):  # 先用電腦上已有的瀏覽器；都沒有才用 Playwright 自己下載的
        try:
            return pw.chromium.launch(channel=channel, headless=True) if channel else pw.chromium.launch(headless=True)
        except Exception as err:  # noqa: BLE001 — 換下一個試
            errors.append(f"{channel or 'chromium'}：{str(err).splitlines()[0]}")
    raise RuntimeError("找不到可用的瀏覽器（Chrome／Edge 都沒有）：\n  " + "\n  ".join(errors))


class App:
    def __init__(self, page, url: str, home: Path, opened: list, console: list):
        self.page, self.url, self.home = page, url, home
        self.opened = opened    # 產品本來會用預設程式打開的路徑（開資料夾、打開拍攝清單…），這裡只記下來、不真的開
        self.console = console  # 頁面主控台的訊息與錯誤 [(type, text)]；示意圖與畫面都要「主控台乾淨」

    def shot(self, path: str | Path, full_page: bool = False) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=full_page)
        return path

    def open_project(self, title: str) -> None:
        """在首頁點這個專案的卡片（等專案頁出來）。"""
        self.page.locator("#view-list button", has_text=title).first.click()
        self.page.wait_for_selector("#view-project:not([hidden])")
        self.page.wait_for_timeout(800)  # 步驟條與主按鈕會再跟著進度更新一次


@contextlib.contextmanager
def open_app(home: str | Path | None = None, width: int = 1440, height: int = 900):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit(INSTALL_HINT)
    from kuencut import server

    with contextlib.ExitStack() as stack:
        if home is None:
            import demo_project  # 同一個資料夾

            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="kuencut-demo-")))
            home, _ = demo_project.build(tmp)
        # 產品裡會用預設程式打開東西的地方（開資料夾、打開拍攝清單／時間軸檔）會在使用者桌面跳出視窗：
        # 全部換成只記下來，走查照樣看得到「有沒有要打開、打開哪一個」
        opened: list = []
        record = lambda target: opened.append(str(target))  # noqa: E731
        from kuencut import verify_export_api, versions_api

        for mod in (verify_export_api, versions_api):
            stack.callback(setattr, mod, "OPEN", mod.OPEN)
            mod.OPEN = record
        httpd, url = server.start(server.App(home=Path(home), opener=record), port=0)
        stack.callback(httpd.shutdown)
        pw = stack.enter_context(sync_playwright())
        browser = _launch(pw)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": width, "height": height})
        console: list = []
        page.on("console", lambda m: console.append((m.type, f"{m.text}（{(m.location or {}).get('url', '')}）")))
        page.on("pageerror", lambda e: console.append(("pageerror", str(e))))
        page.goto(url)
        page.wait_for_selector("#view-list:not([hidden])")
        page.wait_for_timeout(500)
        yield App(page, url, Path(home), opened, console)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 主控台預設 cp950，中文路徑會變亂碼
    ap = argparse.ArgumentParser(description="用背景瀏覽器截 kuencut 的畫面（不開視窗）")
    ap.add_argument("--home", help="KUENCUT 家目錄；不給就用暫存示範專案")
    ap.add_argument("--shot", required=True, help="截圖存到哪（.png）")
    ap.add_argument("--open", help="打開這個專案（卡片上的片名）")
    ap.add_argument("--step", help="再點這一步（例：tab-cut）")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--height", type=int, default=900)
    a = ap.parse_args()
    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    with open_app(a.home, a.width, a.height) as app:
        if a.open:
            app.open_project(a.open)
        if a.step:
            app.page.click("#" + a.step.lstrip("#"))
            app.page.wait_for_timeout(1000)
        print("截圖：", app.shot(a.shot))
        # favicon.ico 是瀏覽器自己去要的（kuencut 沒有網站圖示，視窗裡也用不到），不算畫面的錯
        errors = [t for kind, t in app.console if kind in ("error", "pageerror") and "/favicon.ico" not in t]
        print("主控台錯誤：", errors or "沒有")


if __name__ == "__main__":
    main()
