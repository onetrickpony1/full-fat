"""Full Fat takes Qt's lock file for JASP's INI settings, as QSettings does (#24)."""
import os
import subprocess
import sys
import threading
import time

import pytest

from full_fat import jasp, link
from full_fat.jasp import KEY_ENABLED as KEY, Store


@pytest.fixture
def conf(tmp_path):
    p = tmp_path / "JASP.conf"
    p.write_text("[General]\nfoo=1\n")
    return p


def lock_of(conf):
    return conf.with_name(conf.name + ".lock")


def live_lock(conf, host=None, pid=None):
    """A lock in QLockFile's format, as a running JASP holds it while it saves (\n line ends, also on Windows)."""
    text = f"{pid or os.getpid()}\n{jasp._process_name()}\n{host or jasp._host_name()}\n\n\n"
    lock_of(conf).write_bytes(text.encode("utf-8"))


def test_the_lock_is_in_qlockfile_form_and_goes_afterwards(conf, monkeypatch):
    seen = []
    real = jasp._atomic_write
    monkeypatch.setattr(jasp, "_atomic_write", lambda p, t: seen.append(lock_of(conf).read_text()) or real(p, t))
    Store("ini", "JASP", path=conf).set(KEY, True)
    assert seen == [f"{os.getpid()}\n{jasp._process_name()}\n{jasp._host_name()}\n\n\n"]
    assert not lock_of(conf).exists() and conf.read_text() == "[General]\nfoo=1\nrpcServerEnabled=true\n"


def test_waits_while_another_program_holds_the_lock(conf):
    live_lock(conf)
    def saved():  # the other program has saved (Windows can't delete a file someone is reading this moment)
        for _ in range(100):
            try:
                return lock_of(conf).unlink()
            except PermissionError:
                time.sleep(0.01)
    threading.Timer(0.4, saved).start()
    start = time.monotonic()
    Store("ini", "JASP", path=conf).set(KEY, True)
    assert time.monotonic() - start >= 0.35 and "rpcServerEnabled=true" in conf.read_text()


def test_a_lock_older_than_30_seconds_is_stale(conf):
    live_lock(conf)
    old = time.time() - 31
    os.utime(lock_of(conf), (old, old))
    start = time.monotonic()
    Store("ini", "JASP", path=conf).set(KEY, True)
    assert time.monotonic() - start < 2 and not lock_of(conf).exists()


def test_a_lock_of_a_program_that_has_ended_is_stale(conf):
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    live_lock(conf, pid=p.pid)
    start = time.monotonic()
    Store("ini", "JASP", path=conf).set(KEY, True)
    assert time.monotonic() - start < 2 and not lock_of(conf).exists()


def test_a_lock_held_too_long_stops_with_the_file_unchanged(conf, monkeypatch):
    monkeypatch.setattr(jasp, "QT_LOCK_WAIT", 0.3)
    live_lock(conf, host="another-computer")  # can't tell whether its program still runs: wait for 30 s
    with pytest.raises(jasp.SettingsLocked):
        Store("ini", "JASP", path=conf).set(KEY, True)
    assert conf.read_text() == "[General]\nfoo=1\n" and lock_of(conf).exists()


def test_two_writers_at_once_both_keep_their_change(conf):
    """Each read, change and write runs alone, so neither undoes the other."""
    a, b = Store("ini", "JASP", path=conf), Store("ini", "JASP", path=conf)
    errors = []

    def write(store, key):
        try:
            for _ in range(30):
                store.set(key, True)
                store.remove(key)
            store.set(key, True)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=write, args=(a, "aaa")), threading.Thread(target=write, args=(b, "zzz"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors and jasp.ini_get(conf.read_text(), "aaa") == "true" == jasp.ini_get(conf.read_text(), "zzz")


def test_switch_off_writes_again_when_it_is_undone(conf, monkeypatch):
    store = Store("ini", "JASP", path=conf)
    link.switch_on(store)
    waited = []

    def jasp_saves_its_old_copy(seconds):  # a program that wrote without the lock puts "on" back
        waited.append(seconds)
        conf.write_text("[General]\nfoo=1\nrpcServerEnabled=true\n")
    monkeypatch.setattr(link, "RECHECK_AFTER", 1.0)
    monkeypatch.setattr(link.time, "sleep", jasp_saves_its_old_copy)
    assert link.switch_off(store) is True
    assert waited == [1.0] and conf.read_text() == "[General]\nfoo=1\n" and not store.enabled()


def test_a_lock_held_for_good_does_not_leave_the_setting_on(conf, monkeypatch):
    """switch_off waits for Qt's lock, then writes without it: off must not wait for good. Switching on still
    stops."""
    monkeypatch.setattr(jasp, "QT_LOCK_WAIT", 0.3)
    store = Store("ini", "JASP", path=conf)
    link.switch_on(store)
    live_lock(conf)
    fd = os.open(lock_of(conf), os.O_RDWR)  # held by a program that never lets go
    try:
        if os.name != "nt":
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(jasp.SettingsLocked):
            store.set(KEY, True)
        assert link.switch_off(store) is True
        assert conf.read_text() == "[General]\nfoo=1\n" and lock_of(conf).exists()
    finally:
        os.close(fd)


def test_a_replace_refused_for_a_moment_on_windows_is_tried_again(tmp_path, monkeypatch):
    """Windows refuses to replace a file another program has open; the write tries again for a moment."""
    target = tmp_path / "JASP.conf"
    target.write_text("old")
    real, calls = os.replace, []

    def busy_once(src, dst):
        calls.append(dst)
        if len(calls) == 1:
            raise PermissionError(13, "Permission denied")
        real(src, dst)
    monkeypatch.setattr(jasp.os, "replace", busy_once)
    monkeypatch.setattr(jasp, "_WINDOWS", True)
    monkeypatch.setattr(jasp.time, "sleep", lambda s: None)
    jasp._atomic_write(target, "new")
    assert target.read_text() == "new" and len(calls) == 2
