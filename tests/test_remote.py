import json
import os
import subprocess
import sys
import time

import pytest

from full_fat import apps, cli, prompts, remote, state
from test_cli import env, launch_world, setup_args  # noqa: F401  (env is a fixture)


def fake_claude(tmp_path, auth: dict | None, help_text: str):
    """A stand-in Claude Code that answers `auth status` with auth (JSON) and --help with help_text."""
    if os.name == "nt":
        pytest.skip("a POSIX shell stand-in")
    p = tmp_path / "fake-claude"
    out = json.dumps(auth) if auth is not None else "not json"
    p.write_text("#!/bin/sh\n"
                 f'if [ "$1" = auth ]; then echo \'{out}\'; exit 0; fi\n'
                 f'if [ "$1" = --help ]; then echo \'{help_text}\'; exit 0; fi\n'
                 "exit 1\n")
    p.chmod(0o755)
    return str(p)


ACCOUNT = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}
HELP = "  --remote-control [name]   Start an interactive session with Remote Control enabled"


@pytest.fixture(autouse=True)
def no_api_env(monkeypatch):
    for k in remote.NOT_ACCOUNT_ENV:
        monkeypatch.delenv(k, raising=False)


def test_available_with_a_claude_account_and_a_new_claude_code(tmp_path):
    assert remote.unavailable(fake_claude(tmp_path, ACCOUNT, HELP)) is None


def test_old_claude_code_keeps_the_terminal(tmp_path):
    assert remote.unavailable(fake_claude(tmp_path, ACCOUNT, "  --resume")) == "old"


@pytest.mark.parametrize("auth", [{"loggedIn": True, "authMethod": "api_key"},
                                  {"authMethod": "claude.ai", "apiProvider": "bedrock"}, None])
def test_api_keys_other_providers_and_unknown_sign_in_keep_the_terminal(tmp_path, auth):
    assert remote.unavailable(fake_claude(tmp_path, auth, HELP)) == "account"


