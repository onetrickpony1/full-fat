import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import make_fetcher
from full_fat import apps, cli, jasp, launcher, link, prompts, state
from full_fat.ui import UI

REAL = "[General]\naiEnabled=true\nshowRSyntax=false\n"


@pytest.fixture
def env(tmp_path, monkeypatch, fake_github):
    monkeypatch.setattr(prompts, "fetch", make_fetcher(fake_github))
    conf = tmp_path / "jasp" / "JASP.conf"
    conf.parent.mkdir()
    conf.write_text(REAL)
    monkeypatch.setattr(jasp, "running", lambda: False)
    monkeypatch.setattr("full_fat.ui.time.sleep", lambda s: None)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    fake = tmp_path / "bin" / "claude"  # a stand-in Claude Code: never touch a real one
    fake.parent.mkdir()
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(fake))
    monkeypatch.setenv("FULL_FAT_CODEX", str(tmp_path / "bin" / "no-codex"))
    monkeypatch.setattr(apps, "install", lambda app: pytest.fail("installed without consent"))
    return tmp_path, conf


def setup_args(tmp_path, conf, *extra):
    return ["setup", "--yes", "--dir", str(tmp_path / "ws"), "--settings-file", str(conf), "--jasp-version",
            "0.98.1", "--app", "claude", "--no-install-apps", "--no-sign-in", "--no-launcher", *extra]


def setup_in_own_folder(monkeypatch, args, answer="y"):
    """Setup in a folder that already has the user's files: --yes refuses those, so answer the question."""
    args = [x for x in args if x != "--yes"] + ["--no-start"]
    asked = []

    def inp(prompt):
        asked.append(prompt)
        return answer if "Use this folder anyway" in prompt else ""
    monkeypatch.setattr(cli, "UI", lambda yes=False: UI(yes=yes, inp=inp))
    try:
        return cli.main(args)
    finally:
        monkeypatch.setattr(cli, "UI", UI)
        assert any("Use this folder anyway" in q for q in asked)


def store_of(conf):
    return jasp.Store("ini", "JASP", path=conf)


# ---------------------------------------------------------------------------- setup and JASP's setting

def test_setup_leaves_the_setting_off(env, capsys):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert conf.read_text() == REAL  # not switched on
    assert (tmp_path / "ws" / "AGENTS.md").is_file()
    st = state.load()
    assert st["dir"] == str(tmp_path / "ws") and st["apps"] == ["claude"]
    assert st["jasp_changes"][0]["previous"] is None
    backups = list(state.backup_dir().iterdir())
    assert len(backups) == 1 and backups[0].read_text() == REAL
    assert "== Done" in capsys.readouterr().out


def test_setup_switches_off_what_an_older_full_fat_left_on(env, monkeypatch):
    tmp_path, conf = env
    state.save({"jasp_changes": [{"store": store_of(conf).to_json(), "previous": None}]})
    conf.write_text(REAL + "rpcServerEnabled=true\n")
    monkeypatch.setattr(jasp, "running", lambda: True)  # also while JASP runs: it never writes the key back
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert "rpcServerEnabled" not in conf.read_text()


def test_setup_keeps_the_users_own_setting(env, capsys):
    tmp_path, conf = env
    conf.write_text("[General]\nrpcServerEnabled=true\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert "rpcServerEnabled=true" in conf.read_text()
    assert "stays on" in capsys.readouterr().out
    assert cli.main(["uninstall", "--yes"]) == 0
    assert conf.read_text() == "[General]\nrpcServerEnabled=true\n"


@pytest.mark.parametrize("where", ["chat folder", "JASP-AI"])
def test_setup_switches_off_what_the_old_setup_script_left_on(env, monkeypatch, capsys, where):
    """The old setup.sh switched the setting on for good and kept no record: that is not the user's own (#22)."""
    tmp_path, conf = env
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    conf.write_text(REAL + "rpcServerEnabled=true\n")
    old = tmp_path / ("ws" if where == "chat folder" else "JASP-AI")
    old.mkdir()
    (old / "AGENTS.md").write_text("# JASP workspace\n\nWhat setup.sh wrote.\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    out = capsys.readouterr().out
    assert "stays on" not in out and "old setup script" in out
    assert conf.read_text() == REAL and state.load()["jasp_changes"][0]["previous"] is None
    assert connect(World(conf), monkeypatch, conf)
    assert conf.read_text() == REAL


def test_setup_keeps_the_users_own_setting_next_to_a_full_fat_folder(env, capsys):
    """A folder with Full Fat's manifest is not the old script's: the setting stays the user's own."""
    tmp_path, conf = env
    conf.write_text(REAL + "rpcServerEnabled=true\n")
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "AGENTS.md").write_text("# JASP workspace\n")
    (tmp_path / "ws" / ".full-fat.json").write_text("{}")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert "stays on" in capsys.readouterr().out and "rpcServerEnabled=true" in conf.read_text()


def test_setup_says_plainly_when_the_folder_is_a_file(env, capsys):
    tmp_path, conf = env
    notes = tmp_path / "notes.txt"
    notes.write_text("mine")
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(notes)
    assert cli.main(args) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert f"{notes} is a file, not a folder." in out and "Traceback" not in out
    assert notes.read_text() == "mine"
    args[args.index("--dir") + 1] = str(notes / "Full Fat")
    assert cli.main(args) == 1
    assert f"{notes} is a file, not a folder." in " ".join(capsys.readouterr().out.split())


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="POSIX file modes; root may write anywhere")
def test_setup_says_plainly_when_it_may_not_write_there(env, capsys, monkeypatch):
    tmp_path, conf = env
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        args = setup_args(tmp_path, conf)
        args[args.index("--dir") + 1] = str(ro / "Full Fat")
        assert cli.main(args) == 1
        assert f"Full Fat may not make {ro / 'Full Fat'}: you can't write in {ro}." in " ".join(
            capsys.readouterr().out.split())
        # a problem only the writing finds (another system's rights) is a message too, not a traceback
        monkeypatch.setattr(cli, "folder_problem", lambda folder: None)
        assert cli.main(args) == 1
        out = " ".join(capsys.readouterr().out.split())
        assert f"Full Fat could not write the chat folder {ro / 'Full Fat'} (Permission denied)." in out
    finally:
        ro.chmod(0o755)


@pytest.mark.parametrize("where", ["home", "above home", "codex home", "above codex home", "claude settings",
                                   "above claude settings", "inside claude settings"])
def test_setup_refuses_folders_whose_settings_apply_everywhere(env, monkeypatch, capsys, where):
    tmp_path, conf = env
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text('model = "mine"\n')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex" / ".codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude" / ".claude"))
    folder = {"home": home, "above home": tmp_path, "codex home": tmp_path / "codex" / ".codex",
              "above codex home": tmp_path / "codex", "claude settings": tmp_path / "claude" / ".claude",
              "above claude settings": tmp_path / "claude",
              "inside claude settings": tmp_path / "claude" / ".claude" / "projects"}[where]
    before = sorted(p for p in tmp_path.rglob("*") if "ff-config" not in p.parts)
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(folder)
    assert cli.main(args) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "does not use it" in out and "== Done" not in out
    assert sorted(p for p in tmp_path.rglob("*") if "ff-config" not in p.parts) == before
    assert (home / ".codex" / "config.toml").read_text() == 'model = "mine"\n'


def test_setup_refuses_a_folder_with_other_files_under_yes(env, capsys):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude/settings.json").write_text("{}")
    (ws / "AGENTS.md").write_text("my project\n")
    assert cli.main(setup_args(tmp_path, conf)) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "already has files that Full Fat did not make" in out and "without --yes" in out
    assert sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*")) == [".claude", ".claude/settings.json",
                                                                          "AGENTS.md"]
    assert (ws / "AGENTS.md").read_text() == "my project\n"


@pytest.mark.parametrize("answer", ["n", None])
def test_setup_asks_before_using_a_folder_with_other_files(env, monkeypatch, answer):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "notes.txt").write_text("mine")

    def inp(prompt):
        if answer is None:
            raise EOFError
        return answer if "Use this folder anyway" in prompt else ""
    a = cli.parser().parse_args([x for x in setup_args(tmp_path, conf) if x != "--yes"] + ["--no-start"])
    assert cli.cmd_setup(a, UI(inp=inp)) == 1
    assert [p.name for p in ws.iterdir()] == ["notes.txt"]
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    assert (ws / "AGENTS.md").is_file() and (ws / "notes.txt").read_text() == "mine"
    assert cli.main(setup_args(tmp_path, conf)) == 0  # Full Fat's folder now: no question


def test_setup_uses_a_folder_holding_only_system_files_without_asking(env):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    for name in (".DS_Store", "desktop.ini", "Thumbs.db"):
        (ws / name).write_bytes(b"\0")
    assert cli.main(setup_args(tmp_path, conf)) == 0


SETUP_SH_CODEX = "# Full Fat: Codex settings for this folder (used once you trust the folder).\nmodel = \"x\"\n"


def test_setup_uses_a_folder_from_the_old_setup_without_asking(env, capsys):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    (ws / ".codex").mkdir(parents=True)
    (ws / "jasp" / "personas").mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# JASP workspace\nold\n")
    (ws / ".codex" / "config.toml").write_text(SETUP_SH_CODEX)
    (ws / "jasp" / "personas" / "alfred.md").write_text("Persona: Alfred\n")
    (ws / "jasp" / "source.txt").write_text("Downloaded\n")
    (ws / "CLAUDE.md").write_text("@AGENTS.md\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert "already has files" not in capsys.readouterr().out


@pytest.mark.parametrize("marker", ["AGENTS.md", ".codex/config.toml"])
def test_setup_asks_about_a_folder_from_the_old_setup_that_has_other_files(env, capsys, marker):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    (ws / ".codex").mkdir(parents=True)
    (ws / marker).write_text("# JASP workspace\nold\n" if marker == "AGENTS.md" else SETUP_SH_CODEX)
    (ws / "notes.txt").write_text("mine")
    assert cli.main(setup_args(tmp_path, conf)) == 1
    assert "already has files that Full Fat did not make" in " ".join(capsys.readouterr().out.split())
    assert sorted(p.name for p in ws.rglob("*") if p.is_file()) == sorted([Path(marker).name, "notes.txt"])


def test_setup_after_uninstall_keeps_the_files_you_changed(env, monkeypatch, capsys):
    # uninstall keeps Full Fat's files you changed and drops its record: they are yours, not an old setup's
    tmp_path, conf = env
    ws = tmp_path / "ws"
    assert cli.main(setup_args(tmp_path, conf)) == 0
    cx, ann = ws / ".codex" / "config.toml", ws / ".claude" / "commands" / "annotate.md"
    cx.write_text(cx.read_text() + 'model = "o3"\n')
    ann.write_text(ann.read_text() + "My extra rule.\n")
    mine_cx, mine_ann = cx.read_text(), ann.read_text()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert cx.read_text() == mine_cx and not (ws / ".full-fat.json").exists()
    assert cli.main(setup_args(tmp_path, conf)) == 1  # --yes: not a folder of Full Fat's any more
    assert "already has files that Full Fat did not make" in " ".join(capsys.readouterr().out.split())
    assert cx.read_text() == mine_cx and ann.read_text() == mine_ann
    (ws / "data.csv").write_text("1\n")
    assert cli.main(setup_args(tmp_path, conf)) == 1
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    assert [p.read_text() for p in cx.parent.glob("config.toml.old-*")] == [mine_cx]
    assert [p.read_text() for p in ann.parent.glob("annotate.md.old-*")] == [mine_ann]
    assert (ws / "data.csv").read_text() == "1\n"


def test_too_old(env, capsys):
    tmp_path, conf = env
    args = setup_args(tmp_path, conf)
    args[args.index("0.98.1")] = "0.97.1"
    assert cli.main(args) == 1
    assert "needs JASP 0.98.0 or newer" in capsys.readouterr().out
    assert conf.read_text() == REAL


def test_no_chat_app_means_not_done(env, monkeypatch, capsys):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(tmp_path / "missing"))
    assert cli.main(setup_args(tmp_path, conf)) == 1
    out = capsys.readouterr().out
    assert "Not finished" in out and "== Done" not in out


