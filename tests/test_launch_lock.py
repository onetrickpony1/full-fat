"""Two launches at once (the icon clicked twice) don't undo each other (#27)."""
import os
import subprocess
import sys

import pytest

from full_fat import cli, jasp, link, state
from full_fat.ui import UI

REAL = "[General]\naiEnabled=true\n"
ON = REAL + "rpcServerEnabled=true\n"


@pytest.fixture
def conf(tmp_path, monkeypatch):
    c = tmp_path / "jasp" / "JASP.conf"
    c.parent.mkdir()
    c.write_text(REAL)
    monkeypatch.setattr("full_fat.ui.time.sleep", lambda s: None)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    return c


@pytest.fixture
def other_launch():
    """Another Full Fat that has switched the setting on and is opening JASP."""
    lock = link.LaunchLock()
    assert lock.acquire()
    yield lock
    lock.release()


def the_jasp(conf):
    return jasp.detect(str(conf), "0.98.1")


def test_one_lock_at_a_time():
    a, b = link.LaunchLock(), link.LaunchLock()
    assert a.acquire() and a.acquire() and not b.acquire()
    assert a.path.read_text() == f"{os.getpid()}\n"
    a.release()
    assert b.acquire()
    b.release()
    assert not b.path.exists()


def test_the_lock_of_a_launch_that_was_killed_is_free():
    code = ("import os; from full_fat import link; assert link.LaunchLock().acquire(); print('held', flush=True); "
            "os._exit(9)")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert p.stdout.strip() == "held" and link.LaunchLock().path.exists()
    lock = link.LaunchLock()
    assert lock.acquire()
    lock.release()


def test_a_second_launch_only_waits_for_jasp(conf, monkeypatch, other_launch, capsys):
    conf.write_text(ON)  # the other launch switched it on
    monkeypatch.setattr(jasp, "open_jasp", lambda j: pytest.fail("opened a second JASP"))
    pings = []
    ok = cli.connect(the_jasp(conf), "h", 1, UI(yes=True), is_running=lambda: pytest.fail("looked for JASP"),
                     ping=lambda h, p: pings.append(1) or len(pings) > 3)
    assert ok and conf.read_text() == ON  # still on: the other launch switches it off when its JASP has started
    assert "already opening JASP in another window" in capsys.readouterr().out


def test_a_second_launch_that_is_stopped_leaves_the_setting_alone(conf, other_launch):
    conf.write_text(ON)
    pings = []

    def ping(h, p):
        pings.append(1)
        if len(pings) > 3:
            raise KeyboardInterrupt  # Ctrl+C in the second window
        return False
    with pytest.raises(KeyboardInterrupt):
        cli.connect(the_jasp(conf), "h", 1, UI(yes=True), is_running=lambda: True, ping=ping)
    assert conf.read_text() == ON


def test_a_second_launch_that_gives_up_leaves_the_setting_alone(conf, other_launch, capsys):
    conf.write_text(ON)
    assert not cli.connect(the_jasp(conf), "h", 1, UI(yes=True), is_running=lambda: True,
                           ping=lambda h, p: False, start_wait=0.05)
    assert conf.read_text() == ON and "other Full Fat window" in capsys.readouterr().out


def test_a_second_launch_takes_over_when_the_first_ends_without_jasp(conf, monkeypatch, other_launch):
    up = {"jasp": False, "server": False, "pings": 0}

    def open_jasp(j):
        up["jasp"], up["server"] = True, jasp.Store("ini", "", path=conf).enabled()
        return True

    def ping(h, p):
        up["pings"] += 1
        if up["pings"] == 3:
            other_launch.release()  # the first launch stopped before it opened JASP
        return up["server"]
    monkeypatch.setattr(jasp, "open_jasp", open_jasp)
    assert cli.connect(the_jasp(conf), "h", 1, UI(yes=True), is_running=lambda: up["jasp"], ping=ping)
    assert up["server"] and conf.read_text() == REAL


def test_setup_during_a_launch_leaves_the_setting_alone(conf, other_launch, capsys):
    state.save({"jasp_changes": [{"store": jasp.Store("ini", "JASP", path=conf).to_json(), "previous": None}]})
    conf.write_text(ON)
    assert cli.prepare_link(the_jasp(conf), UI(yes=True))
    assert conf.read_text() == ON and "opening JASP in another window" in capsys.readouterr().out


def test_setup_without_a_record_during_a_launch_does_not_take_the_setting_for_yours(conf, other_launch):
    conf.write_text(ON)
    assert cli.prepare_link(the_jasp(conf), UI(yes=True))
    assert "jasp_changes" not in state.load()  # recorded later, when it is off again


def test_closing_the_second_window_leaves_the_setting_alone(conf, other_launch):
    conf.write_text(ON)
    console = []

    class Console:
        def add(self, fn):
            console.append(fn)

        def remove(self, fn):
            console.remove(fn)
    store = jasp.Store("ini", "JASP", path=conf)
    with cli.console_close_guard(store, Console(), owns=lambda: False):
        console[0](cli.CTRL_CLOSE_EVENT)
    assert conf.read_text() == ON


def test_jasp_open_with_the_setting_on_waits_as_long_as_a_start(conf, monkeypatch):
    """JASP still starting (its first-start question) after a launch that ended: wait start_wait, not 30 s."""
    conf.write_text(ON)
    waits = []
    monkeypatch.setattr(cli, "waiting", lambda ui, msg, check, poll=2.0, timeout=None: waits.append(timeout))
    cli.connect(the_jasp(conf), "h", 1, UI(yes=True), is_running=lambda: True, ping=lambda h, p: False,
                start_wait=300)
    assert waits[0] == 300


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="flock, and /proc to tell the lock's file")
def test_a_drive_without_file_locks_does_not_stop_a_launch(conf, monkeypatch):
    """flock failing with ENOLCK (some network drives): carry on without the lock, not "free disk space"."""
    import errno
    import fcntl
    real = fcntl.flock

    def no_locks(fd, op):
        if os.readlink(f"/proc/self/fd/{fd}").endswith("launch.lock"):
            raise OSError(errno.ENOLCK, "No locks available")
        return real(fd, op)
    monkeypatch.setattr(fcntl, "flock", no_locks)
    up = {"jasp": False, "server": False}

    def open_jasp(j):
        up["jasp"], up["server"] = True, jasp.Store("ini", "", path=conf).enabled()
        return True
    monkeypatch.setattr(jasp, "open_jasp", open_jasp)
    assert cli.connect(the_jasp(conf), "h", 1, UI(yes=True), is_running=lambda: up["jasp"],
                       ping=lambda h, p: up["server"])
    assert up["server"] and conf.read_text() == REAL


def test_a_lock_that_cant_be_made_for_a_moment_is_tried_again(monkeypatch):
    tries = []

    def flaky(self):
        tries.append(1)
        if len(tries) < 3:
            raise OSError("busy for a moment")
        return False  # then: another launch holds it
    monkeypatch.setattr(link.LaunchLock, "acquire", flaky)
    assert cli._owns(link.LaunchLock()) is False and len(tries) == 3
    tries.clear()

    def broken(self):
        tries.append(1)
        raise OSError("can't be made")
    monkeypatch.setattr(link.LaunchLock, "acquire", broken)
    assert cli._owns(link.LaunchLock()) is True and len(tries) == 3  # can't be made at all: switch off anyway
