"""jasp.running() on Linux: a JASP of a hidden test session (APPCHECK_SESSION) is not the user's JASP."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from full_fat import jasp

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


def fake_proc(tmp_path, comm, environ, state=None, threads=1):
    d = tmp_path / "proc" / "4242"
    d.mkdir(parents=True)
    (d / "comm").write_text(comm + "\n")
    if state is not None:
        (d / "stat").write_text(f"4242 ({comm}) {state} 1 4242 4242 0 -1 4194304 100 0 0 0\n")
    if state is not None and threads is not None:
        (d / "status").write_text(f"Name:\t{comm}\nState:\t{state}\nThreads:\t{threads}\n")
    if environ is not None:
        (d / "environ").write_bytes(environ)
    return d


@pytest.fixture
def on_linux(monkeypatch):
    monkeypatch.setattr(jasp, "system", lambda: "linux")


def test_user_jasp_counts(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "JASP", b"HOME=/home/u\0PATH=/usr/bin\0")
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert jasp.running()


def test_session_jasp_does_not_count(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "JASP", b"HOME=/home/u\0APPCHECK_SESSION=/x/session-1\0PATH=/usr/bin\0")
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert not jasp.running()


def test_name_inside_a_value_counts(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "JASP", b"NOTE=APPCHECK_SESSION=/x\0")
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert jasp.running()


def test_unreadable_environ_counts(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "JASP", None)  # no environ file: reading it fails
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert jasp.running()


@pytest.mark.parametrize("state", ["Z", "X"])
def test_dead_jasp_does_not_count(tmp_path, monkeypatch, on_linux, state):
    fake_proc(tmp_path, "JASP", None, state)  # zombie: environ cannot be read
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert not jasp.running()


@pytest.mark.parametrize("state", ["S", "R", "D"])
def test_live_jasp_with_unreadable_environ_counts(tmp_path, monkeypatch, on_linux, state):
    fake_proc(tmp_path, "JASP", None, state)
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert jasp.running()


def test_zombie_main_thread_with_other_threads_counts(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "JASP", None, "Z", threads=2)
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert jasp.running()


def test_zombie_with_unreadable_status_counts(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "JASP", None, "Z", threads=None)
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert jasp.running()


def test_name_with_brackets_in_stat(tmp_path, monkeypatch, on_linux):
    """The state is found after the last ")" of the name, which may hold spaces and brackets."""
    d = fake_proc(tmp_path, "JASP", None)
    (d / "stat").write_text("4242 (JA) SP Z) Z 1 4242\n")
    (d / "status").write_text("Threads:\t1\n")
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert not jasp.running()


def test_other_program_with_the_variable(tmp_path, monkeypatch, on_linux):
    fake_proc(tmp_path, "sleep", b"APPCHECK_SESSION=/x\0")
    monkeypatch.setattr(jasp, "PROC", tmp_path / "proc")
    assert not jasp.running()


def _wait_named(p, name="JASP"):
    """Wait until the process shows under `name`, and fail clearly if it died on the way."""
    for _ in range(100):
        try:
            if Path(f"/proc/{p.pid}/comm").read_text().strip() == name:
                assert p.poll() is None, "stand-in exited at once"
                return
        except OSError:
            pass
        time.sleep(0.02)
    raise AssertionError("stand-in did not start")


def make_stand_in(tmp_path, program=None):
    """A file named JASP that sleeps. A copy of the Python interpreter, because it ignores its own name
    (`sleep` can be a multi-call binary that exits at once when it is not called sleep)."""
    standin = tmp_path / "JASP"
    shutil.copy2(program or os.path.realpath(sys.executable), standin)
    return standin


def stand_in_env(env):
    """The copy is not in its install folder, so tell it where Python's own files are."""
    return dict(env, PYTHONHOME=sys.base_prefix)


SLEEP = ["-c", "import time; time.sleep(30)"]


@linux
def test_multi_call_stand_in_is_caught(tmp_path):
    """A stand-in that exits at once (like a multi-call coreutils sleep named JASP) fails with a clear message."""
    sh = shutil.which("true")
    if not sh:
        pytest.skip("no true program")
    standin = make_stand_in(tmp_path, sh)
    p = subprocess.Popen([str(standin)])
    try:
        time.sleep(0.3)  # it has exited by now and is a zombie: its name still reads JASP
        with pytest.raises(AssertionError, match="exited at once"):
            _wait_named(p)
    finally:
        p.kill()
        p.wait()


@linux
def test_stand_in_processes(tmp_path):
    """A real stand-in: a copy of Python named JASP, with and without APPCHECK_SESSION."""
    if jasp.running():
        pytest.skip("a JASP is open on this computer")
    standin = make_stand_in(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "APPCHECK_SESSION"}

    tagged = subprocess.Popen([str(standin), *SLEEP], env=stand_in_env(dict(env, APPCHECK_SESSION=str(tmp_path / "session"))))
    try:
        _wait_named(tagged)
        assert not jasp.running()
        user = subprocess.Popen([str(standin), *SLEEP], env=stand_in_env(env))
        try:
            _wait_named(user)
            assert jasp.running()
        finally:
            user.kill()
            user.wait()
        assert not jasp.running()
    finally:
        tagged.kill()
        tagged.wait()


@linux
def test_zombie_stand_in_does_not_count(tmp_path):
    """A real zombie named JASP (exited, not yet reaped) is not an open JASP."""
    if jasp.running():
        pytest.skip("a JASP is open on this computer")
    if not shutil.which("true"):
        pytest.skip("no true program")
    p = subprocess.Popen([str(make_stand_in(tmp_path, shutil.which("true")))])
    try:
        for _ in range(100):
            state = Path(f"/proc/{p.pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            if state == "Z":
                break
            time.sleep(0.02)
        assert state == "Z"
        assert Path(f"/proc/{p.pid}/comm").read_text().strip() == "JASP"
        assert not jasp.running()
    finally:
        p.wait()