def test_yes_never_installs_but_install_apps_does(env, monkeypatch, capsys):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(tmp_path / "missing"))
    args = [a for a in setup_args(tmp_path, conf) if a != "--no-install-apps"]
    assert cli.main(args) == 1  # apps.install fails the test if it is called
    assert "only when you say so" in capsys.readouterr().out
    done = []

    def install(app):
        done.append(app.key)
        (tmp_path / "missing").write_text("")
        return True
    monkeypatch.setattr(apps, "install", install)
    assert cli.main(args + ["--install-apps"]) == 0 and done == ["claude"]


def test_closed_input_does_not_install(env, monkeypatch):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(tmp_path / "missing"))

    def no_input(prompt):
        raise EOFError
    assert cli.ensure_app(apps.CLAUDE, UI(inp=no_input), may_install=True, may_sign_in=False) is None


def test_rerun_and_careful_is_remembered(env):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf, "--careful"))
    (tmp_path / "ws" / "mine.txt").write_text("x")
    cli.main(setup_args(tmp_path, conf))
    s = json.loads((tmp_path / "ws" / ".claude" / "settings.json").read_text())
    assert "mcp__jasp__jasp_analysis_run" not in s["permissions"]["allow"]  # still careful
    assert (tmp_path / "ws" / "mine.txt").read_text() == "x"
    cli.main(setup_args(tmp_path, conf, "--no-careful"))
    s = json.loads((tmp_path / "ws" / ".claude" / "settings.json").read_text())
    assert "mcp__jasp__jasp_analysis_run" in s["permissions"]["allow"]


def test_first_run_notes_say_how_to_trust(env, capsys):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    out = " ".join(capsys.readouterr().out.split())
    assert 'Press the Down arrow once, so that "Yes, I trust this folder" is picked, then press Enter' in out
    assert "Open a new Terminal window and type: full-fat launch" in out


def test_setup_fails_when_connector_fails(env, monkeypatch, capsys):
    tmp_path, conf = env
    from full_fat import connector
    monkeypatch.setattr(connector, "warm", lambda server, cwd, timeout=300: (
        False, "error: Building source distributions is disabled, but attempted to build `cryptography`"))
    assert cli.main(setup_args(tmp_path, conf)) == 1
    out = capsys.readouterr().out
    assert "could not be prepared" in out and "no ready-made version" in out and "Almost done" in out
    assert "internet" not in out


def test_default_command_is_setup(env, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "cmd_setup", lambda a, ui: seen.setdefault("cmd", a.cmd) and 0)
    cli.main(["--yes", "--no-launcher"])
    assert seen["cmd"] == "setup"


# ---------------------------------------------------------------------------- starting a chat

class World:
    """A pretend JASP that reads rpcServerEnabled only when it starts, as the real one does."""

    def __init__(self, conf, running=False, server=False):
        self.conf, self.is_up, self.server, self.starts = conf, running, server, []

    def running(self):
        return self.is_up

    def ping(self, host, port):
        return self.is_up and self.server

    def open(self, _j):
        self.is_up = True
        self.server = store_of(self.conf).enabled()
        self.starts.append(self.server)
        return True


def connect(world, monkeypatch, conf, answers=("",)):
    monkeypatch.setattr(jasp, "open_jasp", world.open)
    j = jasp.detect(str(conf), "0.98.1")
    it = iter(answers)

    def inp(prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    return cli.connect(j, "127.0.0.1", 48164, UI(inp=inp), is_running=world.running, ping=world.ping, start_wait=1)


def test_connect_when_jasp_is_closed(env, monkeypatch):
    tmp_path, conf = env
    w = World(conf)
    assert connect(w, monkeypatch, conf)
    assert w.starts == [True]  # JASP started with its connection on
    assert w.ping("", 0)  # still answering
    assert "rpcServerEnabled" not in conf.read_text()  # but the setting is off again on disk
    w.is_up = False
    w.open(None)  # the next JASP start without Full Fat
    assert w.starts[-1] is False


def test_connect_when_jasp_already_answers(env, monkeypatch):
    tmp_path, conf = env
    state.save({"jasp_changes": [{"store": store_of(conf).to_json(), "previous": None}]})
    conf.write_text(REAL + "rpcServerEnabled=true\n")  # left on by an interrupted start
    w = World(conf, running=True, server=True)
    assert connect(w, monkeypatch, conf)
    assert w.starts == [] and "rpcServerEnabled" not in conf.read_text()


def test_connect_asks_to_close_jasp_without_its_connection(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf, running=True, server=False)
    polls = {"n": 0}

    def running():
        polls["n"] += 1
        if polls["n"] > 3:
            w.is_up = False  # the user closes JASP
        return w.is_up
    w.running = running
    assert connect(w, monkeypatch, conf)
    out = capsys.readouterr().out
    assert "close JASP" in out and w.starts == [True]
    assert "rpcServerEnabled" not in conf.read_text()


def test_connect_switches_off_when_stopped(env, monkeypatch):
    tmp_path, conf = env
    w = World(conf)

    def open_and_stop(_j):
        assert store_of(conf).enabled()
        raise KeyboardInterrupt
    monkeypatch.setattr(jasp, "open_jasp", open_and_stop)
    with pytest.raises(KeyboardInterrupt):
        cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=w.running, ping=w.ping)
    assert "rpcServerEnabled" not in conf.read_text()


def test_connect_gives_up_and_switches_off(env, monkeypatch):
    tmp_path, conf = env
    w = World(conf)
    w.open = lambda _j: True  # JASP opens but never answers (for example a question nobody answers)
    assert not connect(w, monkeypatch, conf, answers=())
    assert "rpcServerEnabled" not in conf.read_text()


