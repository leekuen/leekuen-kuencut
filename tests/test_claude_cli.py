"""接上 Claude：三種狀態的判斷、送一句話、不帶 API 金鑰。用假的命令列，不真的叫 Claude。"""

import json
import subprocess

import pytest

from kuencut import claude_cli


class FakeRunner:
    def __init__(self, returncode=0, stdout="", stderr="", exc=None):
        self.result = subprocess.CompletedProcess([], returncode, stdout, stderr)
        self.exc = exc
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.exc:
            raise self.exc
        return self.result


@pytest.fixture
def fake_exe(tmp_path, monkeypatch):
    exe = tmp_path / "claude.exe"
    exe.write_text("")
    monkeypatch.setenv("KUENCUT_CLAUDE_BIN", str(exe))
    return exe


def test_not_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("KUENCUT_CLAUDE_BIN", str(tmp_path / "nope.exe"))
    st = claude_cli.check_status(runner=FakeRunner())
    assert st.state == claude_cli.NOT_INSTALLED
    assert st.command == claude_cli.INSTALL_COMMAND


def test_connected(fake_exe):
    r = FakeRunner(0, json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
    assert claude_cli.check_status(runner=r).state == claude_cli.CONNECTED
    assert r.calls[0][0][1:] == ["auth", "status"]


@pytest.mark.parametrize(
    "rc,out",
    [(1, json.dumps({"loggedIn": False, "authMethod": "none"})), (0, json.dumps({"authMethod": "none"})),
     (1, "Not logged in · Please run /login")],
)
def test_not_logged_in(fake_exe, rc, out):
    st = claude_cli.check_status(runner=FakeRunner(rc, out))
    assert st.state == claude_cli.NOT_LOGGED_IN
    assert st.command == claude_cli.LOGIN_COMMAND
    assert "過期" in st.message and "重新登入" in st.fix


def test_expired_login_during_ask_tells_to_log_in_again(fake_exe):
    out = json.dumps({"is_error": True, "result": "Failed to authenticate: OAuth session expired and could not be refreshed"})
    with pytest.raises(claude_cli.ClaudeError) as ei:
        claude_cli.ask("嗨", runner=FakeRunner(1, out))
    assert ei.value.status.state == claude_cli.NOT_LOGGED_IN
    assert ei.value.status.command == "claude auth login"


def test_api_key_login_is_not_subscription(fake_exe):
    st = claude_cli.check_status(runner=FakeRunner(0, json.dumps({"authMethod": "api_key"})))
    assert st.state == claude_cli.NOT_LOGGED_IN
    assert "不是 Claude 訂閱帳號" in st.message


def test_old_version_gives_update_hint(fake_exe):
    st = claude_cli.check_status(runner=FakeRunner(2, "", "error: unknown command 'auth'"))
    assert st.state == claude_cli.ERROR
    assert st.command == "claude update"


def test_timeout_is_error_not_crash(fake_exe):
    st = claude_cli.check_status(runner=FakeRunner(exc=subprocess.TimeoutExpired("claude", 30)))
    assert st.state == claude_cli.ERROR


def test_api_key_env_is_stripped(fake_exe, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok")
    r = FakeRunner(0, json.dumps({"type": "result", "is_error": False, "result": "你好"}))
    claude_cli.ask("嗨", runner=r)
    env = r.calls[0][1]["env"]
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env


def test_ask_returns_reply_and_sends_prompt_on_stdin(fake_exe):
    r = FakeRunner(0, json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "收到"}))
    assert claude_cli.ask("測試一句話", runner=r) == "收到"
    args, kwargs = r.calls[0]
    assert "-p" in args and "測試一句話" not in args
    assert kwargs["input"] == "測試一句話"
    assert args[args.index("--tools") + 1] == ""


def test_ask_not_logged_in(fake_exe):
    r = FakeRunner(1, json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}))
    with pytest.raises(claude_cli.ClaudeError) as ei:
        claude_cli.ask("嗨", runner=r)
    assert ei.value.status.state == claude_cli.NOT_LOGGED_IN


def test_ask_other_error(fake_exe):
    with pytest.raises(claude_cli.ClaudeError) as ei:
        claude_cli.ask("嗨", runner=FakeRunner(1, "", "boom"))
    assert ei.value.status.state == claude_cli.ERROR
    assert "boom" in ei.value.status.message


def test_ask_not_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("KUENCUT_CLAUDE_BIN", str(tmp_path / "nope.exe"))
    with pytest.raises(claude_cli.ClaudeError) as ei:
        claude_cli.ask("嗨", runner=FakeRunner())
    assert ei.value.status.state == claude_cli.NOT_INSTALLED
