"""Closing the Terminal, logging out or shutting down while Full Fat opens JASP still switches the setting off."""

import os
import signal
import subprocess
import sys
import time

import pytest

from full_fat import cli, jasp, link
from full_fat.ui import UI

REAL = "[General]\naiEnabled=true\n"

# A launch that switched the setting on, opened a pretend JASP and now waits for it to answer (it never does).
# The pretend JASP is a real program, which reports whether it was started with any signal ignored.
CHILD = r'''
import subprocess, sys
from full_fat import cli, jasp
from full_fat.ui import UI

PROBE = ("import signal; print(*[signal.getsignal(getattr(signal, n)) is signal.SIG_IGN "
         "for n in ('SIGHUP', 'SIGTERM', 'SIGINT')])")
up = []

def open_jasp(j):
    up.append(True)
    ignored = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True).stdout.strip()
    print("OPENED", ignored, flush=True)
    return True

jasp.open_jasp = open_jasp
cli.connect(jasp.detect(sys.argv[1], "0.98.1"), "127.0.0.1", 1, UI(yes=True), is_running=lambda: bool(up),
            ping=lambda h, p: False, start_wait=600)
print("RETURNED", flush=True)
'''


@pytest.fixture
def conf(tmp_path):
    c = tmp_path / "jasp" / "JASP.conf"
    c.parent.mkdir()
    c.write_text(REAL)
    return c


def store_of(c):
    return jasp.Store("ini", "JASP", path=c)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("sig", ["SIGHUP", "SIGTERM", "SIGINT"])
def test_a_stopped_launch_switches_the_setting_off(conf, sig):
    p = subprocess.Popen([sys.executable, "-c", CHILD, str(conf)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, text=True, env=os.environ.copy())
    try:
        line = ""
        deadline = time.monotonic() + 30
        while not line.startswith("OPENED") and time.monotonic() < deadline:
            line = p.stdout.readline()
            if not line and p.poll() is not None:
                break
        assert line.startswith("OPENED"), p.stderr.read()
        assert line.split()[1:] == ["False", "False", "False"]  # JASP starts with no signal ignored
        assert store_of(conf).enabled()  # on while JASP opens
        p.send_signal(getattr(signal, sig))
        out, err = p.communicate(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    assert "RETURNED" not in out
    assert p.returncode != 0
    assert "rpcServerEnabled" not in conf.read_text(), err  # off again on disk
    assert conf.read_text() == REAL


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_connect_puts_the_signal_handlers_back(conf, monkeypatch):
    before = {n: signal.getsignal(getattr(signal, n)) for n in ("SIGHUP", "SIGTERM", "SIGINT")}
    up = []
    monkeypatch.setattr(jasp, "open_jasp", lambda j: up.append(True) or True)
    seen = {}

    def ping(h, p):
        seen.update({n: signal.getsignal(getattr(signal, n)) for n in ("SIGHUP", "SIGTERM")})
        return bool(up)
    assert cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=lambda: bool(up),
                       ping=ping)
    assert seen["SIGHUP"] not in (signal.SIG_DFL, signal.SIG_IGN)  # caught while JASP opens
    assert {n: signal.getsignal(getattr(signal, n)) for n in before} == before
    assert conf.read_text() == REAL


def test_a_second_ctrl_c_does_not_stop_switching_off(conf, monkeypatch):
    up = []
    monkeypatch.setattr(jasp, "open_jasp", lambda j: up.append(True) or True)
    real = link.switch_off

    def pressed_again(store):
        signal.raise_signal(signal.SIGINT)  # Ctrl+C again, while Full Fat switches the setting off
        time.sleep(0.05)
        return real(store)
    monkeypatch.setattr(link, "switch_off", pressed_again)
    with pytest.raises(KeyboardInterrupt):  # the Ctrl+C still stops Full Fat, but afterwards
        cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=lambda: bool(up),
                    ping=lambda h, p: bool(up))
    assert conf.read_text() == REAL
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


class FakeConsole:
    """Stands in for Windows' SetConsoleCtrlHandler."""

    def __init__(self):
        self.handlers = []

    def add(self, fn):
        self.handlers.append(fn)

    def remove(self, fn):
        self.handlers.remove(fn)


@pytest.mark.parametrize("event,switched", [(2, True), (5, True),
                                            (6, True), (0, False), (1, False)])
def test_closing_the_windows_console_switches_the_setting_off(conf, event, switched):
    store = store_of(conf)
    console = FakeConsole()
    with cli.console_close_guard(store, console):
        link.switch_on(store)
        assert len(console.handlers) == 1
        assert console.handlers[0](event) is False  # let Windows go on and end Full Fat (or Python see Ctrl+C)
        assert store.enabled() is not switched
    assert console.handlers == []


def test_a_console_close_that_fails_to_switch_off_is_quiet(conf, monkeypatch):
    console = FakeConsole()

    def broken(store):
        raise OSError("locked")
    monkeypatch.setattr(link, "switch_off", broken)
    with cli.console_close_guard(store_of(conf), console):
        assert console.handlers[0](cli.CTRL_CLOSE_EVENT) is False