def test_connect_notices_when_jasp_does_not_start(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    w.open = lambda _j: True  # the start fails: JASP never shows up as running
    clock = {"t": 0.0}

    def tick():
        clock["t"] += 1
        return clock["t"]
    monkeypatch.setattr(cli.time, "monotonic", tick)
    monkeypatch.setattr("full_fat.ui.time.monotonic", tick)
    monkeypatch.setattr(jasp, "open_jasp", w.open)
    asked = []

    def inp(prompt):
        asked.append(prompt)
        raise EOFError
    assert not cli.connect(jasp.detect(str(conf), "0.98.1"), "127.0.0.1", 48164, UI(inp=inp),
                           is_running=w.running, ping=w.ping, start_wait=1000)
    assert "JASP closed again, or it did not start" in capsys.readouterr().out
    assert asked and "Open JASP yourself" in asked[0]
    assert clock["t"] < 200  # it stopped waiting soon, not after the full wait
    assert "rpcServerEnabled" not in conf.read_text()


def test_connect_keeps_the_users_own_setting(env, monkeypatch):
    tmp_path, conf = env
    conf.write_text("[General]\nrpcServerEnabled=true\n")
    w = World(conf)
    assert connect(w, monkeypatch, conf)
    assert conf.read_text() == "[General]\nrpcServerEnabled=true\n"


def test_a_setting_the_user_switched_off_since_stays_off_after_a_launch(env, monkeypatch, capsys):
    """Recorded as the user's own at setup, then switched off in JASP: a launch switched it on and left it on
    for good (#21)."""
    tmp_path, conf = env
    conf.write_text("[General]\nrpcServerEnabled=true\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    conf.write_text("[General]\nrpcServerEnabled=false\n")  # the user unticks the box in JASP
    assert connect(World(conf), monkeypatch, conf)
    assert conf.read_text() == "[General]\nrpcServerEnabled=false\n"
    assert state.load()["jasp_changes"][0]["previous"] == "false" and not link.left_on(store_of(conf))
    conf.write_text("[General]\nrpcServerEnabled=true\n")  # and on again later: now it was Full Fat's to switch
    assert connect(World(conf), monkeypatch, conf)
    assert conf.read_text() == "[General]\nrpcServerEnabled=false\n"


def test_setup_notices_the_user_switched_the_setting_off_since(env, capsys):
    tmp_path, conf = env
    conf.write_text("[General]\nrpcServerEnabled=true\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    conf.write_text("[General]\n")  # the line is gone: JASP reads off
    capsys.readouterr()
    assert cli.main(setup_args(tmp_path, conf)) == 0
    out = capsys.readouterr().out
    assert "stays on" not in out and state.load()["jasp_changes"][0]["previous"] is None


@pytest.mark.skipif(os.name == "nt", reason="Windows runs the chat app with subprocess instead of exec")
def test_launch_starts_the_chat(env, monkeypatch):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", w.open)
    monkeypatch.setattr(jasp, "ping", w.ping)
    monkeypatch.setattr(jasp, "running", w.running)
    monkeypatch.setattr(apps, "signed_in", lambda app, exe: True)
    seen = {}
    monkeypatch.setattr(cli.os, "execv", lambda exe, cmd: seen.update(cmd=cmd))
    monkeypatch.setattr(cli, "real_terminal_input", lambda: None)
    monkeypatch.setattr(cli.os, "chdir", lambda d: seen.update(cwd=d))
    assert cli.main(["launch", "--yes"]) == 0
    assert seen["cwd"] == tmp_path / "ws" and seen["cmd"][-1] == prompts.INTRO_MESSAGE
    assert "rpcServerEnabled" not in conf.read_text()


def launch_world(env, monkeypatch, *setup_extra):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf, *setup_extra)) == 0
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", w.open)
    monkeypatch.setattr(jasp, "ping", w.ping)
    monkeypatch.setattr(jasp, "running", w.running)
    monkeypatch.setattr(apps, "signed_in", lambda app, exe: True)
    seen = {}
    monkeypatch.setattr(cli.os, "execv", lambda exe, cmd: seen.update(cmd=cmd))
    monkeypatch.setattr(cli, "real_terminal_input", lambda: None)
    monkeypatch.setattr(cli.os, "chdir", lambda d: seen.update(cwd=d))
    return w, seen


def app_setup_args(tmp_path, conf):
    return [a if a != "claude" else "codex" for a in setup_args(tmp_path, conf)]


def test_setup_picks_the_chatgpt_app_when_it_is_installed(env, monkeypatch, capsys):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")  # Codex for the Terminal is not installed (env fixture)
    assert cli.main(app_setup_args(tmp_path, conf)) == 0  # done, without Codex for the Terminal
    assert state.load()["chatgpt_in"] == "app"
    out = " ".join(capsys.readouterr().out.split())
    assert "ChatGPT chats open in the ChatGPT app" in out and "Codex side" in out and "sign in" in out
    assert "close the Terminal window" in out and "picker under the message box" in out
    assert "Press Enter to send it" in out
    assert "Codex may show a welcome screen" not in out
    assert "Codex.app" not in out and "config" not in out.lower().replace("configur", "")


def test_setup_keeps_the_terminal_without_the_app(env, monkeypatch):
    tmp_path, conf = env
    fake = tmp_path / "bin" / "codex"
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    assert cli.main(app_setup_args(tmp_path, conf)) == 0
    assert state.load()["chatgpt_in"] == "terminal"
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert cli.main(app_setup_args(tmp_path, conf) + ["--open-in", "terminal"]) == 0
    assert state.load()["chatgpt_in"] == "terminal"


def test_setup_asks_where_and_defaults_to_the_app(env, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    asked = []

    def inp(prompt):
        asked.append(prompt)
        return ""
    a = cli.parser().parse_args(["setup"])
    assert cli.chatgpt_place(a, {}, UI(inp=inp)) == "app" and asked
    assert cli.chatgpt_place(a, {}, UI(inp=lambda p: "2")) == "terminal"
    assert cli.chatgpt_place(a, {"chatgpt_in": "terminal"}, UI(yes=True)) == "terminal"
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "none")
    assert cli.chatgpt_place(a, {}, UI(inp=inp)) == "terminal"


def test_launch_opens_the_chatgpt_app_after_switching_the_setting_off(env, monkeypatch, capsys):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    w, seen = launch_world(env, monkeypatch)
    state.save({"apps": ["codex"], "chatgpt_in": "app"})
    opened = []

    def open_app(url):
        assert "rpcServerEnabled" not in conf.read_text()  # off on disk before the app opens
        opened.append(url)
        return True
    monkeypatch.setattr(apps, "open_desktop_app", open_app)
    assert cli.main(["launch", "--yes"]) == 0
    assert w.starts == [True] and opened == [apps.deep_link(tmp_path / "ws", prompts.INTRO_MESSAGE)]
    assert "cmd" not in seen  # no Terminal chat
    out = " ".join(capsys.readouterr().out.split())
    assert "opening a new chat on its Codex side" in out and "close the Terminal window" in out


@pytest.mark.skipif(os.name == "nt", reason="Windows runs the chat app with subprocess instead of exec")
def test_launch_falls_back_to_the_terminal_when_the_app_does_not_open(env, monkeypatch, capsys):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    fake = tmp_path / "bin" / "codex"
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    w, seen = launch_world(env, monkeypatch)
    state.save({"apps": ["codex"], "chatgpt_in": "app"})
    monkeypatch.setattr(apps, "open_desktop_app", lambda url: False)
    assert cli.main(["launch", "--yes"]) == 0
    assert "did not open, so the chat starts here in the Terminal" in " ".join(capsys.readouterr().out.split())
    assert seen["cmd"][0] == str(fake) and seen["cmd"][-1] == prompts.INTRO_MESSAGE
    assert w.starts == [True] and "rpcServerEnabled" not in conf.read_text()


@pytest.mark.skipif(os.name == "nt", reason="Windows runs the chat app with subprocess instead of exec")
def test_launch_uses_the_terminal_when_the_app_is_gone(env, monkeypatch, capsys):
    tmp_path, conf = env
    fake = tmp_path / "bin" / "codex"
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    w, seen = launch_world(env, monkeypatch)
    state.save({"apps": ["codex"], "chatgpt_in": "app"})  # FULL_FAT_CHATGPT_APP=none: the app was removed
    monkeypatch.setattr(apps, "open_desktop_app", lambda url: pytest.fail("tried to open a missing app"))
    assert cli.main(["launch", "--yes"]) == 0
    assert "could not find the ChatGPT app" in capsys.readouterr().out
    assert seen["cmd"][0] == str(fake)


@pytest.mark.skipif(os.name == "nt", reason="Windows runs the chat app with subprocess instead of exec")
def test_launch_open_in_terminal_overrides_the_app(env, monkeypatch):
    tmp_path, conf = env
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    fake = tmp_path / "bin" / "codex"
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    w, seen = launch_world(env, monkeypatch)
    state.save({"apps": ["codex"], "chatgpt_in": "app"})
    monkeypatch.setattr(apps, "open_desktop_app", lambda url: pytest.fail("opened the app"))
    assert cli.main(["launch", "--yes", "--open-in", "terminal"]) == 0
    assert seen["cmd"][0] == str(fake)


def pretend_uv_is_installed(monkeypatch):
    """CI runners have no uv; doctor would report it missing."""
    real = shutil.which
    monkeypatch.setattr(cli.shutil, "which", lambda name, *a, **k: "/usr/bin/uvx" if name == "uvx" else real(name, *a, **k))
    monkeypatch.setattr(cli.connector, "warm", lambda server, folder: (True, ""))


def test_doctor_checks_the_app_instead_of_terminal_codex(env, monkeypatch, capsys):
    tmp_path, conf = env
    pretend_uv_is_installed(monkeypatch)
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    cli.main(app_setup_args(tmp_path, conf))
    capsys.readouterr()
    assert cli.main(["doctor", "--dir", str(tmp_path / "ws"), "--settings-file", str(conf)]) == 0
    assert "The ChatGPT app is installed" in capsys.readouterr().out
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "none")
    assert cli.main(["doctor", "--dir", str(tmp_path / "ws"), "--settings-file", str(conf)]) == 1


# ---------------------------------------------------------------------------- doctor

def test_doctor_reports(env, capsys, monkeypatch):
    tmp_path, conf = env
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    monkeypatch.setenv("FULL_FAT_CLAUDE", str(tmp_path / "missing"))
    cli.main(setup_args(tmp_path, conf))
    capsys.readouterr()
    rc = cli.main(["doctor", "--dir", str(tmp_path / "ws"), "--settings-file", str(conf)])
    out = capsys.readouterr().out
    assert "off until Full Fat opens JASP" in out and "Chat folder" in out
    assert "Claude Code is not installed" in out and rc == 1


def test_doctor_finds_a_setting_left_on(env, capsys, monkeypatch):
    tmp_path, conf = env
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    cli.main(setup_args(tmp_path, conf))
    conf.write_text(REAL + "rpcServerEnabled=true\n")
    capsys.readouterr()
    assert cli.main(["doctor", "--dir", str(tmp_path / "ws"), "--settings-file", str(conf)]) == 1
    assert "left switched on" in capsys.readouterr().out


# ---------------------------------------------------------------------------- uninstall

def test_uninstall_restores_and_removes_only_full_fats_files(env):
    tmp_path, conf = env
    conf.write_text("[General]\nrpcServerEnabled=false\n")
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    (ws / "mine.txt").write_text("x")
    (ws / "my folder").mkdir()
    (ws / "AGENTS.md").write_text("I changed this")
    assert cli.main(["uninstall", "--yes"]) == 0
    assert conf.read_text() == "[General]\nrpcServerEnabled=false\n"
    assert sorted(p.name for p in ws.iterdir()) == ["AGENTS.md", "mine.txt", "my folder"]
    assert not state.state_file().exists()


def test_uninstall_waits_for_a_launch_that_is_opening_jasp(env, capsys):
    """A launch holds the setting on and keeps records while it opens JASP: uninstall stops instead of racing."""
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    conf.write_text(REAL + "rpcServerEnabled=true\n")  # the launch switched it on
    other = link.LaunchLock()
    assert other.acquire()
    try:
        capsys.readouterr()
        assert cli.main(["uninstall", "--yes"]) == 1
        assert "opening JASP in another window" in capsys.readouterr().out
        assert (tmp_path / "ws" / "AGENTS.md").is_file() and state.state_file().exists()
        assert conf.read_text() == REAL + "rpcServerEnabled=true\n"
    finally:
        other.release()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert conf.read_text() == REAL and not (tmp_path / "ws").exists()


def test_uninstall_removes_an_untouched_folder(env):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (tmp_path / "ws").exists() and conf.read_text() == REAL


def test_uninstall_never_deletes_a_folder_full_fat_did_not_make(env):
    tmp_path, conf = env
    other = tmp_path / "other"
    other.mkdir()
    (other / "AGENTS.md").write_text("mine")
    assert cli.main(["uninstall", "--yes", "--dir", str(other)]) == 0
    assert (other / "AGENTS.md").read_text() == "mine"


def test_uninstall_with_closed_input_does_nothing(env):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))

    def no_input(prompt):
        raise EOFError
    a = cli.parser().parse_args(["uninstall"])
    assert cli.cmd_uninstall(a, UI(inp=no_input)) == 1
    assert (tmp_path / "ws" / "AGENTS.md").exists() and state.state_file().exists()


def test_setup_twice_then_uninstall_leaves_nothing(env, fake_github, capsys):
    # the second run drops a persona and the annotation prompt: their old files must not be left behind
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    (tmp_path / "ws" / "jasp/personas/socrates.md").write_text("my Socrates\n")
    for key, text in list(fake_github.items()):
        if key[1] == prompts.PERSONAS:
            fake_github[key] = json.dumps([x for x in json.loads(text) if x["id"] not in ("e1", "s1")])
        elif key[1] == prompts.SETTINGS:
            fake_github[key] = "\n".join(ln for ln in text.split("\n") if "aiAnnotationPrompt" not in ln
                                         and not ln.strip().startswith(('"Second', '/*')))
    assert cli.main(setup_args(tmp_path, conf)) == 0
    ws = tmp_path / "ws"
    assert not (ws / "jasp/personas/evelyn.md").exists()
    assert not (ws / ".claude/commands/annotate.md").exists()
    out = " ".join(capsys.readouterr().out.split())
    assert f"Full Fat no longer needs {ws / 'jasp/personas/evelyn.md'}, so it was removed." in out
    assert f"{ws / 'jasp/personas/socrates.md'} is yours now (you changed it), so Full Fat left it." in out
    (ws / "jasp/personas/socrates.md").unlink()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not ws.exists(), sorted(str(p.relative_to(ws)) for p in ws.rglob("*"))


def test_uninstall_keeps_the_users_own_claude_md(env, monkeypatch):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "CLAUDE.md").write_text("@AGENTS.md\n")
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert cli.main(["uninstall", "--yes"]) == 0
    assert (ws / "CLAUDE.md").read_text() == "@AGENTS.md\n"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_setup_never_writes_through_a_linked_settings_file(env, capsys, monkeypatch):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    shared = tmp_path / "shared.json"
    shared.write_text('{"mcpServers": {"mine": {"command": "x"}}}')
    (ws / ".mcp.json").symlink_to(shared)
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    assert shared.read_text() == '{"mcpServers": {"mine": {"command": "x"}}}'
    assert not (ws / ".mcp.json").is_symlink()
    assert "jasp" in json.loads((ws / ".mcp.json").read_text())["mcpServers"]
    kept = [p for p in ws.iterdir() if p.name.startswith(".mcp.json.old-")]
    assert len(kept) == 1 and kept[0].is_symlink() and kept[0].resolve() == shared
    out = " ".join(capsys.readouterr().out.split())
    assert (f"{ws / '.mcp.json'} was a link, so Full Fat did not write through it. The link is kept as "
            f"{kept[0]}") in out
    # a link the user puts there after setup: uninstall leaves it and says so
    (ws / ".mcp.json").unlink()
    (ws / ".mcp.json").symlink_to(shared)
    assert cli.main(["uninstall", "--yes"]) == 0
    assert (ws / ".mcp.json").is_symlink() and shared.read_text() == '{"mcpServers": {"mine": {"command": "x"}}}'
    assert "is a link to a file elsewhere, so Full Fat's entry for JASP was left in it" in " ".join(
        capsys.readouterr().out.split())


