"""Full Fat's own settings folder: remembered answers and backups of JASP's settings."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def config_dir() -> Path:
    env = os.environ.get("FULL_FAT_CONFIG")
    if env:
        return Path(env)
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "full-fat"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "full-fat"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config") / "full-fat"


def backup_dir() -> Path:
    return config_dir() / "jasp-settings-backup"


def state_file() -> Path:
    return config_dir() / "state.json"


def load() -> dict:
    try:
        data = json.loads(state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class RecordsError(OSError):
    """Full Fat could not save its own records, so the message can say where (a full disk has no file name)."""


def save(data: dict) -> None:
    try:
        _save(data)
    except RecordsError:
        raise
    except OSError as e:
        raise RecordsError(e.errno, e.strerror or str(e), e.filename) from e


def _save(data: dict) -> None:
    p = state_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _locked(p.with_name(p.name + ".lock")):  # two Full Fats at once (a launch and a setup) keep both changes
        old = load()
        old.update(data)  # keep fields this version doesn't know about
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".", suffix=".tmp")  # one per writer
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(old, indent=2) + "\n")
            os.replace(tmp, p)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise


@contextlib.contextmanager
def _locked(path: Path, wait: float = 10.0):
    """Hold the system's file lock on path (flock, or msvcrt.locking on Windows) while the block runs. A drive
    without file locks, or a lock still taken after wait seconds, doesn't stop the save."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    locked = False
    try:
        try:
            import fcntl
        except ImportError:
            fcntl = None
        deadline = time.monotonic() + wait
        while not locked:
            try:
                if fcntl:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                locked = True
            except OSError as e:
                busy = fcntl is None or e.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES)
                if not busy or time.monotonic() > deadline:
                    break
                time.sleep(0.01)
        yield
    finally:
        if locked and not fcntl:
            with contextlib.suppress(OSError):
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)  # closing lets go of a flock


def default_workspace() -> Path:
    return Path.home() / "Full Fat"
