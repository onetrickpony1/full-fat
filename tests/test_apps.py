import os
import subprocess
import tomllib
from pathlib import Path

import pytest

from full_fat import apps
from full_fat.apps import BOM

EXISTING = '''model = "gpt-6.2-astra"

[projects."/home/u/other"]
trust_level = "trusted"
'''


def test_trust_appends_only():
    new = apps.codex_trust_text(EXISTING, "/home/u/Full Fat")
    assert new.startswith(EXISTING)
    data = tomllib.loads(new)
    assert data["projects"]["/home/u/Full Fat"] == {"trust_level": "trusted"}
    assert data["projects"]["/home/u/other"] == {"trust_level": "trusted"}


def test_trust_existing_and_windows_path():
    assert apps.codex_trust_text(EXISTING, "/home/u/other") is None
    win = r"C:\Users\me\Full Fat"
    new = apps.codex_trust_text("", win)
    assert tomllib.loads(new)["projects"][win]["trust_level"] == "trusted"
    assert apps.codex_trust_state(new, win) == "trusted"


def test_trust_states():
    assert apps.codex_trust_state('[projects."/x"]\ntrust_level = "untrusted"\n', "/x") == "untrusted"
    assert apps.codex_trust_state("not = [toml", "/x") == "unreadable"
    assert apps.codex_trust_state("", "/x") is None


def test_trust_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(EXISTING)
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "added"
    assert (tmp_path / "config.toml.before-full-fat").read_text() == EXISTING
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "already"
    (tmp_path / "config.toml").write_text("broken = [")
    assert apps.trust_codex_folder(tmp_path / "Other") == "skipped"
    assert (tmp_path / "config.toml").read_text() == "broken = ["


def test_find_override(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text("")
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(exe))
    assert apps.find(apps.CLAUDE) == str(exe)
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(tmp_path / "missing"))
    assert apps.find(apps.CLAUDE) is None


def test_untrust_removes_only_ours(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(EXISTING)
    folder = str(tmp_path / "Full Fat")
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "added"
    assert apps.untrust_codex_folder(folder) == "removed"
    assert (tmp_path / "config.toml").read_text() == EXISTING
    assert apps.untrust_codex_folder(folder) == "absent"
    assert apps.untrust_codex_folder("/home/u/other") == "left"  # not ours: written another way


def test_claude_login_uses_subscription():
    assert apps.CLAUDE.login == ("auth", "login", "--claudeai")


def _posix_only():
    import os
    import pytest
    if os.name == "nt":
        pytest.skip("symlinks and file modes are POSIX here")


def test_trust_writes_through_a_symlink_and_keeps_mode_and_crlf(tmp_path, monkeypatch):
    import os
    _posix_only()
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    real = tmp_path / "dotfiles" / "config.toml"
    real.parent.mkdir()
    original = b'model = "x"\r\n\r\n[mcp_servers.s]\r\nenv = { TOKEN = "secret" }\r\n'
    real.write_bytes(original)
    os.chmod(real, 0o600)
    (home / "config.toml").symlink_to(real)
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "added"
    cfg = home / "config.toml"
    assert cfg.is_symlink() and oct(real.stat().st_mode & 0o777) == "0o600"
    data = real.read_bytes()
    assert data.startswith(original) and b"\n" not in data.replace(b"\r\n", b"")
    assert apps.untrust_codex_folder(str(tmp_path / "Full Fat")) == "removed"
    assert cfg.is_symlink() and real.read_bytes() == original
    assert oct(real.stat().st_mode & 0o777) == "0o600"


def test_untrust_never_moves_the_users_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cfg = tmp_path / "config.toml"
    cfg.write_text(EXISTING)
    folder = str(tmp_path / "Full Fat")
    apps.trust_codex_folder(tmp_path / "Full Fat")
    cfg.write_text(cfg.read_text() + 'approval_policy = "never"\n')  # the user added a key under our block
    before = cfg.read_text()
    assert apps.untrust_codex_folder(folder) == "left"
    assert cfg.read_text() == before
    cfg.write_text(before.replace('approval_policy = "never"\n', '\n[profiles.mine]\nmodel = "y"\n'))
    assert apps.untrust_codex_folder(folder) == "removed"
    assert tomllib.loads(cfg.read_text()) == {**tomllib.loads(EXISTING), "profiles": {"mine": {"model": "y"}}}


def test_launch_flags_only_when_no_settings_choose(tmp_path, monkeypatch):
    import json
    for v in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_MODEL", "CLAUDE_CODE_EFFORT_LEVEL"):
        monkeypatch.delenv(v, raising=False)
    folder = tmp_path / "Full Fat"
    (folder / ".claude").mkdir(parents=True)
    (folder / ".claude" / "settings.json").write_text(json.dumps({"permissions": {}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-user"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-user"))
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == [
        "claude", "--model", "opus", "--effort", "high", "Hi"]
    (tmp_path / "claude-user").mkdir()
    (tmp_path / "claude-user" / "settings.json").write_text(json.dumps({"model": "haiku"}))  # /model saved it
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "--effort", "high", "Hi"]
    (folder / ".claude" / "settings.local.json").write_text(json.dumps({"effortLevel": "low"}))
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "Hi"]
    assert apps.launch_command(apps.CODEX, "codex", "Hi", folder) == [
        "codex", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="high"', "Hi"]
    (tmp_path / "codex-user").mkdir()
    (tmp_path / "codex-user" / "config.toml").write_text('model = "gpt-5"\nmodel_reasoning_effort = "low"\n')
    assert apps.launch_command(apps.CODEX, "codex", "Hi", folder) == ["codex", "Hi"]


@pytest.fixture
def no_model_env(monkeypatch, tmp_path):
    for v in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_MODEL", "CLAUDE_CODE_EFFORT_LEVEL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-user"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-user"))
    (tmp_path / "claude-user").mkdir()
    (tmp_path / "codex-user").mkdir()
    return tmp_path