def test_uninstall_keeps_the_users_own_settings_entries(env, capsys, monkeypatch):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude/settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": []}]}}))
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    mcp = json.loads((ws / ".mcp.json").read_text())
    mcp["mcpServers"]["mine"] = {"command": "x"}  # added after setup, then setup runs again
    (ws / ".mcp.json").write_text(json.dumps(mcp))
    cli.main(setup_args(tmp_path, conf))
    assert cli.main(["uninstall", "--yes"]) == 0
    assert json.loads((ws / ".mcp.json").read_text()) == {"mcpServers": {"mine": {"command": "x"}}}
    assert json.loads((ws / ".claude/settings.json").read_text()) == {"hooks": {"Stop": [{"hooks": []}]}}
    assert sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*")) == [
        ".claude", ".claude/settings.json", ".mcp.json"]
    assert "Your own entries in .mcp.json and .claude/settings.json are kept" in " ".join(
        capsys.readouterr().out.split())


def tree(folder):
    return {p.relative_to(folder).as_posix(): ("->" + os.readlink(p) if p.is_symlink() else
                                              p.read_text() if p.is_file() else "/") for p in folder.rglob("*")}


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_uninstall_puts_back_your_own_files_setup_set_aside(env, monkeypatch, capsys):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    (ws / ".codex").mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# my project rules\n")
    (ws / "CLAUDE.md").symlink_to("AGENTS.md")
    (ws / ".codex" / "config.toml").write_text('model = "o3"\n')
    (ws / "data.csv").write_text("a,b\n")
    before = tree(ws)
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("Full Fat writes its own file at that name, so your own file is kept as") == 2
    assert f"kept as {ws / 'AGENTS.md.old-'}" in out and f"kept as {ws / '.codex' / 'config.toml.old-'}" in out
    assert "You had changed a file" not in out
    assert cli.main(setup_args(tmp_path, conf)) == 0  # a rerun keeps the record
    assert cli.main(["uninstall", "--yes"]) == 0
    assert tree(ws) == before
    out = " ".join(capsys.readouterr().out.split())
    assert f"Put back your own {ws / 'CLAUDE.md'}" in out and "other file(s)" in out
    assert "Your own entries" not in out


def test_uninstall_leaves_a_file_set_aside_when_its_name_is_taken_again(env, monkeypatch, capsys):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("# my project rules\n")
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    (ws / "AGENTS.md").write_text("I changed Full Fat's\n")
    assert cli.main(["uninstall", "--yes"]) == 0
    olds = list(ws.glob("AGENTS.md.old-*"))
    assert len(olds) == 1 and olds[0].read_text() == "# my project rules\n"
    assert (ws / "AGENTS.md").read_text() == "I changed Full Fat's\n"
    assert f"Your own {ws / 'AGENTS.md'} stays as {olds[0]}" in " ".join(capsys.readouterr().out.split())


def test_uninstall_puts_back_settings_files_setup_could_not_read(env, monkeypatch, capsys):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".mcp.json").write_text('{"mcpServers": {"mine": {"command": "x"}},}\n')  # a trailing comma
    (ws / ".claude" / "settings.json").write_text('// my settings\n{"model": "sonnet"}\n')
    before = tree(ws)
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("Full Fat could not read your own settings file there (it has a mistake in it), so it wrote "
                     "a new one. Your own file is kept as") == 2
    assert f"kept as {ws / '.mcp.json.old-'}" in out
    assert cli.main(["uninstall", "--yes"]) == 0
    assert tree(ws) == before
    out = " ".join(capsys.readouterr().out.split())
    assert "Your own entries" not in out and "Put back your own" in out


def test_uninstall_keeps_both_when_you_added_to_full_fats_settings_since(env, monkeypatch):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".mcp.json").write_text("{,}\n")
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    mcp = json.loads((ws / ".mcp.json").read_text())
    mcp["mcpServers"]["new"] = {"command": "y"}
    (ws / ".mcp.json").write_text(json.dumps(mcp))
    assert cli.main(["uninstall", "--yes"]) == 0
    assert json.loads((ws / ".mcp.json").read_text()) == {"mcpServers": {"new": {"command": "y"}}}
    assert [p.read_text() for p in ws.glob(".mcp.json.old-*")] == ["{,}\n"]


def test_uninstall_puts_back_only_inside_the_chat_folder(env):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    assert cli.main(setup_args(tmp_path, conf)) == 0
    (tmp_path / "outside.txt").write_text("not Full Fat's business")
    m = json.loads((ws / ".full-fat.json").read_text())
    m["set_aside"] = [{"file": "../moved.txt", "kept_as": "../outside.txt"},
                      {"file": "x.txt", "kept_as": str(tmp_path / "outside.txt")}]
    (ws / ".full-fat.json").write_text(json.dumps(m))
    assert cli.main(["uninstall", "--yes"]) == 0
    assert (tmp_path / "outside.txt").read_text() == "not Full Fat's business"
    assert not (tmp_path / "moved.txt").exists() and not ws.exists()


def test_uninstall_puts_back_only_a_dot_old_copy_of_that_same_file(env, capsys):
    tmp_path, conf = env
    ws = tmp_path / "ws"
    assert cli.main(setup_args(tmp_path, conf)) == 0
    (ws / "thesis.csv").write_text("my data\n")
    (ws / "AGENTS.md.old-20261208-101010").write_text("mine\n")
    m = json.loads((ws / ".full-fat.json").read_text())
    m["set_aside"] = [{"file": "notes.txt", "kept_as": "thesis.csv"},
                      {"file": "CLAUDE.md", "kept_as": "AGENTS.md.old-20261208-101010"}]
    (ws / ".full-fat.json").write_text(json.dumps(m))
    assert cli.main(["uninstall", "--yes"]) == 0
    assert sorted(p.name for p in ws.iterdir()) == ["AGENTS.md.old-20261208-101010", "thesis.csv"]
    assert "2 other file(s)" in " ".join(capsys.readouterr().out.split())


def test_uninstall_puts_back_the_newest_of_your_own_files(env, monkeypatch, capsys):
    # your AGENTS.md was set aside, then you wrote your own text over Full Fat's: that newer one comes back
    tmp_path, conf = env
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("v1 mine\n")
    assert setup_in_own_folder(monkeypatch, setup_args(tmp_path, conf)) == 0
    (ws / "AGENTS.md").write_text("v2 mine, newest\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    capsys.readouterr()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert (ws / "AGENTS.md").read_text() == "v2 mine, newest\n"
    olds = list(ws.glob("AGENTS.md.old-*"))
    assert [p.read_text() for p in olds] == ["v1 mine\n"]
    assert f"An older copy of your AGENTS.md stays as {olds[0]}" in " ".join(capsys.readouterr().out.split())


def codex_setup_args(tmp_path, conf, monkeypatch):
    codex = tmp_path / "bin" / "codex"
    codex.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(codex))
    monkeypatch.setattr(apps, "codex_folder_problem", lambda exe, folder: None)
    args = [a for a in setup_args(tmp_path, conf) if a != "claude"]
    args[args.index("--app") + 1:args.index("--app") + 1] = ["codex"]
    return args


def test_uninstall_removes_the_trust_entries_for_every_chat_folder(env, monkeypatch, capsys):
    # Codex had no settings file or folder before Full Fat: uninstall leaves none, also after setup moved folders
    tmp_path, conf = env
    cfg = apps.codex_home() / "config.toml"
    args = codex_setup_args(tmp_path, conf, monkeypatch)
    assert cli.main(args) == 0
    second = list(args)
    second[second.index("--dir") + 1] = str(tmp_path / "ws2")
    assert cli.main(second) == 0
    assert str(tmp_path / "ws") in cfg.read_text() and str(tmp_path / "ws2") in cfg.read_text()
    capsys.readouterr()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not cfg.exists() and not apps.codex_home().exists()
    out = " ".join(capsys.readouterr().out.split())
    assert f"Full Fat also made the chat folder {tmp_path / 'ws'} earlier." in out
    assert not (tmp_path / "ws").exists() and not (tmp_path / "ws2").exists()
    assert not state.state_file().exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_the_chat_folder_is_recorded_and_trusted_as_the_system_sees_it(env, monkeypatch):
    # Codex looks the folder up by its working folder: no "..", links followed (macOS /tmp is a link too)
    tmp_path, conf = env
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    (tmp_path / "a").mkdir()
    monkeypatch.chdir(tmp_path / "a")
    args = codex_setup_args(tmp_path, conf, monkeypatch)
    args[args.index("--dir") + 1] = "../real/Full Fat"
    assert cli.main(args) == 0
    assert state.load()["dir"] == str(tmp_path / "real" / "Full Fat")
    args[args.index("--dir") + 1] = str(tmp_path / "link" / "Full Fat2")
    assert cli.main(args) == 0
    assert state.load()["dir"] == str(tmp_path / "real" / "Full Fat2")
    text = (apps.codex_home() / "config.toml").read_text()
    assert f"'{tmp_path / 'real' / 'Full Fat'}'" in text and f"'{tmp_path / 'real' / 'Full Fat2'}'" in text
    assert ".." not in text and "link" not in text
    assert state.load()["codex_trust_added"] == [str(tmp_path / "real" / "Full Fat"),
                                                 str(tmp_path / "real" / "Full Fat2")]


def uninstall_answering(*answers, extra=()):
    """Uninstall with these answers, in order: Go ahead?, then one per chat folder."""
    it = iter(answers)
    a = cli.parser().parse_args(["uninstall", *extra])
    return cli.cmd_uninstall(a, UI(inp=lambda prompt: next(it)))


def test_uninstall_remembers_a_chat_folder_you_keep(env, capsys):
    tmp_path, conf = env
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(tmp_path / "My Chats")
    assert cli.main(args) == 0
    capsys.readouterr()
    assert uninstall_answering("y", "n") == 0
    folder = tmp_path / "My Chats"
    assert (folder / "AGENTS.md").exists() and conf.read_text() == REAL  # JASP's setting is back all the same
    st = state.load()
    assert st["dir"] == str(folder) and st["dirs"] == [str(folder)]
    assert "jasp_changes" not in st and "launchers" not in st
    out = " ".join(capsys.readouterr().out.split())
    assert f"Full Fat's files in {folder} are kept, and Full Fat still knows where they are." in out
    assert f"full-fat uninstall --dir '{folder}'" in out or os.name == "nt"
    assert uninstall_answering("y", "y") == 0  # a later uninstall still finds it
    assert not folder.exists() and not state.state_file().exists()