def test_an_api_key_in_the_environment_keeps_the_terminal(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://localhost:1")
    assert remote.unavailable(fake_claude(tmp_path, ACCOUNT, HELP)) == "account"


def test_a_missing_or_broken_claude_keeps_the_terminal(tmp_path):
    assert remote.unavailable(str(tmp_path / "nothing")) == "account"


def write_session(config, pid, **fields):
    (config / "sessions").mkdir(parents=True, exist_ok=True)
    data = {"pid": pid, "startedAt": int(time.time() * 1000), **fields}
    (config / "sessions" / f"{pid}.json").write_text(json.dumps(data))


def test_session_url_from_claude_codes_session_file(tmp_path):
    write_session(tmp_path, 4242, bridgeSessionId=None)
    assert remote.session_url(4242, time.time(), tmp_path) is None  # not connected yet
    write_session(tmp_path, 4242, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    assert remote.session_url(4242, time.time(), tmp_path) == \
        "https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"


@pytest.mark.parametrize("sid", ["session_x/../../evil", "https://example.com", "", 5])
def test_session_url_only_accepts_a_session_id(tmp_path, sid):
    write_session(tmp_path, 7, bridgeSessionId=sid)
    assert remote.session_url(7, time.time(), tmp_path) is None


def test_session_url_ignores_a_file_left_by_an_earlier_program(tmp_path):
    write_session(tmp_path, 7, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2", startedAt=1000)
    assert remote.session_url(7, time.time(), tmp_path) is None
    write_session(tmp_path, 8, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    (tmp_path / "sessions" / "7.json").write_text((tmp_path / "sessions" / "8.json").read_text())
    assert remote.session_url(7, time.time(), tmp_path) is None  # another process's record


def test_session_url_uses_claude_config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    write_session(tmp_path / "cfg", 9, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    assert remote.session_url(9, time.time()) is not None


def test_watch_opens_the_chat_once_and_stops_with_the_chat(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    folder = tmp_path / "ws"
    folder.mkdir()
    ticks = {"n": 0}

    def running():
        ticks["n"] += 1
        if ticks["n"] == 3:  # Remote Control connects a little after the start
            write_session(tmp_path / "cfg", 11, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
        return ticks["n"] < 8
    opened = []
    url = remote.watch(11, folder, [], time.time(), still_running=running, open_link=opens(opened),
                       sleep=lambda s: None)
    assert opened == ["https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"] == [url]


def opens(opened, ok=True):
    """A stand-in for apps.open_link that records the link and says whether the system took it."""
    def open_link(url):
        opened.append(url)
        return ok
    return open_link


def test_a_link_the_system_refused_does_not_count_as_opened(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    write_session(tmp_path / "cfg", 13, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    ticks = iter(range(5))
    opened, state = [], {}
    assert remote.watch(13, tmp_path, [], time.time(), still_running=lambda: next(ticks) < 4,
                        open_link=opens(opened, ok=False), sleep=lambda s: None, state=state) is None
    assert len(opened) == 1  # tried once, not again every second
    assert "opened" not in state


def test_the_link_counts_as_opened_while_the_chat_still_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    write_session(tmp_path / "cfg", 14, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    state, seen = {}, []

    def running():
        seen.append(state.get("opened"))
        return len(seen) < 3
    remote.watch(14, tmp_path, [], time.time(), still_running=running, open_link=opens([]),
                 sleep=lambda s: None, state=state)
    assert seen[1] == "https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"


def test_an_error_in_one_tick_does_not_stop_the_helper(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    write_session(tmp_path / "cfg", 15, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    calls = []

    def sync(self):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("something unexpected")
        return []
    monkeypatch.setattr(remote.plots.Copier, "sync", sync)
    ticks = iter(range(4))
    assert remote.watch(15, tmp_path, [], time.time(), still_running=lambda: next(ticks) < 3,
                        open_link=opens([]), sleep=lambda s: None) is not None
    assert len(calls) == 4  # every tick and the last copy


def test_finish_keeps_a_link_still_being_opened(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    import threading  # noqa: PLC0415

    class Running:
        pid = 4322

        def poll(self):
            return None
    write_session(tmp_path / "cfg", 4322, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    handed, release = threading.Event(), threading.Event()

    def slow_open(url):  # the system's opener is slow to answer (apps.open_link waits up to 20 s)
        handed.set()
        release.wait(10)
        return True
    monkeypatch.setattr(apps, "open_link", slow_open)
    h = remote.start_thread(Running(), tmp_path, [])
    assert handed.wait(10)
    try:
        assert h.finish(timeout=0.1) == "https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"
    finally:
        release.set()
        h.join(10)


def test_watch_opens_nothing_when_claude_code_never_connects(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    ticks = iter(range(5))
    opened = []
    assert remote.watch(12, tmp_path, [], time.time(), still_running=lambda: next(ticks) < 4,
                        open_link=opens(opened), sleep=lambda s: None) is None
    assert opened == []


def test_launch_command_adds_remote_control_before_the_greeting(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    cmd = apps.launch_command(apps.CLAUDE, "claude", "Hi.", tmp_path, remote.NAME)
    assert cmd[-3:] == ["--remote-control", "Full Fat", "Hi."]
    assert "--remote-control" not in apps.launch_command(apps.CLAUDE, "claude", "Hi.", tmp_path)
    assert "--remote-control" not in apps.launch_command(apps.CODEX, "codex", "Hi.", tmp_path, remote.NAME)


# ---------------------------------------------------------------------------- full-fat launch

REAL_POPEN = subprocess.Popen


class FakeChat:
    """Stand-in for subprocess.Popen: each chat started (no other arguments) ends with the next exit code."""

    def __init__(self, codes):
        self.codes, self.started = list(codes), []

    def __call__(self, cmd, **kw):
        if kw:  # not a chat: `claude auth status` and the like
            return REAL_POPEN(cmd, **kw)
        self.started.append(cmd)
        code, pid = self.codes.pop(0), 4000 + len(self.started)

        class P:
            def __init__(p):
                p.pid, p.returncode = pid, None

            def wait(p):
                p.returncode = code
                return code

            def poll(p):
                return p.returncode

            def __enter__(p):
                return p

            def __exit__(p, *exc):
                return False
        return P()


class FakeHelper:
    def __init__(self, proc, folder, opened=None):
        self.proc, self.folder, self.opened, self.finished = proc, folder, opened, False
        self.problem = None

    def finish(self):
        self.finished = True
        return self.opened


@pytest.fixture
def launch(env, monkeypatch):
    """full-fat launch with everything faked; returns what it would exec, the chats it would start (a browser
    chat runs while Full Fat waits) and the helpers it started."""
    tmp_path, conf = env
    w, seen = launch_world(env, monkeypatch)
    helpers = []
    chats = FakeChat([0])
    monkeypatch.setattr(cli.subprocess, "Popen", chats)

    def start(proc, folder, dirs):
        helpers.append(FakeHelper(proc, folder))
        return helpers[-1]
    monkeypatch.setattr(remote, "start_thread", start)
    return tmp_path, seen, helpers, chats


def test_launch_opens_claude_in_the_browser_by_default(launch, monkeypatch, capsys):
    tmp_path, seen, helpers, chats = launch
    monkeypatch.setattr(remote, "unavailable", lambda exe: None)
    assert cli.main(["launch", "--yes"]) == 0
    assert "cmd" not in seen  # Full Fat waits for this chat instead of handing over the process
    assert chats.started[0][-3:] == ["--remote-control", "Full Fat", prompts.INTRO_MESSAGE]
    assert len(chats.started) == 1
    assert [(h.proc.pid, h.folder, h.finished) for h in helpers] == [(4001, tmp_path / "ws", True)]
    out = " ".join(capsys.readouterr().out.split())
    assert "also opens in your web browser" in out and "https://claude.ai/code" in out
    assert "closing it ends the chat" in out and "/exit" in out and "sign in to claude.ai" in out


def test_a_refused_browser_chat_starts_again_in_the_terminal(launch, monkeypatch, capsys):
    tmp_path, seen, helpers, chats = launch
    monkeypatch.setattr(remote, "unavailable", lambda exe: None)
    chats.codes = [1, 7]  # Remote Control refused at once, then the Terminal chat ends with 7
    assert cli.main(["launch", "--yes"]) == 7
    assert len(chats.started) == 2 and "--remote-control" in chats.started[0]
    assert "--remote-control" not in chats.started[1] and chats.started[1][-1] == prompts.INTRO_MESSAGE
    assert helpers[0].finished and len(helpers) == 1  # the browser helper stopped, no new one
    assert "stays in this window" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("code", [0, 130])
def test_quitting_a_browser_chat_at_once_does_not_start_it_again(launch, monkeypatch, capsys, code):
    tmp_path, seen, helpers, chats = launch
    monkeypatch.setattr(remote, "unavailable", lambda exe: None)
    chats.codes = [code]
    assert cli.main(["launch", "--yes"]) == code
    assert len(chats.started) == 1
    assert "stays in this window" not in capsys.readouterr().out


@pytest.mark.parametrize("code,seconds,opened,expected", [
    (1, 3, None, True), (2, 14, None, True),
    (0, 3, None, False),             # quit normally
    (130, 3, None, False), (0xC000013A, 3, None, False), (-2, 3, None, False),  # Ctrl+C or a signal
    (1, 60, None, False),            # ran for a while: an error during the chat, not a refusal
    (1, 3, "https://claude.ai/code/session_x", False),  # it did open in the browser
])
def test_refused_tells_a_refusal_from_a_normal_end(code, seconds, opened, expected):
    assert remote.refused(code, seconds, opened) is expected


def test_the_helper_thread_stops_when_asked_and_reports_the_link(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))

    class Running:
        pid = 4321

        def poll(self):
            return None  # Claude Code still runs; finish() must stop the helper anyway
    write_session(tmp_path / "cfg", 4321, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    opened = []
    monkeypatch.setattr(apps, "open_link", opens(opened))
    h = remote.start_thread(Running(), tmp_path, [])
    deadline = time.monotonic() + 10
    while not opened and time.monotonic() < deadline:
        time.sleep(0.05)
    assert h.finish() == "https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"
    assert not h.is_alive()


@pytest.mark.skipif(os.name == "nt", reason="Windows runs the chat app with subprocess instead of exec")
@pytest.mark.parametrize("why", ["account", "old"])
def test_launch_keeps_the_terminal_when_the_browser_is_unavailable(launch, monkeypatch, capsys, why):
    tmp_path, seen, helpers, chats = launch
    monkeypatch.setattr(remote, "unavailable", lambda exe: why)
    assert cli.main(["launch", "--yes"]) == 0
    assert "--remote-control" not in seen["cmd"] and seen["cmd"][-1] == prompts.INTRO_MESSAGE
    assert helpers == []
    assert "Your chat stays in this window" in " ".join(capsys.readouterr().out.split())


@pytest.mark.skipif(os.name == "nt", reason="Windows runs the chat app with subprocess instead of exec")
def test_open_in_terminal_keeps_claude_in_the_terminal(launch, monkeypatch):
    tmp_path, seen, helpers, chats = launch
    monkeypatch.setattr(remote, "unavailable", lambda exe: pytest.fail("checked the browser"))
    assert cli.main(["launch", "--yes", "--open-in", "terminal"]) == 0
    assert "--remote-control" not in seen["cmd"] and helpers == []
    state.save({"claude_in": "terminal"})
    assert cli.main(["launch", "--yes"]) == 0
    assert "--remote-control" not in seen["cmd"] and helpers == []
    monkeypatch.setattr(remote, "unavailable", lambda exe: None)
    assert cli.main(["launch", "--yes", "--open-in", "browser"]) == 0
    assert "--remote-control" in chats.started[-1]


def test_setup_remembers_where_claude_chats_open(env, capsys):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert state.load()["claude_in"] == "browser"
    out = " ".join(capsys.readouterr().out.split())
    assert "Claude chats also open in your web browser" in out and "closing it ends the chat" in out
    assert cli.main(setup_args(tmp_path, conf, "--open-in", "terminal")) == 0
    assert state.load()["claude_in"] == "terminal"
    assert "Claude chats also open in your web browser" not in capsys.readouterr().out
    assert cli.main(setup_args(tmp_path, conf, "--open-in", "app")) == 0  # a ChatGPT choice: Claude's stays
    assert state.load()["claude_in"] == "terminal"


def test_a_plot_list_problem_is_told_after_the_chat(launch, monkeypatch, capsys):
    tmp_path, seen, helpers, chats = launch
    monkeypatch.setattr(remote, "unavailable", lambda exe: None)

    def start(proc, folder, dirs):
        helpers.append(FakeHelper(proc, folder, opened="https://claude.ai/code/session_x"))
        helpers[-1].problem = "Full Fat could not update its list of the plot pictures"
        return helpers[-1]
    monkeypatch.setattr(remote, "start_thread", start)
    assert cli.main(["launch", "--yes"]) == 0
    assert "could not update its list" in " ".join(capsys.readouterr().out.split())


def test_finish_does_not_count_a_refused_link_while_the_helper_is_slow_to_stop(tmp_path, monkeypatch):
    import threading  # noqa: PLC0415
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))

    class Running:
        pid = 4323

        def poll(self):
            return None
    write_session(tmp_path / "cfg", 4323, bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    refused_once, release = threading.Event(), threading.Event()

    def refuse(url):
        refused_once.set()
        return False
    monkeypatch.setattr(apps, "open_link", refuse)
    real_sync = remote.plots.Copier.sync

    def slow_sync(self):  # the last copy of the plots takes a while
        if refused_once.is_set():
            release.wait(10)
        return real_sync(self)
    monkeypatch.setattr(remote.plots.Copier, "sync", slow_sync)
    h = remote.start_thread(Running(), tmp_path, [])
    assert refused_once.wait(10)
    try:
        assert h.finish(timeout=0.1) is None
    finally:
        release.set()
        h.join(10)


def test_a_claude_started_through_a_batch_file_is_found_by_folder(tmp_path):
    """npm's claude.cmd on Windows: the process Full Fat starts is cmd.exe, and Claude Code (node) records the
    session under its own process ID."""
    folder = tmp_path / "Full Fat"
    sid = "session_01GJRQ6enC4B5E8duDNG3uJ2"
    since = time.time()
    write_session(tmp_path, 500, cwd=str(tmp_path / "other"), bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ9")
    write_session(tmp_path, 501, cwd=str(folder), bridgeSessionId=sid, startedAt=1000)  # an earlier chat
    assert remote.folder_session_url(folder, since, tmp_path) is None
    write_session(tmp_path, 502, cwd=str(folder) + os.sep)
    assert remote.folder_session_url(folder, since, tmp_path) is None  # not connected yet
    write_session(tmp_path, 502, cwd=str(folder) + os.sep, bridgeSessionId=sid)
    assert remote.folder_session_url(folder, since, tmp_path) == f"https://claude.ai/code/{sid}"
    write_session(tmp_path, 503, cwd=str(folder))  # a second chat in the folder: which one is ours?
    assert remote.folder_session_url(folder, since, tmp_path) is None


def test_the_folder_match_is_strict(tmp_path):
    folder = tmp_path / "Full Fat"
    folder.mkdir()
    sid = "session_01GJRQ6enC4B5E8duDNG3uJ2"
    since = time.time()
    write_session(tmp_path, 600, cwd=str(folder), bridgeSessionId=sid, startedAt=int((since - 3) * 1000))
    assert remote.folder_session_url(folder, since, tmp_path) is None  # started before Full Fat's chat
    write_session(tmp_path, 600, cwd=str(folder), bridgeSessionId=sid, kind="background")
    assert remote.folder_session_url(folder, since, tmp_path) is None  # not a chat in a window
    write_session(tmp_path, 600, cwd=str(folder), bridgeSessionId=sid, kind="interactive")
    assert remote.folder_session_url(folder, since, tmp_path) is not None
    link = tmp_path / "link"
    try:
        link.symlink_to(folder, target_is_directory=True)
    except OSError:  # Windows without the right to make links
        return
    write_session(tmp_path, 600, cwd=str(link), bridgeSessionId=sid)  # the same folder, written another way
    assert remote.folder_session_url(folder, since, tmp_path) is not None


def test_watch_finds_a_batch_file_claude_by_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    folder = tmp_path / "ws"
    folder.mkdir()
    write_session(tmp_path / "cfg", 77, cwd=str(folder), bridgeSessionId="session_01GJRQ6enC4B5E8duDNG3uJ2")
    for by_folder, want in ((False, []), (True, ["https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"])):
        ticks = iter(range(5))
        opened = []
        remote.watch(76, folder, [], time.time(), still_running=lambda: next(ticks) < 3, open_link=opens(opened),
                     sleep=lambda s: None, by_folder=by_folder)
        assert opened == want


def test_only_a_batch_file_claude_is_matched_by_folder():
    assert remote.through_batch_file([r"C:\Users\me\AppData\Roaming\npm\claude.CMD", "--x"])
    assert remote.through_batch_file(["claude.bat"])
    assert not remote.through_batch_file([r"C:\Users\me\.local\bin\claude.exe"])
    assert not remote.through_batch_file(["/usr/bin/claude"]) and not remote.through_batch_file(None)