def test_launch_keeps_a_model_chosen_in_claudes_environment(no_model_env, monkeypatch):
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "--effort", "high", "Hi"]
    monkeypatch.delenv("ANTHROPIC_MODEL")
    monkeypatch.setenv("ANTHROPIC_DEFAULT_MODEL", "sonnet")
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "--effort", "high", "Hi"]
    monkeypatch.setenv("ANTHROPIC_DEFAULT_MODEL", "default")  # Claude Code ignores this value
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == [
        "claude", "--model", "opus", "--effort", "high", "Hi"]
    monkeypatch.delenv("ANTHROPIC_DEFAULT_MODEL")
    monkeypatch.setenv("CLAUDE_CODE_EFFORT_LEVEL", "low")
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "--model", "opus", "Hi"]


def test_launch_reads_settings_files_with_a_byte_order_mark(no_model_env):
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    (no_model_env / "claude-user" / "settings.json").write_bytes(b'\xef\xbb\xbf{"model": "sonnet"}')
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "--effort", "high", "Hi"]
    (no_model_env / "codex-user" / "config.toml").write_bytes(b'\xef\xbb\xbfmodel = "gpt-5"\n')
    assert apps.launch_command(apps.CODEX, "codex", "Hi", folder) == [
        "codex", "-c", 'model_reasoning_effort="high"', "Hi"]


def test_launch_keeps_an_effort_saved_per_model(no_model_env):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    (no_model_env / "claude-user" / "settings.json").write_text(json.dumps(
        {"modelSettings": {"claude-opus-5-5": {"effortLevel": "medium"}}}))  # what /effort saves
    assert apps.launch_command(apps.CLAUDE, "claude", "Hi", folder) == ["claude", "--model", "opus", "Hi"]


def claude_cmd(folder):
    return apps.launch_command(apps.CLAUDE, "claude", "Hi", folder)


