"""Closing the Terminal, logging out or shutting down while Full Fat opens JASP still switches the setting off."""

import inspect
import json
import os
import signal
import subprocess
import sys
import threading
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

    def pressed_again(store, **kw):
        signal.raise_signal(signal.SIGINT)  # Ctrl+C again, while Full Fat switches the setting off
        time.sleep(0.05)
        return real(store, **kw)
    monkeypatch.setattr(link, "switch_off", pressed_again)
    with pytest.raises(KeyboardInterrupt):  # the Ctrl+C still stops Full Fat, but afterwards
        cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=lambda: bool(up),
                    ping=lambda h, p: bool(up))
    assert conf.read_text() == REAL
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_ctrl_break_on_windows_stops_like_ctrl_c_and_switches_the_setting_off(conf, monkeypatch):
    """Windows ends a program at once on Ctrl+Break unless it handles SIGBREAK (only Windows has it: elsewhere a
    spare signal stands in, with Windows' list of stop signals)."""
    if not hasattr(signal, "SIGBREAK"):
        monkeypatch.setattr(signal, "SIGBREAK", signal.SIGUSR1, raising=False)
        monkeypatch.setattr(cli.StopSignals, "NAMES", cli.StopSignals.WINDOWS_NAMES)
    before = signal.getsignal(signal.SIGBREAK)
    up = []
    monkeypatch.setattr(jasp, "open_jasp", lambda j: up.append(True) or True)

    def ping(h, p):
        if up:
            assert store_of(conf).enabled()  # on while JASP opens
            signal.raise_signal(signal.SIGBREAK)  # Ctrl+Break while Full Fat waits for JASP
        return False
    with pytest.raises(KeyboardInterrupt):
        cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=lambda: bool(up), ping=ping)
    assert up and conf.read_text() == REAL
    assert signal.getsignal(signal.SIGBREAK) == before


class FakeConsole:
    """Stands in for Windows' SetConsoleCtrlHandler."""

    def __init__(self):
        self.handlers = []

    def add(self, fn):
        self.handlers.append(fn)

    def remove(self, fn):
        self.handlers.remove(fn)


@pytest.mark.parametrize("event,switched", [(2, True), (5, True),
                                            (6, True), (0, False), (1, True)])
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

    def broken(store, **kw):
        raise OSError("locked")
    monkeypatch.setattr(link, "switch_off", broken)
    with cli.console_close_guard(store_of(conf), console):
        assert console.handlers[0](cli.CTRL_CLOSE_EVENT) is False


# macOS keeps JASP's settings behind its `defaults` tool. This stand-in keeps them in a JSON file and is slow
# enough for a signal to arrive while it runs.
FAKE_DEFAULTS = r'''
import json, os, sys, time
f = os.environ["FAKE_DEFAULTS"]
d = json.load(open(f)) if os.path.exists(f) else {}
time.sleep(0.3)
op, dom, key = sys.argv[1:4]
if op == "read":
    if key in d:
        print(d[key])
        sys.exit(0)
    sys.exit(1)
if op == "write":
    d[key] = "1" if sys.argv[5] == "true" else "0"
elif op == "delete":
    if key not in d:
        sys.exit(1)
    d.pop(key)
elif op != "export":
    sys.exit(2)
with open(f + ".tmp", "w") as out:
    json.dump(d, out)
os.replace(f + ".tmp", f)
'''

