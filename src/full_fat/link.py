"""JASP's connection for chats (its MCP server, the setting rpcServerEnabled) is on only while Full Fat opens JASP.

While the setting is on, any program on this computer can reach JASP whenever JASP starts. JASP reads the setting
once, when it starts, and never writes it back unless the user ticks its box (see the end of jasp.py's docstring).
So Full Fat switches it on, starts JASP, waits until JASP answers, and switches it off again. JASP's connection
then stays up until JASP quits, and the next JASP start without Full Fat has none.

A user who had switched the setting on before Full Fat keeps it: Full Fat records the value it first found
(state key `jasp_changes`, field `previous`) and only ever puts that value back. When the user switches it off
in JASP later, the next launch or setup records that instead (`refresh`).
"""

from __future__ import annotations

import contextlib
import errno
import os
import time
from pathlib import Path

from . import jasp, state

# After switching the setting off, read it again this many seconds later and switch it off again if something
# undid it (a program that saved JASP's settings without Qt's lock). INI files only: macOS keeps each key apart.
RECHECK_AFTER = 1.0


def record(store: jasp.Store) -> dict | None:
    for c in state.load().get("jasp_changes", []):
        if isinstance(c, dict) and isinstance(c.get("store"), dict) and \
                jasp.Store.from_json(c["store"]).ident() == store.ident():
            return c
    return None


_FOUND = object()


def remember(store: jasp.Store, previous=_FOUND) -> dict:
    """Back up JASP's settings and note the original value, the first time Full Fat sees this store. previous:
    the value to note instead of the one found (None: the setting was not there)."""
    rec = record(store)
    if rec is not None:
        return rec
    store.backup(state.backup_dir())
    rec = {"store": store.to_json(), "previous": store.get(jasp.KEY_ENABLED) if previous is _FOUND else previous}
    changes = [c for c in state.load().get("jasp_changes", []) if isinstance(c, dict)]
    state.save({"jasp_changes": changes + [rec]})
    return rec


def refresh(store: jasp.Store, rec: dict | None) -> dict | None:
    """A setting Full Fat recorded as the user's own that is off now: the user switched it off in JASP since.
    Record the value it has now, so Full Fat puts that back after a launch instead of leaving it on."""
    if not users_own(rec):
        return rec
    try:
        now = store.read(jasp.KEY_ENABLED)
    except OSError:  # can't tell: keep the record
        return rec
    if jasp.qt_bool(now):
        return rec
    rec = {**rec, "previous": now}
    changes = [c for c in state.load().get("jasp_changes", []) if isinstance(c, dict)]
    state.save({"jasp_changes": [rec if isinstance(c.get("store"), dict) and
                                 jasp.Store.from_json(c["store"]).ident() == store.ident() else c
                                 for c in changes]})
    return rec


def users_own(rec: dict | None) -> bool:
    """The setting was on before Full Fat touched it: it belongs to the user and stays on."""
    if rec is None:
        return False
    prev = rec.get("previous")
    return jasp.qt_bool(str(prev).lower() if isinstance(prev, bool) else prev)


def switch_on(store: jasp.Store) -> bool:
    refresh(store, remember(store))
    if not jasp.qt_bool(store.get(jasp.KEY_ENABLED)):  # also a value Full Fat can't decode: write a plain "true"
        store.set(jasp.KEY_ENABLED, True)
    return store.enabled()


def switch_off(store: jasp.Store, recheck: bool = True) -> bool:
    """Put back the value from before Full Fat. False when it stays on because it is the user's own."""
    rec = remember(store)
    if users_own(rec):
        return False
    restore(rec)
    if recheck and store.kind == "ini":
        time.sleep(RECHECK_AFTER)
        if store.enabled():
            restore(rec)
    return True


def restore(rec: dict) -> None:
    """Put one recorded store back as it was before Full Fat (unless it was on, which stays). An INI file is
    written also when Qt's lock on it stays taken past the wait: off must not wait for good."""
    if users_own(rec):
        return
    store = jasp.Store.from_json(rec["store"])
    if store.kind == "ini" and not store.exists():
        return
    prev = rec.get("previous")
    # A macOS store is written without reading it first: a `defaults read` that failed would look like "off".
    # Removing a key that is not there changes nothing.
    always = store.kind == "defaults"
    if prev is None:
        if always or store.get(jasp.KEY_ENABLED) is not None:
            store.remove(jasp.KEY_ENABLED, anyway=True)
    elif always or store.enabled():
        store.set(jasp.KEY_ENABLED, False, anyway=True)


def left_on(store: jasp.Store) -> bool:
    """On disk although it is not the user's own: a chat start that was interrupted, or an older Full Fat."""
    return store.enabled() and not users_own(record(store)) and record(store) is not None


class LaunchLock:
    """Only one Full Fat at a time switches the setting on and opens JASP: it holds this lock from switch_on to
    switch_off. A second launch (a double-click while JASP is still starting) or a setup leaves the setting and
    JASP alone while another holds it. The lock is the system's own file lock (flock, or msvcrt.locking on
    Windows) on `launch.lock` in Full Fat's own folder, which also holds the pid: the system lets go of it when
    the process ends, however it ends, so a lock of a launch that is gone is never in the way."""

    WINDOWS_BYTE = 1 << 20  # the byte locked on Windows, past the pid, so the pid stays readable

    def __init__(self, path: Path | None = None):
        self.path = path or state.config_dir() / "launch.lock"
        self.fd: int | None = None

    @property
    def held(self) -> bool:
        return self.fd is not None

    def acquire(self) -> bool:
        """Take the lock if nobody holds it. False when another launch holds it; OSError when the lock can't be
        made at all."""
        if self.fd is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):  # the file of a lock just let go can be removed under us: try its successor
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            try:
                if not self._lock(fd):
                    os.close(fd)
                    return False
                if os.name != "nt" and not jasp._same_file(self.path, fd):
                    os.close(fd)
                    continue
                with contextlib.suppress(OSError):
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.ftruncate(fd, 0)
                    os.write(fd, f"{os.getpid()}\n".encode())
            except BaseException:
                os.close(fd)
                raise
            self.fd = fd
            return True
        return False

    def _lock(self, fd: int) -> bool:
        try:
            import fcntl
        except ImportError:
            import msvcrt
            os.lseek(fd, self.WINDOWS_BYTE, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            # a drive without file locks (ENOLCK, EOPNOTSUPP ...): carry on without the lock, as jasp._flock does
            return e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES)
        return True

    def release(self) -> None:
        fd, self.fd = self.fd, None
        if fd is None:
            return
        if os.name == "nt":
            with contextlib.suppress(OSError):
                import msvcrt
                os.lseek(fd, self.WINDOWS_BYTE, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            os.close(fd)
            with contextlib.suppress(OSError):  # another launch may have it open: then it stays
                os.remove(self.path)
            return
        with contextlib.suppress(OSError):
            if jasp._same_file(self.path, fd):
                os.unlink(self.path)
        os.close(fd)

    def __enter__(self) -> "LaunchLock":
        return self

    def __exit__(self, *exc) -> None:
        self.release()
