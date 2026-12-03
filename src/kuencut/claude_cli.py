"""接上 Claude：在背後呼叫本機已登入訂閱的 Claude Code 命令列版（`claude`）。

- 不用 API 金鑰：呼叫時把 ANTHROPIC_API_KEY／ANTHROPIC_AUTH_TOKEN 從環境拿掉，確保走訂閱帳號。
- 不讀、不存訂閱憑證：登入狀態只問 `claude auth status`，登入由使用者本人在終端機操作。
- 執行檔位置可用環境變數 KUENCUT_CLAUDE_BIN 覆寫。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

CONNECTED = "connected"
NOT_LOGGED_IN = "not_logged_in"
NOT_INSTALLED = "not_installed"
ERROR = "error"

INSTALL_COMMAND = "irm https://claude.ai/install.ps1 | iex"
LOGIN_COMMAND = "claude auth login"

_STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")
_SUBSCRIPTION_METHODS = {"claude.ai", "oauth_token"}
_LOGIN_HINTS = ("not logged in", "/login", "failed to authenticate", "authentication_failed", "oauth")

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class Status:
    state: str
    message: str  # 給使用者看的一句話
    fix: str = ""  # 怎麼處理（白話）
    command: str = ""  # 要他貼到 PowerShell 的指令（有的話）

    def to_json(self) -> dict:
        return {"state": self.state, "message": self.message, "fix": self.fix, "command": self.command}


class ClaudeError(Exception):
    def __init__(self, status: Status):
        super().__init__(status.message)
        self.status = status


def find_claude() -> str | None:
    env = os.environ.get("KUENCUT_CLAUDE_BIN")
    if env:
        return env if Path(env).exists() else None
    found = shutil.which("claude")
    if found:
        return found
    native = Path.home() / ".local" / "bin" / ("claude.exe" if sys.platform == "win32" else "claude")
    return str(native) if native.exists() else None


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}


def _run(args: list[str], *, input_text: str | None, timeout: float, cwd: Path | None, runner: Runner | None):
    kwargs: dict = {
        "input": input_text,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "env": _env(),
        "cwd": str(cwd) if cwd else None,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return (runner or subprocess.run)(args, **kwargs)


def _not_installed() -> Status:
    return Status(
        NOT_INSTALLED,
        "這台電腦還沒有安裝 Claude Code",
        "打開 PowerShell，貼上下面這行按 Enter 安裝；裝好後再按「重新檢查」。",
        INSTALL_COMMAND,
    )


def _not_logged_in(extra: str = "") -> Status:
    return Status(
        NOT_LOGGED_IN,
        (f"Claude Code 還沒登入（{extra}）" if extra else "Claude Code 還沒登入，或登入已過期"),
        "打開 PowerShell，貼上下面這行按 Enter，照畫面用你的 Claude 訂閱帳號重新登入；登入後再按「重新檢查」。",
        LOGIN_COMMAND,
    )


def _looks_like_login_problem(text: str) -> bool:
    low = text.lower()
    return any(h in low for h in _LOGIN_HINTS)


def check_status(*, runner: Runner | None = None, timeout: float = 30) -> Status:
    exe = find_claude()
    if not exe:
        return _not_installed()
    try:
        proc = _run([exe, "auth", "status"], input_text=None, timeout=timeout, cwd=None, runner=runner)
    except FileNotFoundError:
        return _not_installed()
    except subprocess.TimeoutExpired:
        return Status(ERROR, "檢查 Claude 連線逾時", "稍等一下再按「重新檢查」；一直這樣就重開電腦再試。")
    except OSError as exc:
        return Status(ERROR, f"Claude Code 打不開（{exc}）", "重新安裝 Claude Code 後再按「重新檢查」。", INSTALL_COMMAND)
    out = (proc.stdout or "").strip()
    try:
        info = json.loads(out) if out else {}
    except json.JSONDecodeError:
        info = None
    if proc.returncode == 0 and isinstance(info, dict):
        method = info.get("authMethod")
        if method in _SUBSCRIPTION_METHODS:
            return Status(CONNECTED, "Claude 已連線")
        if method in (None, "none"):
            return _not_logged_in()
        return _not_logged_in("目前登入的不是 Claude 訂閱帳號")
    if proc.returncode == 1 and (isinstance(info, dict) or _looks_like_login_problem(out + (proc.stderr or ""))):
        return _not_logged_in()
    detail = ((proc.stderr or "") + out).strip().splitlines()
    return Status(
        ERROR,
        "看不懂 Claude Code 的回應，可能是版本太舊" + (f"（{detail[0][:120]}）" if detail else ""),
        "在 PowerShell 執行 claude update 更新後，再按「重新檢查」。",
        "claude update",
    )


def ask(prompt: str, *, cwd: Path | None = None, runner: Runner | None = None, timeout: float = 180) -> str:
    """送一句話給 Claude，回傳 Claude 的回覆文字。失敗丟 ClaudeError（附白話狀態）。

    測試欄只問一句話，所以關掉所有工具（--tools ""、不載入 MCP），Claude 不會動到任何檔案。
    """
    exe = find_claude()
    if not exe:
        raise ClaudeError(_not_installed())
    args = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config"]
    try:
        proc = _run(args, input_text=prompt, timeout=timeout, cwd=cwd, runner=runner)
    except FileNotFoundError:
        raise ClaudeError(_not_installed()) from None
    except subprocess.TimeoutExpired:
        raise ClaudeError(Status(ERROR, "Claude 太久沒回覆", "再送一次；一直這樣就按「重新檢查」看連線。")) from None
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict) and not data.get("is_error") and isinstance(data.get("result"), str):
        return data["result"]
    text = out + "\n" + (proc.stderr or "")
    if isinstance(data, dict):
        text += "\n" + str(data.get("result") or "") + str(data.get("errors") or "")
    if _looks_like_login_problem(text):
        raise ClaudeError(_not_logged_in())
    first = next((ln for ln in text.splitlines() if ln.strip()), "沒有任何輸出")
    raise ClaudeError(Status(ERROR, f"Claude 沒有回覆成功（{first.strip()[:160]}）", "再送一次；一直這樣就按「重新檢查」。"))


def ask_structured(
    prompt: str,
    *,
    schema: dict,
    system_prompt: str,
    tools: tuple[str, ...] = (),
    cwd: Path | None = None,
    runner: Runner | None = None,
    timeout: float = 300,
) -> dict:
    """送一段話給 Claude，要它照 schema 回一份 JSON（用 Claude Code 的 --json-schema）。

    預設不給任何工具；tools 只放這次真的要用的（例：找參考用 WebSearch、WebFetch），
    而且只開放這幾個，不給讀寫檔案、執行指令的工具。失敗丟 ClaudeError（附白話狀態）。
    """
    exe = find_claude()
    if not exe:
        raise ClaudeError(_not_installed())
    args = [
        exe, "-p", "--output-format", "json", "--strict-mcp-config",
        "--system-prompt", system_prompt,
        "--json-schema", json.dumps(schema, ensure_ascii=False),
        "--tools", ",".join(tools),
    ]
    if tools:
        args += ["--allowedTools", *tools]
    try:
        proc = _run(args, input_text=prompt, timeout=timeout, cwd=cwd, runner=runner)
    except FileNotFoundError:
        raise ClaudeError(_not_installed()) from None
    except subprocess.TimeoutExpired:
        raise ClaudeError(Status(ERROR, "Claude 太久沒回覆", "再試一次；一直這樣就按「重新檢查」看連線。")) from None
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict) and not data.get("is_error"):
        structured = data.get("structured_output")
        if structured is None and isinstance(data.get("result"), str):
            try:
                structured = json.loads(data["result"])
            except json.JSONDecodeError:
                structured = None
        if isinstance(structured, dict):
            return structured
    text = out + "\n" + (proc.stderr or "")
    if isinstance(data, dict):
        text += "\n" + str(data.get("result") or "") + str(data.get("errors") or "")
    if _looks_like_login_problem(text):
        raise ClaudeError(_not_logged_in())
    if isinstance(data, dict) and not data.get("is_error"):
        raise ClaudeError(Status(ERROR, "Claude 的回覆格式不對，表格沒有更動", "再送一次；一直這樣就換個說法。"))
    first = next((ln for ln in text.splitlines() if ln.strip()), "沒有任何輸出")
    raise ClaudeError(Status(ERROR, f"Claude 沒有回覆成功（{first.strip()[:160]}）", "再送一次；一直這樣就按「重新檢查」。"))