def test_launch_counts_only_the_saved_effort_of_the_model_that_runs(no_model_env):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    user = no_model_env / "claude-user" / "settings.json"
    user.write_text(json.dumps({"modelSettings": {"claude-sonnet-5-5": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "--model", "opus", "--effort", "high", "Hi"]  # opus runs
    user.write_text(json.dumps({"model": "sonnet", "modelSettings": {"claude-sonnet-5-5": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "Hi"]
    user.write_text(json.dumps({"model": "haiku", "modelSettings": {"claude-sonnet-5-5": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]


def test_launch_ignores_a_user_effort_key_that_claude_ignores(no_model_env):
    import json
    folder = no_model_env / "Full Fat"
    (folder / ".claude").mkdir(parents=True)
    user = no_model_env / "claude-user" / "settings.json"
    user.write_text(json.dumps({"effortLevel": "low"}))  # ignored for Opus 5.5, which "opus" starts
    assert claude_cmd(folder) == ["claude", "--model", "opus", "--effort", "high", "Hi"]
    user.write_text(json.dumps({"model": "claude-opus-4-7", "effortLevel": "low"}))  # older: applies
    assert claude_cmd(folder) == ["claude", "Hi"]
    user.write_text(json.dumps({"model": "claude-sonnet-5-5", "effortLevel": "low"}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]
    user.write_text("{}")
    (folder / ".claude" / "settings.local.json").write_text(json.dumps({"effortLevel": "low"}))  # applies here
    assert claude_cmd(folder) == ["claude", "--model", "opus", "Hi"]


def test_launch_reads_the_env_block_of_claudes_settings(no_model_env):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    user = no_model_env / "claude-user" / "settings.json"
    user.write_text(json.dumps({"env": {"ANTHROPIC_MODEL": "claude-sonnet-5-5"}}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]
    user.write_text(json.dumps({"env": {"CLAUDE_CODE_EFFORT_LEVEL": "low"}}))
    assert claude_cmd(folder) == ["claude", "--model", "opus", "Hi"]


def test_launch_keeps_the_administrators_choice(no_model_env, tmp_path):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    managed = tmp_path / "claude-managed"  # conftest points claude_managed_dir here
    (managed / "managed-settings.d").mkdir(parents=True)
    (managed / "managed-settings.json").write_text(json.dumps({"model": "sonnet"}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]
    (managed / "managed-settings.d" / "10-effort.json").write_text(json.dumps({"effortLevel": "medium"}))
    assert claude_cmd(folder) == ["claude", "Hi"]


def test_a_saved_effort_counts_only_for_the_same_model_version(no_model_env):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    user = no_model_env / "claude-user" / "settings.json"
    user.write_text(json.dumps({"modelSettings": {"claude-opus-4-7": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "--model", "opus", "--effort", "high", "Hi"]  # opus is Opus 5.5
    user.write_text(json.dumps({"model": "us.anthropic.claude-opus-4-7-v1:0",
                                "modelSettings": {"claude-opus-4-7": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "Hi"]
    user.write_text(json.dumps({"model": "opus[1m]", "modelSettings": {"claude-opus-5-5": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "Hi"]
    user.write_text(json.dumps({"model": "claude-3-5-sonnet-20241022",
                                "modelSettings": {"claude-sonnet-5-5": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]


def test_an_env_block_replaces_the_shells_value(no_model_env, monkeypatch):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    user = no_model_env / "claude-user" / "settings.json"
    monkeypatch.setenv("ANTHROPIC_DEFAULT_MODEL", "haiku")  # ignored by Claude Code
    user.write_text(json.dumps({"env": {"ANTHROPIC_DEFAULT_MODEL": "sonnet"}}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]
    monkeypatch.delenv("ANTHROPIC_DEFAULT_MODEL")
    monkeypatch.setenv("ANTHROPIC_MODEL", "sonnet")
    user.write_text(json.dumps({"env": {"ANTHROPIC_MODEL": ""}}))  # an empty value counts as unset
    assert claude_cmd(folder) == ["claude", "--model", "opus", "--effort", "high", "Hi"]


def test_claude_managed_dir_per_system(monkeypatch):
    from conftest import REAL_CLAUDE_MANAGED_DIR as real
    assert real("linux") == Path("/etc/claude-code")
    assert real("darwin") == Path("/Library/Application Support/ClaudeCode")
    monkeypatch.setenv("ProgramFiles", r"D:\Programs")
    assert real("win32") == Path(r"D:\Programs") / "ClaudeCode"
    monkeypatch.delenv("ProgramFiles")
    assert real("win32") == Path(r"C:\Program Files") / "ClaudeCode"


def test_an_alias_takes_a_saved_effort_of_a_newer_version(no_model_env, monkeypatch):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    user = no_model_env / "claude-user" / "settings.json"
    # the alias moved on to Opus 6 before ALIAS_VERSIONS was updated; /effort saved under the new name
    user.write_text(json.dumps({"modelSettings": {"claude-opus-6": {"effortLevel": "low"}}}))
    assert claude_cmd(folder) == ["claude", "--model", "opus", "Hi"]
    assert not apps._same_model("opus", "claude-opus-4-7") and not apps._same_model("opus", "claude-sonnet-6")
    assert apps._same_model("opusplan", "claude-sonnet-5-5") and apps._same_model("opusplan", "claude-opus-5-5")


def test_opusplan_runs_models_whose_user_effort_key_is_ignored(no_model_env):
    import json
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    user = no_model_env / "claude-user" / "settings.json"
    user.write_text(json.dumps({"model": "opusplan", "effortLevel": "low"}))
    assert claude_cmd(folder) == ["claude", "--effort", "high", "Hi"]


def test_launch_keeps_the_active_codex_profiles_choice(no_model_env):
    folder = no_model_env / "Full Fat"
    folder.mkdir()
    cfg = no_model_env / "codex-user" / "config.toml"
    cfg.write_text('profile = "work"\n\n[profiles.work]\nmodel = "gpt-5-codex"\nmodel_reasoning_effort = "low"\n'
                   '\n[profiles.other]\nmodel = "x"\n')
    assert apps.launch_command(apps.CODEX, "codex", "Hi", folder) == ["codex", "Hi"]
    cfg.write_text('profile = "other"\n\n[profiles.work]\nmodel = "gpt-5-codex"\n')  # not the active one
    assert apps.launch_command(apps.CODEX, "codex", "Hi", folder) == [
        "codex", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="high"', "Hi"]


def test_connector_failures_are_explained():
    from full_fat import connector
    assert "no ready-made version" in connector.explain(
        "error: Failed to build `cryptography==50.0.2`")
    assert "internet" in connector.explain("error: Failed to fetch: dns error")
    assert "internet" not in connector.explain("Something odd")


# ---------------------------------------------------------------------------- the ChatGPT desktop app

def test_deep_link_encodes_the_folder_and_prompt():
    from urllib.parse import parse_qs, urlsplit
    folder = Path("/Users/me/Full Fat")  # on Windows this path is written with backslashes
    url = apps.deep_link(folder, "Give a short introduction.")
    assert url.startswith("codex://threads/new?")
    assert " " not in url and "+" not in url
    assert "Full%20Fat&" in url and "mode=codex" in url
    if os.name != "nt":
        assert "path=%2FUsers%2Fme%2FFull%20Fat&" in url
    q = parse_qs(urlsplit(url).query)
    assert q == {"path": [str(folder)], "mode": ["codex"], "prompt": ["Give a short introduction."]}
    win = parse_qs(urlsplit(apps.deep_link(Path(r"C:\Users\Me & You\Full Fat"), "a&b=c")).query)
    assert win["path"] == [str(Path(r"C:\Users\Me & You\Full Fat"))] and win["prompt"] == ["a&b=c"]


def test_desktop_app_found_env(monkeypatch):
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "none")
    assert apps.desktop_app_found() is False
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert apps.desktop_app_found() is True


def test_desktop_app_found_linux(monkeypatch):
    monkeypatch.delenv("FULL_FAT_CHATGPT_APP")
    out = {"stdout": "chatgpt.desktop\n", "rc": 0}

    def run(cmd, **kw):
        assert cmd == ["xdg-mime", "query", "default", "x-scheme-handler/codex"]
        return subprocess.CompletedProcess(cmd, out["rc"], out["stdout"], "")
    monkeypatch.setattr(apps.subprocess, "run", run)
    assert apps.desktop_app_found("linux")
    out["stdout"] = ""
    assert not apps.desktop_app_found("linux")


def test_desktop_app_found_mac(tmp_path, monkeypatch):
    import plistlib
    monkeypatch.delenv("FULL_FAT_CHATGPT_APP")
    apps_dir = tmp_path / "Applications"
    monkeypatch.setattr(apps, "MAC_APP_DIRS", (str(apps_dir),))
    monkeypatch.setattr(apps, "_mac_handler", lambda: False)
    assert not apps.desktop_app_found("darwin")
    old = apps_dir / "ChatGPT.app" / "Contents"  # an older ChatGPT app without the Codex side
    old.mkdir(parents=True)
    (old / "Info.plist").write_bytes(plistlib.dumps({"CFBundleURLTypes": [{"CFBundleURLSchemes": ["chatgpt"]}]}))
    assert not apps.desktop_app_found("darwin")
    (old / "Info.plist").write_bytes(plistlib.dumps(
        {"CFBundleURLTypes": [{"CFBundleURLSchemes": ["chatgpt"]}, {"CFBundleURLSchemes": ["codex"]}]}))
    assert apps.desktop_app_found("darwin")
    (old / "Info.plist").write_bytes(b"not a plist")
    assert not apps.desktop_app_found("darwin")
    monkeypatch.setattr(apps, "_mac_handler", lambda: True)  # the app lives somewhere else
    assert apps.desktop_app_found("darwin")


def test_open_desktop_app(monkeypatch):
    seen = []

    class P:
        def __init__(self, cmd, **kw):
            seen.append(cmd)
            self.rc = 0 if "good" in cmd[1] else 1
            assert kw.get("start_new_session")

        def wait(self, timeout=None):
            if "slow" in seen[-1][1]:
                raise subprocess.TimeoutExpired(seen[-1], timeout)
            return self.rc
    monkeypatch.setattr(apps.subprocess, "Popen", P)
    assert apps.open_desktop_app("codex://good", "darwin") and seen[-1] == ["open", "codex://good"]
    assert apps.open_desktop_app("codex://good", "linux") and seen[-1] == ["xdg-open", "codex://good"]
    assert not apps.open_desktop_app("codex://bad", "linux")
    assert apps.open_desktop_app("codex://slow", "linux")

    def boom(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(apps.subprocess, "Popen", boom)
    assert not apps.open_desktop_app("codex://good", "linux")


def test_desktop_app_found_windows(monkeypatch):
    import sys
    import types
    monkeypatch.delenv("FULL_FAT_CHATGPT_APP")
    keys = {}

    class Key:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def open_key(root, name):
        if (root, name) not in keys:
            raise FileNotFoundError(name)
        return Key(name)

    def query(k, value):
        if value != "URL Protocol":
            raise FileNotFoundError(value)
        return ("", 1)
    fake = types.SimpleNamespace(HKEY_CURRENT_USER="HKCU", HKEY_CLASSES_ROOT="HKCR", OpenKey=open_key,
                                 QueryValueEx=query)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert not apps.desktop_app_found("win32")
    keys[("HKCR", "codex")] = True
    assert apps.desktop_app_found("win32")
    keys.clear()
    keys[("HKCU", r"Software\Classes\codex")] = True
    assert apps.desktop_app_found("win32")


def test_open_desktop_app_windows(monkeypatch):
    seen = []
    monkeypatch.setattr(apps.os, "startfile", seen.append, raising=False)
    assert apps.open_desktop_app("codex://x", "win32") and seen == ["codex://x"]

    def no_app(url):
        raise OSError("No application is associated")
    monkeypatch.setattr(apps.os, "startfile", no_app, raising=False)
    assert not apps.open_desktop_app("codex://x", "win32")


# ---------------------------------------------------------------------------- an older Codex and the folder's settings

def stand_in_codex(tmp_path, code: int, message: str):
    """A Codex that answers `codex mcp list` with code and message, and records the folder it ran in."""
    if os.name == "nt":
        pytest.skip("a POSIX shell stand-in")
    p = tmp_path / "codex-stand-in"
    p.write_text("#!/bin/sh\n"
                 f'case "$1" in login) exit 0;; mcp) pwd > "{tmp_path}/ran-in"; echo "{message}" >&2; exit {code};; '
                 "esac\n")
    p.chmod(0o755)
    return str(p)


def test_codex_that_loads_the_folder_passes(tmp_path):
    folder = tmp_path / "Full Fat"
    folder.mkdir()
    assert apps.codex_folder_problem(stand_in_codex(tmp_path, 0, "No MCP servers configured"), folder) is None
    assert (tmp_path / "ran-in").read_text().strip() == str(folder)


def test_codex_that_refuses_the_folders_settings_is_a_problem(tmp_path):
    exe = stand_in_codex(tmp_path, 1, "Error loading config.toml: unknown field `apps` in features")
    assert "unknown field" in apps.codex_folder_problem(exe, tmp_path)


@pytest.mark.parametrize("code,message", [(1, "network down"), (2, "")])
def test_other_codex_errors_are_not_blamed_on_the_settings(tmp_path, code, message):
    assert apps.codex_folder_problem(stand_in_codex(tmp_path, code, message), tmp_path) is None


def test_no_codex_is_no_problem(tmp_path):
    assert apps.codex_folder_problem(str(tmp_path / "missing"), tmp_path) is None


@pytest.mark.parametrize("text", [
    '[[projects]]\nname = "x"\n',
    'projects = "x"\n',
    'projects = ["a", "b"]\n',
    'projects = { "/other" = { trust_level = "trusted" } }\n',
    '[projects]\n"/other" = "trusted"\n"{folder}" = "trusted"\n',
    '[projects]\n"{folder}" = ["x"]\n',
])
def test_trust_odd_shapes_leave_file_alone(tmp_path, monkeypatch, text):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    folder = tmp_path / "Full Fat"
    text = text.replace("{folder}", str(folder))
    (tmp_path / "config.toml").write_text(text)
    assert apps.trust_codex_folder(folder) == "skipped"
    assert (tmp_path / "config.toml").read_text() == text
    assert not (tmp_path / "config.toml.before-full-fat").exists()
    assert apps.untrust_codex_folder(str(folder)) in ("left", "absent")
    assert (tmp_path / "config.toml").read_text() == text


def test_trust_not_utf8_leaves_file_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_bytes(b'# caf\xe9\n[projects."/o"]\ntrust_level = "trusted"\n')
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "skipped"
    assert apps.untrust_codex_folder(str(tmp_path / "Full Fat")) == "left"
    assert b"\xe9" in (tmp_path / "config.toml").read_bytes()


def test_trust_dotted_keys_are_kept_and_parsed(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    text = 'projects."/other".trust_level = "trusted"\n'
    (tmp_path / "config.toml").write_text(text)
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "added"
    new = (tmp_path / "config.toml").read_text()
    assert new.startswith(text)
    data = tomllib.loads(new)
    assert data["projects"]["/other"]["trust_level"] == "trusted"
    assert data["projects"][str(tmp_path / "Full Fat")]["trust_level"] == "trusted"


@pytest.mark.parametrize("level", ['5', '"maybe"', '"Trusted"', '["trusted"]'])
def test_trust_odd_trust_level_is_not_trusted(tmp_path, monkeypatch, level):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    folder = tmp_path / "Full Fat"
    text = f'[projects.{apps._toml_key(str(folder))}]\ntrust_level = {level}\n'
    (tmp_path / "config.toml").write_text(text)
    assert apps.codex_trust_state(text, str(folder)) == "unreadable"
    assert apps.trust_codex_folder(folder) == "skipped"
    assert (tmp_path / "config.toml").read_text() == text


def test_trust_with_bom(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    text = BOM + "model = 'x'\n"
    (tmp_path / "config.toml").write_bytes(text.encode("utf-8"))
    folder = tmp_path / "Full Fat"
    assert apps.trust_codex_folder(folder) == "added"
    new = (tmp_path / "config.toml").read_bytes().decode("utf-8")
    assert new.startswith(text) and new.count(BOM) == 1
    assert apps.trust_codex_folder(folder) == "already"
    assert apps.untrust_codex_folder(str(folder)) == "removed"
    assert (tmp_path / "config.toml").read_bytes().decode("utf-8") == text


@pytest.mark.parametrize("text", ["a = 1", "a = 1  # note", "a = 1\n", "a = 1\n\n", "a = 1\r\nb = 2", ""])
def test_trust_untrust_round_trip_exact(tmp_path, monkeypatch, text):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_bytes(text.encode())
    folder = tmp_path / "Full Fat"
    assert apps.trust_codex_folder(folder) == "added"
    assert apps.untrust_codex_folder(str(folder)) == "removed"
    got = (tmp_path / "config.toml").read_bytes().decode()
    if text.endswith("\n\n"):
        assert got == text[:-1]  # known: a blank last line is not restored
    else:
        assert got == text


@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_untrust_after_the_blank_line_went_and_a_table_follows(tmp_path, monkeypatch, nl):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cfg = tmp_path / "config.toml"
    cfg.write_bytes(f"a = 1{nl}".encode())
    folder = tmp_path / "Full Fat"
    assert apps.trust_codex_folder(folder) == "added"
    text = cfg.read_bytes().decode().replace(nl + nl, nl) + f"[tui]{nl}b = 2{nl}"
    cfg.write_bytes(text.encode())
    assert apps.untrust_codex_folder(str(folder)) == "removed"
    assert cfg.read_bytes().decode() == f"a = 1{nl}[tui]{nl}b = 2{nl}"


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs a normal user")
def test_trust_read_only_folder_is_skipped(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    text = "a = 1\n"
    (home / "config.toml").write_text(text)
    home.chmod(0o555)
    try:
        assert apps.trust_codex_folder(tmp_path / "Full Fat") == "skipped"
        assert apps.untrust_codex_folder(str(tmp_path / "Full Fat")) in ("absent", "left")
        assert sorted(p.name for p in home.iterdir()) == ["config.toml"]
        assert (home / "config.toml").read_text() == text
    finally:
        home.chmod(0o755)


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs a normal user")
def test_untrust_read_only_folder_is_left(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("a = 1\n")
    folder = tmp_path / "Full Fat"
    assert apps.trust_codex_folder(folder) == "added"
    text = (tmp_path / "config.toml").read_text()
    tmp_path.chmod(0o555)
    try:
        assert apps.untrust_codex_folder(str(folder)) == "left"
        assert (tmp_path / "config.toml").read_text() == text
    finally:
        tmp_path.chmod(0o755)


def test_trust_folder_named_config_toml_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").mkdir()
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "skipped"
    assert (tmp_path / "config.toml").is_dir()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.toml"]
    assert apps.untrust_codex_folder(str(tmp_path / "Full Fat")) == "absent"


def test_install_line_uses_wget_when_curl_is_missing(tmp_path, monkeypatch):
    bin1 = tmp_path / "bin"
    bin1.mkdir()
    (bin1 / "wget").write_text("#!/bin/sh\n")
    (bin1 / "wget").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin1))
    assert apps.posix_line(apps.CLAUDE) == "wget -qO- https://claude.ai/install.sh | bash"
    assert apps.posix_line(apps.CODEX).startswith("wget -qO- https://chatgpt.com/")
    (bin1 / "curl").write_text("#!/bin/sh\n")
    (bin1 / "curl").chmod(0o755)
    assert apps.posix_line(apps.CLAUDE) == apps.CLAUDE.install_posix
    (bin1 / "wget").unlink()
    (bin1 / "curl").unlink()
    assert apps.posix_line(apps.CLAUDE) == apps.CLAUDE.install_posix


def test_untrust_deletes_a_config_full_fat_made_only_while_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cfg = tmp_path / "config.toml"
    assert apps.trust_codex_folder(tmp_path / "Full Fat") == "added"
    assert apps.untrust_codex_folder(str(tmp_path / "Full Fat")) == "removed"
    assert apps.remove_empty_codex_config() and not cfg.exists()
    cfg.write_text('model = "x"\n')  # Codex or the user wrote something since: kept
    assert not apps.remove_empty_codex_config() and cfg.read_text() == 'model = "x"\n'



def test_codex_settings_mistake(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert apps.codex_settings_mistake() is None  # no file
    cfg = tmp_path / "config.toml"
    cfg.write_bytes(BOM.encode() + b'model = "x"\n')
    assert apps.codex_settings_mistake() is None
    cfg.write_text('model = "x"\n[tui\n')
    assert apps.codex_settings_mistake() == "line 2"
    cfg.write_bytes(b'model = "\xff"\n')
    assert apps.codex_settings_mistake() == "it is not plain text (UTF-8)"


# ---------------------------------------------------------------------------- npm's .cmd shims on Windows

NEW_SHIM = ('@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\nCALL :find_dp0\r\n\r\n'
            'IF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n) ELSE (\r\n  SET "_prog=node"\r\n'
            '  SET PATHEXT=%PATHEXT:;.JS;=;%\r\n)\r\n\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & '
            '"%_prog%"  "%dp0%\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*\r\n')
OLD_SHIM = ('@IF EXIST "%~dp0\\node.exe" (\r\n  "%~dp0\\node.exe"  "%~dp0\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n'
            ') ELSE (\r\n  @SETLOCAL\r\n  @SET PATHEXT=%PATHEXT:;.JS;=;%\r\n'
            '  node  "%~dp0\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n)')


def npm_folder(tmp_path, shim_text, script_parts):
    npm = tmp_path / "npm"
    script = npm.joinpath(*script_parts)
    script.parent.mkdir(parents=True)
    script.write_text("// stand-in")
    shim = npm / "claude.cmd"
    shim.write_bytes(shim_text.encode())
    return npm, shim, script


@pytest.mark.parametrize("text,parts", [
    (NEW_SHIM, ("node_modules", "@anthropic-ai", "claude-code", "cli.js")),
    (OLD_SHIM, ("node_modules", "@openai", "codex", "bin", "codex.js")),
])
def test_an_npm_shim_is_started_through_node_itself(tmp_path, monkeypatch, text, parts):
    npm, shim, script = npm_folder(tmp_path, text, parts)
    node = tmp_path / "nodejs" / "node.exe"
    node.parent.mkdir()
    node.write_text("")
    monkeypatch.setattr(apps.shutil, "which", lambda name: str(node) if name == "node" else None)
    assert apps.npm_shim_target(shim) == [str(node), str(script)]
    (npm / "node.exe").write_text("")  # Node next to the shim comes first, as in the shim
    assert apps.npm_shim_target(shim) == [str(npm / "node.exe"), str(script)]


def test_an_npm_shim_of_a_program_starts_the_program(tmp_path):
    text = NEW_SHIM.replace('"%_prog%"  "%dp0%\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*',
                            '"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe"   %*')
    npm, shim, program = npm_folder(tmp_path, text, ("node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe"))
    # Claude Code's npm package ships a small placeholder at that name until its install step puts the real
    # program there: the .cmd is kept for that
    program.write_text("placeholder: the install step did not run")
    assert apps.npm_shim_target(shim) is None
    program.write_bytes(b"MZ\x90\x00" + bytes(60))  # a Windows program starts with MZ
    assert apps.npm_shim_target(shim) == [str(program)]
    program.unlink()
    assert apps.npm_shim_target(shim) is None


@pytest.mark.parametrize("prog,node", [
    ('%dp0%\\node.exe', True), ("node", True), ('%dp0%\\bash.exe', False), ("sh", False)])
def test_prog_counts_as_node_only_when_the_shim_sets_it_to_node(tmp_path, prog, node):
    """cmd-shim runs a script whose first line names another program (sh, bash) through %_prog% too."""
    text = NEW_SHIM.replace('SET "_prog=%dp0%\\node.exe"', f'SET "_prog={prog}"')
    if prog in ("sh", "%dp0%\\bash.exe"):
        text = text.replace('SET "_prog=node"', f'SET "_prog={prog}"')
    npm, shim, script = npm_folder(tmp_path, text, ("node_modules", "@anthropic-ai", "claude-code", "cli.js"))
    (npm / "node.exe").write_text("")
    assert (apps.npm_shim_target(shim) is not None) == node


@pytest.mark.parametrize("text", [
    NEW_SHIM.replace('"%_prog%"  "%dp0%', '"%_prog%" --max-old-space-size=4096 "%dp0%'),  # options for Node
    '@echo off\r\nif "%~1"=="auth" exit /b 0\r\necho %* >> log.txt\r\n',  # not a shim (CI's stand-in apps)
    "",
])
def test_anything_else_keeps_the_cmd(tmp_path, monkeypatch, text):
    npm, shim, script = npm_folder(tmp_path, text, ("node_modules", "@anthropic-ai", "claude-code", "cli.js"))
    (npm / "node.exe").write_text("")
    assert apps.npm_shim_target(shim) is None


def test_a_shim_whose_script_or_node_is_missing_keeps_the_cmd(tmp_path, monkeypatch):
    npm, shim, script = npm_folder(tmp_path, NEW_SHIM, ("node_modules", "@anthropic-ai", "claude-code", "cli.js"))
    monkeypatch.setattr(apps.shutil, "which", lambda name: None)
    assert apps.npm_shim_target(shim) is None  # no Node anywhere
    monkeypatch.setattr(apps.shutil, "which", lambda name: str(tmp_path / "node.cmd"))
    assert apps.npm_shim_target(shim) is None  # Node through another batch file: no gain
    (npm / "node.exe").write_text("")
    script.unlink()
    assert apps.npm_shim_target(shim) is None


def test_the_chat_starts_without_the_shim_only_on_windows(tmp_path, monkeypatch):
    npm, shim, script = npm_folder(tmp_path, NEW_SHIM, ("node_modules", "@anthropic-ai", "claude-code", "cli.js"))
    (npm / "node.exe").write_text("")
    monkeypatch.setattr(apps, "WINDOWS", True)
    assert apps.launch_command(apps.CLAUDE, str(shim), "hi", tmp_path)[:2] == [str(npm / "node.exe"), str(script)]
    assert apps.launch_command(apps.CLAUDE, str(shim), "hi", tmp_path)[-1] == "hi"
    monkeypatch.setattr(apps, "WINDOWS", False)
    assert apps.launch_command(apps.CLAUDE, str(shim), "hi", tmp_path)[0] == str(shim)