MAC_CHILD = r'''
from full_fat import cli, jasp
from full_fat.ui import UI
j = jasp.Jasp(found=True, flavour="mac", stores=[jasp.Store("defaults", "JASP", domain="org.jasp-stats.JASP")])
up = []

def open_jasp(j):
    up.append(True)
    print("OPENED", flush=True)
    return True

jasp.open_jasp = open_jasp
cli.connect(j, "127.0.0.1", 1, UI(yes=True), is_running=lambda: bool(up), ping=lambda h, p: False, start_wait=600)
'''


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminals")
def test_closing_the_terminal_switches_a_macos_setting_off(tmp_path):
    """Closing a Terminal window hangs up its terminal, and the shell sends SIGHUP to every program in the
    foreground job, often twice. The `defaults` that switches the setting off must survive the second."""
    pty = pytest.importorskip("pty")
    import fcntl
    import termios
    if not hasattr(termios, "TIOCSCTTY"):
        pytest.skip("cannot give a program its own terminal here")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "defaults"
    tool.write_text(f"#!{sys.executable}\n" + FAKE_DEFAULTS)
    tool.chmod(0o755)
    store = tmp_path / "defaults.json"
    store.write_text(json.dumps({"aiEnabled": "1"}))
    env = dict(os.environ, FAKE_DEFAULTS=str(store), PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    try:
        master, slave = pty.openpty()
    except OSError:
        pytest.skip("no terminal available")

    def own_terminal():  # the program runs as a Terminal window's job: its own group, the terminal its own
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    p = subprocess.Popen([sys.executable, "-c", MAC_CHILD], stdin=slave, stdout=slave, stderr=slave, env=env,
                         start_new_session=True, preexec_fn=own_terminal)
    os.close(slave)
    try:
        seen = b""
        deadline = time.monotonic() + 30
        while b"OPENED" not in seen and time.monotonic() < deadline:
            try:
                seen += os.read(master, 4096)
            except OSError:
                break
        assert b"OPENED" in seen, seen.decode(errors="replace")
        assert json.loads(store.read_text()).get("rpcServerEnabled") == "1"
        os.killpg(p.pid, signal.SIGHUP)  # the window closes: the shell passes the hang-up on to the job
        time.sleep(0.15)  # Full Fat is now switching the setting off, through the slow `defaults`
        os.killpg(p.pid, signal.SIGHUP)  # and again (fish does)
        os.close(master)  # the terminal is gone
        master = None
        p.wait(timeout=30)
    finally:
        if master is not None:
            os.close(master)
        if p.poll() is None:
            p.kill()
            p.wait()
    assert p.returncode != 0
    assert "rpcServerEnabled" not in json.loads(store.read_text())


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("second", ["SIGHUP", "SIGTERM", "SIGINT"])
def test_a_second_signal_before_the_switch_off_starts_is_kept_for_later(conf, monkeypatch, second):
    """The first SIGHUP stops the wait. A second one that arrives as the `finally` begins, before the
    switch-off, must not cut it short."""
    up, fired = [], []
    monkeypatch.setattr(jasp, "open_jasp", lambda j: up.append(True) or True)
    source = cli.connect.__code__

    def trace(frame, event, arg):
        if frame.f_code is not source:
            return None

        def line(f, e, a):
            if e == "line" and fired == ["first"] and "if store is not None" in \
                    inspect.getsourcelines(source)[0][f.f_lineno - source.co_firstlineno]:
                fired.append("second")
                signal.raise_signal(getattr(signal, second))
            return line
        return line

    def ping(h, p):
        if up and not fired:
            fired.append("first")
            signal.raise_signal(signal.SIGHUP)  # the Terminal closes while Full Fat waits
        return False
    sys.settrace(trace)
    try:
        with pytest.raises(SystemExit):
            cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=lambda: bool(up),
                        ping=ping, start_wait=5)
    finally:
        sys.settrace(None)
    assert fired == ["first", "second"]
    assert conf.read_text() == REAL


def test_the_windows_handler_waits_for_a_write_in_progress(conf):
    store = store_of(conf)
    console = FakeConsole()
    with cli.console_close_guard(store, console):
        link.switch_on(store)
        with cli.SETTING_LOCK:  # the main thread is changing the setting
            t = threading.Thread(target=console.handlers[0], args=(cli.CTRL_CLOSE_EVENT,))
            t.start()
            time.sleep(0.2)
            assert store.enabled()  # the handler waits instead of writing at the same time
        t.join(10)
    assert conf.read_text() == REAL


def test_a_closing_window_stops_the_setting_going_on_again(conf, monkeypatch):
    """The Windows handler switched the setting off while the main thread waited to switch it on: Windows ends
    Full Fat a moment later, so the main thread must not switch it on in between."""
    store = store_of(conf)
    console = FakeConsole()
    monkeypatch.setattr(jasp, "open_jasp", lambda j: pytest.fail("opened JASP while the window closes"))
    with cli.console_close_guard(store, console):
        console.handlers[0](cli.CTRL_CLOSE_EVENT)
        assert not cli.connect(jasp.detect(str(conf), "0.98.1"), "h", 1, UI(yes=True), is_running=lambda: False,
                               ping=lambda h, p: False)
        assert conf.read_text() == REAL
    assert not cli.WINDOW_CLOSING.is_set()  # only for that window