def test_uninstall_offers_every_chat_folder_setup_made(env, capsys):
    tmp_path, conf = env
    first = setup_args(tmp_path, conf)
    assert cli.main(first) == 0
    second = list(first)
    second[second.index("--dir") + 1] = str(tmp_path / "ws2")
    assert cli.main(second) == 0
    assert state.load()["dirs"] == [str(tmp_path / "ws"), str(tmp_path / "ws2")]
    capsys.readouterr()
    assert uninstall_answering("y", "y", "n") == 0  # ws2 (the current one) goes, ws is kept
    assert not (tmp_path / "ws2").exists() and (tmp_path / "ws" / "AGENTS.md").exists()
    assert f"Full Fat also made the chat folder {tmp_path / 'ws'} earlier." in " ".join(
        capsys.readouterr().out.split())
    assert state.load()["dirs"] == [str(tmp_path / "ws")] and state.load()["dir"] == str(tmp_path / "ws")
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (tmp_path / "ws").exists() and not state.state_file().exists()


def test_uninstall_keeps_the_record_of_a_trust_entry_it_had_to_leave(env, monkeypatch):
    tmp_path, conf = env
    assert cli.main(codex_setup_args(tmp_path, conf, monkeypatch)) == 0
    cfg = apps.codex_home() / "config.toml"
    cfg.write_text(cfg.read_text() + 'model = "mine"\n')  # a key below Full Fat's block: the block can't go
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (tmp_path / "ws").exists()
    st = state.load()
    assert st["codex_trust_added"] == [str(tmp_path / "ws")] and st["dirs"] == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_uninstall_asks_once_about_a_folder_an_older_full_fat_recorded_through_a_link(env, capsys):
    tmp_path, conf = env
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "real", target_is_directory=True)
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(tmp_path / "alias" / "ws")
    assert cli.main(args) == 0
    st = state.load()
    st["dir"] = str(tmp_path / "alias" / "ws")  # as an older Full Fat recorded it: as typed
    st["dirs"] = [str(tmp_path / "alias" / "ws"), str(tmp_path / "real" / "ws")]
    state.state_file().write_text(json.dumps(st))
    asked = []

    def inp(prompt):
        asked.append(prompt)
        return "n" if "Delete the files" in prompt else "y"
    assert cli.cmd_uninstall(cli.parser().parse_args(["uninstall"]), UI(inp=inp)) == 0
    assert sum("Delete the files" in q for q in asked) == 1
    assert state.load()["dirs"] == [str(tmp_path / "real" / "ws")]
    assert cli.main(args) == 0  # setup's own list: the same folder once
    assert state.load()["dirs"] == [str(tmp_path / "real" / "ws")]


def test_uninstall_keeps_a_codex_settings_file_the_user_made(env, monkeypatch):
    tmp_path, conf = env
    cfg = apps.codex_home() / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("")  # the user's own, empty
    assert cli.main(codex_setup_args(tmp_path, conf, monkeypatch)) == 0
    assert cli.main(["uninstall", "--yes"]) == 0
    assert cfg.exists() and cfg.read_text() == ""


def test_uninstall_keeps_a_backup_full_fat_did_not_make(env, monkeypatch):
    tmp_path, conf = env
    home = apps.codex_home()
    home.mkdir()
    backup = home / "config.toml.before-full-fat"
    backup.write_text("")  # the user's own file of that name
    assert cli.main(codex_setup_args(tmp_path, conf, monkeypatch)) == 0
    assert cli.main(["uninstall", "--yes"]) == 0
    assert backup.exists() and not (home / "config.toml").exists()


def test_uninstall_removes_the_backup_full_fat_made_of_its_own_file(env, monkeypatch):
    tmp_path, conf = env
    args = codex_setup_args(tmp_path, conf, monkeypatch)
    assert cli.main(args) == 0
    args[args.index("--dir") + 1] = str(tmp_path / "ws2")
    assert cli.main(args) == 0
    assert (apps.codex_home() / "config.toml.before-full-fat").exists()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not apps.codex_home().exists()


def test_uninstall_keeps_a_codex_folder_that_is_not_empty(env, monkeypatch):
    tmp_path, conf = env
    assert cli.main(codex_setup_args(tmp_path, conf, monkeypatch)) == 0
    (apps.codex_home() / "history.jsonl").write_text("{}\n")  # Codex wrote something since
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (apps.codex_home() / "config.toml").exists() and (apps.codex_home() / "history.jsonl").exists()


def test_uninstall_reads_an_older_single_trust_entry(env):
    tmp_path, conf = env
    cfg = apps.codex_home() / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('model = "x"\n')
    assert apps.trust_codex_folder(tmp_path / "ws") == "added"
    state.save({"dir": str(tmp_path / "ws"), "codex_trust_added": str(tmp_path / "ws")})  # 0.1.0: one string
    assert cli.main(["uninstall", "--yes"]) == 0
    assert cfg.read_text() == 'model = "x"\n'


def test_uninstall_removes_the_empty_folders_setup_made_above_the_chat_folder(env):
    tmp_path, conf = env
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(tmp_path / "new" / "Stats" / "ws")
    assert cli.main(args) == 0
    (tmp_path / "new" / "mine.txt").write_text("x")  # yours, after setup: that folder stays
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (tmp_path / "new" / "Stats").exists() and (tmp_path / "new" / "mine.txt").exists()


def test_uninstall_keeps_the_record_of_made_folders_with_a_kept_chat_folder(env):
    tmp_path, conf = env
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(tmp_path / "new" / "ws")
    assert cli.main(args) == 0
    assert uninstall_answering("y", "n") == 0
    assert state.load()["folders_made"] == [str(tmp_path / "new")]
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (tmp_path / "new").exists()


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="the Linux icon and menu folders")
def test_uninstall_removes_the_empty_icon_and_menu_folders_setup_made(env, monkeypatch):
    tmp_path, conf = env
    share = tmp_path / "home" / ".local" / "share"
    (tmp_path / "home" / ".local").mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(share))
    monkeypatch.setattr(launcher, "desktop_dir", lambda: tmp_path / "home" / "Desktop")
    (share / "icons" / "hicolor" / "16x16").mkdir(parents=True)  # there before: stays
    args = [a for a in setup_args(tmp_path, conf) if a != "--no-launcher"]
    assert cli.main(args) == 0
    assert (share / "applications" / "full-fat.desktop").is_file()
    assert cli.main(["uninstall", "--yes"]) == 0
    left = [p.relative_to(share).as_posix() for p in share.rglob("*")]
    assert sorted(x for x in left if not x.startswith("flatpak")) == [  # JASP's search may run flatpak
        "icons", "icons/hicolor", "icons/hicolor/16x16"]


def as_0_1_0(folder):
    """Make a chat folder look as Full Fat 0.1.0 left it (`git show v0.1.0:src/full_fat/workspace.py`): its
    manifest has the file hashes but no record of merges or set-aside files."""
    m = json.loads((folder / ".full-fat.json").read_text())
    m = {k: v for k, v in m.items() if k not in ("merged", "set_aside")}
    m["full_fat"] = "0.1.0"
    (folder / ".full-fat.json").write_text(json.dumps(m))


def state_0_1_0(folder, trusted):
    """Full Fat 0.1.0's state.json (`git show v0.1.0:src/full_fat/cli.py`, cmd_setup): only the last chat folder,
    the last trust entry as a string, nothing about Codex's settings file."""
    state.state_file().write_text(json.dumps({
        "dir": str(folder), "apps": ["claude", "codex"], "persona": "alfred", "careful": False, "launchers": [],
        "settings_file": None, "jasp_version": "0.98.1", "chatgpt_in": "terminal", "claude_in": "browser",
        **({"codex_trust_added": str(trusted)} if trusted else {})}))


@pytest.fixture
def home_0_1_0(env, monkeypatch):
    """A home folder for the default chat folder, and JASP's stand-in settings in a folder named like JASP's
    own, so its plot folder rule is one that 0.1.0's records (guess_added) know as Full Fat's."""
    tmp_path, conf = env
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    # not tmp_path / "JASP": that is env's "jasp" folder where names ignore case (Windows, macOS)
    jasp_dir = tmp_path / "settings" / "JASP"
    jasp_dir.mkdir(parents=True)
    conf.replace(jasp_dir / "JASP.conf")
    return home / "Full Fat", jasp_dir / "JASP.conf"


def test_uninstall_after_an_update_from_0_1_0_cleans_both_chat_folders(env, home_0_1_0, capsys):
    # 0.1.0: setup in ~/Full Fat, then setup --dir with a second folder; both trusted in Codex, which had nothing
    tmp_path, _ = env
    home_0_1_0, conf = home_0_1_0
    first, second = home_0_1_0, tmp_path / "Chats A"
    for folder in (first, second):
        args = setup_args(tmp_path, conf)
        args[args.index("--dir") + 1] = str(folder)
        assert cli.main(args) == 0
        as_0_1_0(folder)
        assert apps.trust_codex_folder(folder) == "added"
    home = apps.codex_home()
    assert (home / "config.toml.before-full-fat").read_text() == apps.trust_block(str(first))
    state_0_1_0(second, second)
    capsys.readouterr()
    assert cli.main(["uninstall", "--yes"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert f"Full Fat also made the chat folder {first} earlier." in out
    assert f"Removed the Codex trust entry Full Fat had added for {first}." in out
    assert not first.exists() and not second.exists()
    assert not home.exists() and not state.state_file().exists()


def test_uninstall_after_setup_on_a_0_1_0_folder_leaves_no_codex_files(env, home_0_1_0, monkeypatch):
    tmp_path, _ = env
    home_0_1_0, conf = home_0_1_0
    args = codex_setup_args(tmp_path, conf, monkeypatch)
    args[args.index("--dir") + 1] = str(home_0_1_0)
    assert cli.main(args) == 0
    as_0_1_0(home_0_1_0)
    state_0_1_0(home_0_1_0, home_0_1_0)
    assert cli.main(args) == 0  # the update: Codex already trusts the folder
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not home_0_1_0.exists() and not apps.codex_home().exists()


def test_an_update_from_0_1_0_leaves_codex_entries_that_are_not_full_fats(env, home_0_1_0):
    tmp_path, _ = env
    home_0_1_0, conf = home_0_1_0
    other = tmp_path / "my project"  # trusted by the user, not a chat folder
    other.mkdir()
    cfg = apps.codex_home() / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('model = "o3"\n')
    args = setup_args(tmp_path, conf)
    args[args.index("--dir") + 1] = str(home_0_1_0)
    assert cli.main(args) == 0
    as_0_1_0(home_0_1_0)
    for folder in (home_0_1_0, other):
        assert apps.trust_codex_folder(folder) == "added"
    state_0_1_0(home_0_1_0, None)  # 0.1.0 recorded nothing when the setup asked Codex for nothing
    assert cli.main(["uninstall", "--yes"]) == 0
    text = cfg.read_text()
    assert text.startswith('model = "o3"\n') and apps.has_trust_block(str(other))
    assert apps.codex_trust_state(text, str(home_0_1_0)) is None
    assert (apps.codex_home() / "config.toml.before-full-fat").read_text() == 'model = "o3"\n'


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_uninstall_counts_and_keeps_links(env, capsys):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    target = tmp_path / "data"
    target.mkdir()
    (target / "keep.csv").write_text("1")
    (ws / "data link").symlink_to(target, target_is_directory=True)
    cli.main(["uninstall", "--yes"])
    assert (target / "keep.csv").exists() and (ws / "data link").is_symlink()
    assert "1 other file(s)" in " ".join(capsys.readouterr().out.split())


# ---------------------------------------------------------------------------- the terminal handed to the chat app

@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo-terminal")
def test_real_terminal_input_replaces_dev_tty(tmp_path):
    import subprocess
    script = tmp_path / "t.py"
    script.write_text(
        "import os, sys\n"
        f"sys.path.insert(0, {str(Path(cli.__file__).parents[1])!r})\n"
        "from full_fat import cli\n"
        "fd = os.open('/dev/tty', os.O_RDWR); os.dup2(fd, 0)\n"
        "before = os.ttyname(0); cli.real_terminal_input()\n"
        "print(before, os.ttyname(0), os.ttyname(1))\n")
    import select
    import time
    master, slave = os.openpty()
    data = b""
    try:
        # read while the child runs: on macOS the child's last close of the terminal waits until its output is read
        p = subprocess.Popen([sys.executable, str(script)], stdin=slave, stdout=slave, stderr=subprocess.PIPE,
                             start_new_session=True,
                             preexec_fn=lambda: __import__("fcntl").ioctl(0, __import__("termios").TIOCSCTTY, 0))
        os.close(slave)
        slave = -1
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.5)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                data += chunk
            elif p.poll() is not None:
                break
        p.wait(timeout=10)
        err = p.stderr.read().decode(errors="replace")
    finally:
        os.close(master)
        if slave != -1:
            os.close(slave)
    out = data.decode(errors="replace").split()
    assert p.returncode == 0, err
    assert out[0] == "/dev/tty" and out[1] == out[2] != "/dev/tty"


# ---------------------------------------------------------------------------- Ctrl+C while the chat app runs

def test_ctrl_c_while_the_chat_runs_is_the_chat_apps():
    import signal  # noqa: PLC0415
    before = signal.getsignal(signal.SIGINT)
    with cli.chat_owns_ctrl_c():
        signal.raise_signal(signal.SIGINT)  # Full Fat carries on waiting
    assert signal.getsignal(signal.SIGINT) is before
    with pytest.raises(KeyboardInterrupt):
        signal.raise_signal(signal.SIGINT)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal inheritance")
def test_the_chat_app_still_gets_ctrl_c():
    """The chat app starts with the usual Ctrl+C, not an ignored one."""
    import subprocess  # noqa: PLC0415
    with cli.chat_owns_ctrl_c():
        out = subprocess.run([sys.executable, "-c", "import signal; print(signal.getsignal(signal.SIGINT))"],
                             capture_output=True, text=True).stdout
    assert "default_int_handler" in out


# ---------------------------------------------------------------------------- an older Codex

@pytest.mark.skipif(os.name == "nt", reason="a POSIX shell stand-in")
def test_setup_and_doctor_say_to_update_a_codex_that_cant_read_the_folder(env, monkeypatch, capsys):
    tmp_path, conf = env
    fake = tmp_path / "bin" / "codex"
    fake.write_text('#!/bin/sh\ncase "$1" in login) exit 0;; mcp) echo "Error: invalid transport in config.toml" >&2; '
                    "exit 1;; esac\n")
    fake.chmod(0o755)
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    assert cli.main(app_setup_args(tmp_path, conf)) == 1  # not done: ChatGPT chats would fail
    out = " ".join(capsys.readouterr().out.split())
    assert "Codex could not read the chat folder's settings" in out and apps.CODEX.install_posix in out
    assert "Almost done" in out and "config" not in out.lower().replace("configur", "")
    monkeypatch.setattr(jasp, "ping", lambda h, p: False)
    monkeypatch.setattr(jasp, "running", lambda: False)
    pretend_uv_is_installed(monkeypatch)
    assert cli.main(["doctor"]) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "Codex could not read the chat folder's settings" in out and apps.CODEX.install_posix in out
    fake.write_text('#!/bin/sh\nexit 0\n')  # Codex updated
    assert cli.main(["doctor"]) == 0


def test_setup_falls_back_to_mains_connector_when_the_pinned_one_is_gone(env, monkeypatch, capsys):
    # The pin is a pull request's commit; if GitHub no longer serves it, setup writes main's commit instead of
    # failing, and doctor says to run setup again for a folder still on the missing commit.
    from full_fat import workspace
    tmp_path, conf = env
    pretend_uv_is_installed(monkeypatch)
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    assert workspace.JASP_MCP_URL in (ws / ".mcp.json").read_text()
    monkeypatch.setattr(cli.connector, "archive_gone", lambda url, timeout=30: url == workspace.JASP_MCP_URL)
    monkeypatch.setattr(cli.connector, "warm", lambda server, folder: (False, "404 Not Found"))
    capsys.readouterr()
    cli.main(["doctor", "--dir", str(ws), "--settings-file", str(conf)])
    out = capsys.readouterr().out
    after = out.split("The link between the chat and JASP does not start.")[1].splitlines()[1]
    assert after.strip() == "Fix: run full-fat setup again"
    monkeypatch.setattr(cli.connector, "warm", lambda server, folder: (True, ""))
    cli.main(setup_args(tmp_path, conf))
    for rel in (".mcp.json", ".codex/config.toml"):
        text = (ws / rel).read_text()
        assert workspace.JASP_MCP_FALLBACK_URL in text and workspace.JASP_MCP_URL not in text


def test_doctor_offline_with_a_fallback_folder_explains_the_failure(env, monkeypatch, capsys):
    # A folder written with main's commit, checked while offline: nothing is "gone", so doctor gives the usual
    # explanation, not "run setup again" (which would write the same folder).
    from full_fat import workspace
    tmp_path, conf = env
    pretend_uv_is_installed(monkeypatch)
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    monkeypatch.setattr(cli.connector, "archive_gone", lambda url, timeout=30: url == workspace.JASP_MCP_URL)
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    assert workspace.JASP_MCP_FALLBACK_URL in (ws / ".mcp.json").read_text()
    monkeypatch.setattr(cli.connector, "archive_gone", lambda url, timeout=30: False)  # offline: never "gone"
    monkeypatch.setattr(cli.connector, "warm", lambda server, folder: (False, "network is unreachable"))
    capsys.readouterr()
    cli.main(["doctor", "--dir", str(ws), "--settings-file", str(conf)])
    out = capsys.readouterr().out
    after = out.split("The link between the chat and JASP does not start.")[1].splitlines()[1]
    assert "Check the internet connection" in after and "run full-fat setup again" not in after


def test_app_opened_ends_quietly_on_ctrl_c_or_closed_input():
    def ctrl_c(prompt):
        raise KeyboardInterrupt

    def closed(prompt):
        raise EOFError

    for inp in (ctrl_c, closed):
        out = []
        assert cli.app_opened(UI(inp=inp, out=out.append)) == 0
        assert not any("Stopped" in line for line in out)


def test_saved_version_is_only_what_the_user_typed(tmp_path, monkeypatch):
    found = jasp.Jasp(found=True, version="0.99.0")
    monkeypatch.setattr(jasp, "_detect_os", lambda home: found)
    # JASP was 0.98.8 at setup and was updated: the new version is reported, not the old one
    assert cli.detect_saved(None, None, {"jasp_version": "0.98.8"}).version == "0.99.0"
    # a version typed at setup keeps winning (a Flatpak that reports an older one)
    assert cli.detect_saved(None, None, {"jasp_version_set": "0.99.1"}).version == "0.99.1"
    assert cli.detect_saved(None, "0.99.2", {"jasp_version_set": "0.99.1"}).version == "0.99.2"
    # an older state is used only when nothing is found now
    found.version = None
    assert cli.detect_saved(None, None, {"jasp_version": "0.98.8"}).version == "0.98.8"


def test_setup_saves_only_a_typed_version(env):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    st = state.load()
    assert st["jasp_version_set"] == "0.98.1" and st["jasp_version"] is None


def test_legacy_typed_version_beats_a_lagging_flatpak(monkeypatch):
    monkeypatch.setattr(jasp, "_detect_os", lambda home: jasp.Jasp(found=True, flavour="flatpak", version="0.95.4"))
    j = cli.detect_saved(None, None, {"jasp_version": "0.99.0"})
    assert j.version == "0.99.0" and j.version_ok()
    # a state written by this version has the key, so an old value no longer applies
    assert cli.detect_saved(None, None, {"jasp_version": "0.99.0", "jasp_version_set": None}).version == "0.95.4"
    assert cli.detect_saved(None, "auto", {"jasp_version_set": "0.99.0"}).version == "0.95.4"


def test_setup_reuses_and_clears_the_saved_version(env, monkeypatch, capsys):
    tmp_path, conf = env
    monkeypatch.setattr(jasp, "_detect_os", lambda home: jasp.Jasp(found=True, version="0.95.4"))
    state.save({"jasp_version": "0.99.0"})  # saved by Full Fat 0.1.0
    args = [a for a in setup_args(tmp_path, conf) if a not in ("--jasp-version", "0.98.1")]
    assert cli.main(args) == 0
    st = state.load()
    assert st["jasp_version"] == "0.99.0" and "jasp_version_set" not in st  # still the old kind: nobody typed it
    assert "Using JASP version 0.99.0, saved by an older Full Fat" in " ".join(capsys.readouterr().out.split())
    assert cli.main(args) == 0  # JASP not updated: a plain rerun still works
    assert "Using JASP version 0.99.0" in " ".join(capsys.readouterr().out.split())
    assert cli.main(args + ["--jasp-version", "0.99.0"]) == 0  # typed: now saved as typed
    assert state.load()["jasp_version_set"] == "0.99.0"
    assert cli.main(args) == 0 and "as you set earlier" in capsys.readouterr().out
    assert cli.main(args + ["--jasp-version", "auto"]) == 1  # 0.95.4 is too old


def test_doctor_reports_the_jasp_it_finds_now(env, capsys, monkeypatch):
    tmp_path, conf = env
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    monkeypatch.setattr(jasp, "_detect_os", lambda home: jasp.Jasp(found=True, version="0.98.8"))
    cli.main([a for a in setup_args(tmp_path, conf) if a not in ("--jasp-version", "0.98.1")])
    monkeypatch.setattr(jasp, "_detect_os", lambda home: jasp.Jasp(found=True, version="0.99.0"))
    capsys.readouterr()
    cli.main(["doctor", "--dir", str(tmp_path / "ws"), "--settings-file", str(conf)])
    out = capsys.readouterr().out
    assert "reports version 0.99.0" in out and "0.98.8" not in out


def test_ipv6_address_in_preferences_gives_bracketed_urls(env):
    tmp_path, conf = env
    conf.write_text(REAL + "rpcServerIp=::1\nrpcServerPort=4321\n")
    assert cli.main(setup_args(tmp_path, conf)) == 0
    mcp = json.loads((tmp_path / "ws" / ".mcp.json").read_text())
    assert mcp["mcpServers"]["jasp"]["env"]["JASP_RPC_URL"] == "http://[::1]:4321/rpc"
    assert 'JASP_RPC_URL = "http://[::1]:4321/rpc"' in (tmp_path / "ws" / ".codex" / "config.toml").read_text()


def test_a_version_found_by_an_older_full_fat_does_not_stick_after_a_downgrade(env, monkeypatch, capsys):
    tmp_path, conf = env
    state.save({"jasp_version": "0.99.0"})  # found by 0.1.0, never typed
    monkeypatch.setattr(jasp, "_detect_os", lambda home: jasp.Jasp(found=True, version="0.98.8"))
    assert cli.main([a for a in setup_args(tmp_path, conf) if a not in ("--jasp-version", "0.98.1")]) == 0
    assert state.load()["jasp_version_set"] is None
    assert "earlier" not in capsys.readouterr().out


# ---------------------------------------------------------------------------- Codex's own settings file

def no_config_word(out):
    return "config" not in out.lower().replace("configur", "")


def test_setup_says_how_to_undo_codex_distrust_and_is_not_done(env, monkeypatch, capsys):
    tmp_path, conf = env
    folder = (tmp_path / "ws").absolute()
    cfg = tmp_path / "codex-home" / "config.toml"
    cfg.parent.mkdir()
    text = f"[projects.{apps._toml_key(str(folder))}]\ntrust_level = \"untrusted\"\n"
    cfg.write_text(text)
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert cli.main(app_setup_args(tmp_path, conf)) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "Codex was told not to trust the chat folder" in out and '"trusted"' in out
    assert "choose yes" not in out and "Almost done" in out and no_config_word(out)
    assert cfg.read_text() == text  # never changed
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    pretend_uv_is_installed(monkeypatch)
    assert cli.main(["doctor"]) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "Codex was told not to trust the chat folder" in out and no_config_word(out)


@pytest.mark.skipif(os.name == "nt", reason="a POSIX shell stand-in")
def test_a_broken_codex_settings_file_is_named_instead_of_blaming_the_version(env, monkeypatch, capsys):
    tmp_path, conf = env
    cfg = tmp_path / "codex-home" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('model = "gpt-5"\nmodel = \n')
    fake = tmp_path / "bin" / "codex"
    fake.write_text('#!/bin/sh\ncase "$1" in login) exit 0;; mcp) echo "Error loading config.toml: invalid" >&2; '
                    "exit 1;; esac\n")
    fake.chmod(0o755)
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    for extra in ([], ["--no-trust"]):
        assert cli.main(app_setup_args(tmp_path, conf) + extra) == 1
        out = " ".join(capsys.readouterr().out.split())
        assert "Codex's own settings file" in out and "line 2" in out and str(cfg.parent) in out
        assert apps.CODEX.install_posix not in out and "too old" not in out and "older than" not in out
        assert no_config_word(out)
        assert out.count("has a mistake") == 1
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    pretend_uv_is_installed(monkeypatch)
    assert cli.main(["doctor"]) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "has a mistake" in out and "line 2" in out and "too old" not in out


def test_open_in_terminal_moves_chatgpt_chats_with_claude_only(env):
    tmp_path, conf = env
    state.save({"chatgpt_in": "app"})
    assert cli.main(setup_args(tmp_path, conf, "--open-in", "terminal")) == 0
    assert state.load()["chatgpt_in"] == "terminal" and state.load()["claude_in"] == "terminal"


def test_open_in_app_without_the_app_uses_the_terminal(env, monkeypatch, capsys):
    tmp_path, conf = env
    fake = tmp_path / "bin" / "codex"
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))  # FULL_FAT_CHATGPT_APP=none: no ChatGPT app
    assert cli.main(app_setup_args(tmp_path, conf) + ["--open-in", "app"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "could not find the ChatGPT app" in out and "ChatGPT chats open in the ChatGPT app" not in out
    assert "Codex is installed" in out
    assert state.load()["chatgpt_in"] == "terminal"


@pytest.mark.skipif(os.name == "nt", reason="a POSIX shell stand-in")
def test_a_file_only_codex_reads_is_no_mistake(env, monkeypatch, capsys):
    # Python's reader refuses the file and the stand-in Codex reads it, as a newer Codex reads newer TOML. Two
    # commas in a row are wrong in every TOML version: Python 3.15's reader knows TOML 1.1's trailing comma.
    tmp_path, conf = env
    cfg = tmp_path / "codex-home" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text("a = {b = 1,,}\n")
    fake = tmp_path / "bin" / "codex"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    assert cli.main(app_setup_args(tmp_path, conf)) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "mistake" not in out and "When Codex asks whether you trust this folder, choose yes" in out
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    pretend_uv_is_installed(monkeypatch)
    assert cli.main(["doctor"]) == 0
    assert "mistake" not in capsys.readouterr().out


def test_the_app_route_only_hints_at_a_codex_settings_mistake(env, monkeypatch, capsys):
    tmp_path, conf = env
    cfg = tmp_path / "codex-home" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text("a = {b = 1,,}\n")
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    pretend_uv_is_installed(monkeypatch)  # setup reports a missing uv as a problem too
    assert cli.main(app_setup_args(tmp_path, conf)) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "Full Fat could not read Codex's own settings file" in out and "line 1" in out
    assert "Problem" not in out and no_config_word(out)
    monkeypatch.setattr(jasp, "ping", lambda h, p, timeout=3: False)
    assert cli.main(["doctor"]) == 0
    assert "Full Fat could not read Codex's own settings file" in capsys.readouterr().out


def test_no_trust_still_says_codex_distrusts_the_folder(env, monkeypatch, capsys):
    tmp_path, conf = env
    folder = (tmp_path / "ws").absolute()
    cfg = tmp_path / "codex-home" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text(f"[projects.{apps._toml_key(str(folder))}]\ntrust_level = \"untrusted\"\n")
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert cli.main(app_setup_args(tmp_path, conf) + ["--no-trust"]) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "Codex was told not to trust the chat folder" in out and "Almost done" in out


# ---------------------------------------------------------------------------- the Windows icon's window

@pytest.mark.parametrize("code,asked", [(0, False), (1, True), (0xC000013A, True)])
def test_the_icons_window_waits_after_an_error(monkeypatch, code, asked):
    seen = []
    monkeypatch.setattr(cli, "own_window", lambda: seen.append("window"))
    monkeypatch.setattr(cli, "cmd_launch", lambda a, ui: code)
    monkeypatch.setattr(cli, "UI", lambda yes: UI(yes=yes, inp=lambda p: seen.append(p) or ""))
    assert cli.main(["launch", "--window"]) == code
    assert seen == ["window"] + (["Press Enter to close this window. "] if asked else [])


def test_the_icons_window_shows_a_crash_before_it_waits(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(cli, "own_window", lambda: None)
    monkeypatch.setattr(cli, "cmd_launch", lambda a, ui: 1 / 0)
    monkeypatch.setattr(cli, "UI", lambda yes: UI(yes=yes, inp=lambda p: seen.append(capsys.readouterr().err)))
    assert cli.main(["launch", "--window"]) == 1
    assert "ZeroDivisionError" in seen[0]
    with pytest.raises(ZeroDivisionError):  # without --window a crash is a crash, as before
        cli.main(["launch"])


def test_no_window_set_up_or_wait_without_the_flag(monkeypatch):
    monkeypatch.setattr(cli, "own_window", lambda: pytest.fail("not the icon's window"))
    monkeypatch.setattr(cli, "cmd_launch", lambda a, ui: 1)
    monkeypatch.setattr(cli, "UI", lambda yes: UI(yes=yes, inp=lambda p: pytest.fail("asked")))
    assert cli.main(["launch"]) == 1


def test_setup_rewrites_an_older_windows_icon_and_its_script(env, monkeypatch):
    tmp_path, conf = env
    desk = tmp_path / "Desktop"
    desk.mkdir()
    cfg = state.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    # what an older Full Fat made: the shortcut opened a script holding the folder, in Full Fat's own folder
    old_script = cfg / "Full Fat.cmd"
    old_script.write_text('@echo off\r\nrem Launcher (made by Full Fat).\r\n"full-fat.exe" "launch" "--dir" "x"\r\n')
    old_lnk = desk / "Full Fat.lnk"
    desc = launcher.shortcut_env(old_lnk, ["x"], cfg / "full-fat.ico")["FULL_FAT_DESC"]
    old_lnk.write_bytes(desc.encode("utf-16-le"))
    state.save({"launchers": [str(old_lnk), str(old_script)]})
    made_with = []

    def shortcut(lnk, cmd, icon):
        made_with.append(cmd)
        lnk.write_bytes(launcher.shortcut_env(lnk, cmd, icon)["FULL_FAT_DESC"].encode("utf-16-le") + b"new")
        return True
    monkeypatch.setattr(launcher, "make_shortcut", shortcut)

    def create(folder, desktop=None, recorded=(), made=None, left=None, lost_picture=None):
        launcher._create_windows(["full-fat.exe"], folder, desk, {str(x) for x in recorded}, made, left)
        return made
    monkeypatch.setattr(launcher, "create", create)
    args = [a for a in setup_args(tmp_path, conf) if a != "--no-launcher"]
    assert cli.main(args) == 0
    assert made_with == [["full-fat.exe", "launch", "--window"]]
    assert old_lnk.read_bytes().endswith(b"new")
    # the old script is rewritten in place (an old icon pinned to the taskbar still points at it), now without
    # the folder and with start, so it never asks "Terminate batch job (Y/N)?"
    assert old_script.read_bytes() == launcher.windows_script(["full-fat.exe"]).encode()
    assert state.load()["launchers"] == [str(old_script), str(old_lnk), str(cfg / "full-fat.ico")]
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not old_lnk.exists() and not (cfg / "full-fat.ico").exists() and not old_script.exists()


def test_the_windows_installer_checks_for_an_open_full_fat_before_installing():
    """Windows can't replace a running full-fat.exe, so uv would fail with only "Access is denied" (#45). This
    only checks the order in the script; CI's installer job runs it."""
    text = (Path(__file__).parent.parent / "install.ps1").read_text(encoding="utf-8")
    assert text.index("if (FullFatRunning)") < text.index("tool install --force")
    assert "Close that window" in text


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder this user cannot write")
def test_connect_explains_settings_it_cannot_write(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", lambda _j: pytest.fail("opened JASP without its connection"))
    conf.parent.chmod(0o555)
    try:
        assert not cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=w.running,
                               ping=w.ping)
    finally:
        conf.parent.chmod(0o755)
    out = capsys.readouterr().out
    assert "could not switch JASP's connection on" in out and "Permission denied" in out
    assert "Traceback" not in out and "off again" not in out
    assert conf.read_text() == REAL and sorted(p.name for p in conf.parent.iterdir()) == ["JASP.conf"]


def test_launch_exits_1_when_jasps_settings_cannot_be_written(env, monkeypatch, capsys):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", lambda _j: pytest.fail("opened JASP without its connection"))
    monkeypatch.setattr(jasp, "ping", w.ping)
    monkeypatch.setattr(jasp, "running", w.running)
    monkeypatch.setattr(apps, "signed_in", lambda app, exe: True)

    def locked(self, key, value):  # a JASP.ini that Windows keeps locked
        raise PermissionError(13, "Permission denied", str(conf) + ".full-fat-tmp")
    monkeypatch.setattr(jasp.Store, "set", locked)
    capsys.readouterr()
    assert cli.main(["launch", "--yes"]) == 1
    out = capsys.readouterr().out
    assert "could not switch JASP's connection on" in out and "Permission denied" in out
    assert "Traceback" not in out and "full-fat-tmp" not in out
    assert conf.read_text() == REAL


def test_connect_on_a_mac_does_not_show_defaults_output(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", lambda _j: pytest.fail("opened JASP without its connection"))
    monkeypatch.setattr(jasp, "run", lambda cmd, timeout=20: subprocess.CompletedProcess(cmd, 1, "", "not found"))

    def refuse(self, key, value):  # as Store.set does when macOS's defaults write fails
        raise OSError("defaults write failed: Could not write domain org.jasp-stats.JASP")
    monkeypatch.setattr(jasp.Store, "set", refuse)
    mac = jasp.Jasp(found=True, flavour="mac", stores=[jasp.Store("defaults", "JASP", domain=jasp.MAC_DOMAIN)])
    assert not cli.connect(mac, "h", 1, UI(yes=True), is_running=w.running, ping=w.ping)
    out = capsys.readouterr().out
    assert "could not switch JASP's connection on" in out and "macOS did not accept the change" in out
    assert "Could not write domain" not in out and "off again" not in out


def test_a_failed_settings_write_leaves_no_temp_file(tmp_path, monkeypatch):
    conf = tmp_path / "JASP.ini"
    conf.write_text(REAL)

    def locked(src, dst):
        raise PermissionError(13, "Access is denied", str(dst))
    monkeypatch.setattr(jasp.os, "replace", locked)
    with pytest.raises(PermissionError):
        store_of(conf).set(jasp.KEY_ENABLED, True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["JASP.ini"] and conf.read_text() == REAL


def test_connect_says_when_full_fats_own_folder_cannot_be_written(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", lambda _j: pytest.fail("opened JASP without its connection"))

    def full(update):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(state, "save", full)
    assert not cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=w.running,
                           ping=w.ping)
    out = capsys.readouterr().out
    assert "could not save its own records" in out and "No space left" in out
    assert "JASP's settings" not in out and "off again" not in out
    assert conf.read_text() == REAL


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a file this user cannot read")
def test_connect_says_when_jasps_settings_cannot_be_read(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", lambda _j: pytest.fail("opened JASP without its connection"))
    conf.chmod(0o000)
    try:
        assert not cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=w.running,
                               ping=w.ping)
    finally:
        conf.chmod(0o644)
    out = capsys.readouterr().out
    assert "could not read JASP's settings" in out and "own records" not in out
    assert conf.read_text() == REAL


def test_a_version_from_an_old_state_is_not_saved_as_typed(env, monkeypatch, capsys):
    tmp_path, conf = env
    found = {"v": "0.97.0"}  # below the minimum, so setup falls back to the old saved version
    monkeypatch.setattr(jasp, "_detect_os", lambda home: jasp.Jasp(found=True, version=found["v"]))
    state.save({"jasp_version": "0.98.1"})  # saved by Full Fat 0.1.0
    args = [a for a in setup_args(tmp_path, conf) if a not in ("--jasp-version", "0.98.1")]
    assert cli.main(args) == 0
    st = state.load()
    assert st["jasp_version"] == "0.98.1" and "jasp_version_set" not in st  # kept, but not as typed
    assert cli.detect_saved(None, None, st).version == "0.98.1"  # doctor and launch still work
    assert cli.main(args) == 0  # JASP not updated: setup again still works
    found["v"] = "0.99.0"  # JASP is updated
    capsys.readouterr()
    assert cli.main(args) == 0
    assert "as you set earlier" not in capsys.readouterr().out
    st = state.load()
    assert st["jasp_version"] is None and st["jasp_version_set"] is None
    assert cli.detect_saved(None, None, st).version == "0.99.0"


def test_a_typed_version_is_still_saved_as_typed(env):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert state.load()["jasp_version_set"] == "0.98.1"


def test_uninstall_ignores_system_files_and_removes_the_folder(env, capsys):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    (ws / ".DS_Store").write_bytes(b"\0")
    (ws / "plots").mkdir(exist_ok=True)
    (ws / "plots" / "Thumbs.db").write_bytes(b"\0")
    assert cli.main(["uninstall", "--yes"]) == 0
    assert "other file" not in capsys.readouterr().out
    assert not ws.exists()


def test_uninstall_keeps_system_files_next_to_the_users_own(env):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    (ws / "notes.txt").write_text("mine")
    (ws / ".DS_Store").write_bytes(b"\0")
    assert cli.main(["uninstall", "--yes"]) == 0
    assert sorted(x.name for x in ws.iterdir()) == [".DS_Store", "notes.txt"]


def test_adding_chatgpt_after_claude_only_defaults_to_the_app(env, monkeypatch):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    assert state.load().get("chatgpt_in") is None  # nobody chose a place for ChatGPT
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert cli.main(app_setup_args(tmp_path, conf)) == 0
    assert state.load()["chatgpt_in"] == "app"


def test_the_source_compiles_without_warnings():
    import full_fat
    src = Path(full_fat.__file__).parent
    r = subprocess.run([sys.executable, "-W", "error", "-m", "compileall", "-q", "-f", str(src)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_uninstall_keeps_a_users_folder_holding_only_a_system_file(env):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    (ws / "my project").mkdir()
    (ws / "my project" / ".DS_Store").write_bytes(b"\0")
    assert cli.main(["uninstall", "--yes"]) == 0
    assert [p.relative_to(ws).as_posix() for p in sorted(ws.rglob("*"))] == ["my project", "my project/.DS_Store"]


def test_uninstall_keeps_a_link_named_like_a_system_file(env):
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    ws = tmp_path / "ws"
    outside = tmp_path / "outside.txt"
    outside.write_text("mine")
    (ws / ".DS_Store").symlink_to(outside)
    assert cli.main(["uninstall", "--yes"]) == 0
    assert (ws / ".DS_Store").is_symlink() and outside.read_text() == "mine"


def test_a_claude_only_setup_from_0_1_0_does_not_make_the_terminal_chatgpts_default(env, monkeypatch):
    tmp_path, conf = env
    state.save({"apps": ["claude"], "chatgpt_in": "terminal", "claude_in": "browser"})  # what 0.1.0 wrote
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert cli.main(app_setup_args(tmp_path, conf)) == 0
    assert state.load()["chatgpt_in"] == "app"


def test_a_chatgpt_terminal_choice_is_kept(env, monkeypatch):
    tmp_path, conf = env
    state.save({"apps": ["codex"], "chatgpt_in": "terminal"})
    fake = tmp_path / "bin" / "codex"
    fake.write_text("")
    monkeypatch.setenv("FULL_FAT_CODEX", str(fake))
    monkeypatch.setenv("FULL_FAT_CHATGPT_APP", "yes")
    assert cli.main(app_setup_args(tmp_path, conf)) == 0
    assert state.load()["chatgpt_in"] == "terminal"


class MacDefaults:
    """A stand-in for macOS's `defaults` tool that switches the setting on but refuses to switch it off."""

    def __init__(self):
        self.on = False

    def run(self, cmd, timeout=20):
        if cmd[1] == "read":
            return subprocess.CompletedProcess(cmd, 0, "1\n" if self.on else "0\n", "")
        if cmd[1] == "write" and cmd[-1] == "true":
            self.on = True
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[1] == "export":
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", "2026-12-08 21:00:00.000 defaults[4242:99] Could not write "
                                           "domain /Users/x/Library/Preferences/org.jasp-stats.JASP; exiting")


def test_a_refused_switch_off_on_a_mac_does_not_show_defaults_output(env, monkeypatch, capsys):
    mac = MacDefaults()
    monkeypatch.setattr(jasp, "run", mac.run)
    monkeypatch.setattr(jasp, "open_jasp", lambda _j: True)
    j = jasp.Jasp(found=True, flavour="mac", stores=[jasp.Store("defaults", "JASP", domain=jasp.MAC_DOMAIN)])
    assert cli.connect(j, "h", 1, UI(yes=True), is_running=lambda: False, ping=lambda h, p: mac.on)
    out = capsys.readouterr().out.replace("\n  ", " ").replace("\n", " ")
    assert "could not switch JASP's connection off again, because macOS did not accept the change" in out
    assert "full-fat setup" in out and "Could not write domain" not in out and "defaults" not in out


def test_a_failed_switch_off_does_not_show_the_temp_file(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    real = jasp._atomic_write

    def locked(path, text):  # JASP's settings file was made read-only after the switch-on
        if "rpcServerEnabled" not in text:
            raise PermissionError(13, "Permission denied", f"{path}.4242-99{jasp.TMP_SUFFIX}")
        real(path, text)
    monkeypatch.setattr(jasp, "_atomic_write", locked)
    monkeypatch.setattr(jasp, "open_jasp", w.open)
    assert cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=w.running, ping=w.ping)
    out = capsys.readouterr().out.replace("\n  ", " ").replace("\n", " ")
    assert "could not switch JASP's connection off again, because it could not change JASP's settings" in out
    assert "Permission denied" in out and "full-fat setup" in out
    assert "full-fat-tmp" not in out and "4242" not in out and "Errno" not in out


def test_a_failed_switch_off_in_full_fats_own_folder_says_so(env, monkeypatch, capsys):
    tmp_path, conf = env
    w = World(conf)
    monkeypatch.setattr(jasp, "open_jasp", w.open)

    def full(store, recheck=True):  # as link.remember does when the disk is full
        raise state.RecordsError(28, "No space left on device", None)
    monkeypatch.setattr(link, "switch_off", full)
    assert cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=w.running, ping=w.ping)
    out = capsys.readouterr().out.replace("\n  ", " ").replace("\n", " ")
    assert "could not switch JASP's connection off again, because it could not save its own records" in out
    assert "No space left" in out and "Errno" not in out


def test_setup_that_cannot_switch_the_setting_off_says_it_plainly(env, monkeypatch, capsys):
    tmp_path, conf = env

    def locked(store, recheck=True):
        raise PermissionError(13, "Permission denied", f"{conf}.4242-99{jasp.TMP_SUFFIX}")
    monkeypatch.setattr(link, "switch_off", locked)
    cli.main(setup_args(tmp_path, conf))
    out = capsys.readouterr().out.replace("\n  ", " ").replace("\n", " ")
    assert "could not get JASP ready for chats, because it could not change JASP's settings" in out
    assert "Permission denied" in out and "full-fat-tmp" not in out and "Errno" not in out


def test_uninstall_that_cannot_put_the_setting_back_says_it_plainly(env, monkeypatch, capsys):
    tmp_path, conf = env
    assert cli.main(setup_args(tmp_path, conf)) == 0
    conf.write_text(REAL + "rpcServerEnabled=true\n")  # left on by a launch that was cut short

    def locked(path, text):
        raise PermissionError(13, "Permission denied", f"{path}.4242-99{jasp.TMP_SUFFIX}")
    monkeypatch.setattr(jasp, "_atomic_write", locked)
    capsys.readouterr()
    assert cli.main(["uninstall", "--yes"]) == 1
    out = capsys.readouterr().out.replace("\n  ", " ").replace("\n", " ")
    assert "could not put JASP's setting back, because it could not change JASP's settings" in out
    assert "Permission denied" in out and "uninstall again" in out
    assert "full-fat-tmp" not in out and "Errno" not in out
