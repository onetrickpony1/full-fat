"""Copies of JASP's plot images in the chat folder, so the browser can show them.

JASP writes each plot as a PNG file below its temp folder (jasp.Jasp.plot_dirs). In a Claude chat that is also
open at claude.ai/code, the browser opens only files inside the folder the chat runs in: a link to JASP's own
file shows "Couldn't load this file", and a link inside the folder that points elsewhere (a symlink) does nothing
(checked with Claude Code 2.1.330 on 2026-11-23). So while such a chat runs, Full Fat copies every PNG below
JASP's temp folder to plots/ in the chat folder, at the same path below it: <temp>/a/b.png becomes plots/a/b.png.
The assistant's instructions (templates/environment.md) say to link to the copy.

Only Full Fat copies; the chat itself still can't write files. Never a symlink, never over a file Full Fat did
not copy. plots/.full-fat-plots.json lists the copies with their hashes, so `full-fat uninstall` deletes only
those that are unchanged, as with the other files Full Fat writes. A new chat never deletes them: an earlier or
still running chat may link to them. A copy that went missing is made again.

Two chats can run at once in the same folder, each with its own Copier. So the index is read again before
each change, and each Copier writes back only its own changes, under a lock file next to the index: neither
drops the other's entries. A failed index write is tried again on the next sync; the copies made stay.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path

FOLDER = "plots"
INDEX = ".full-fat-plots.json"
MAX_BYTES = 50 * 1024 * 1024  # a plot is far smaller; anything bigger is not copied
LOCK = INDEX + ".lock"
LOCK_WAIT = 2.0  # seconds to wait for another chat's index write
LOCK_STALE = 30.0  # seconds: a lock this old was left by a chat that stopped while writing
LOCK_CLEARS = 2  # stale locks one _lock call may clear before it gives up like for a held lock
SAVE_TRIES = 3  # index writes that fail in a row before the copier reports a problem
SAVE_PROBLEM = ("Full Fat could not update its list of the plot pictures it copied into the plots folder "
                "of the chat folder. The pictures are there, but full-fat uninstall may leave some of them "
                "behind. Check that the disk is not full and that nothing else uses that folder.")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_new(path: Path, data: bytes) -> None:
    """Write data to a new file at path: never through a link, never into a file that is already there. A
    regular file left at path (an interrupted copy) is replaced; a link there is refused (OSError)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    if path.is_symlink():
        raise OSError(f"{path} is a link")
    if path.exists():
        if not path.is_file():
            raise OSError(f"{path} is not a file")
        path.unlink()
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


class Copier:
    def __init__(self, sources: list[Path], folder: Path):
        self.sources = [Path(s) for s in sources]
        self.folder = Path(folder)
        self.dest = self.folder / FOLDER
        self.seen: dict[Path, tuple[int, int]] = {}
        self.index = self._load()
        self.changes: dict[str, str | None] = {}  # this copier's index changes not saved yet (None: removed)
        self.failed = 0  # index writes that failed in a row
        self.problem: str | None = None  # set once when the index keeps failing to save

    def _refresh(self, strict: bool = False) -> None:
        """The index as it is on disk now (another chat may have changed it), with this copier's changes. An
        index that can't be read just now (on Windows a read can meet another chat's os.replace) keeps the
        last one read, or with strict raises OSError, so a save never drops other chats' entries."""
        disk = self._read()
        if disk is None:
            if strict:
                raise OSError("the plot list can't be read just now")
            disk = dict(self.index)
        for rel, sha in list(self.changes.items()):
            if rel in disk and disk[rel] != sha and self._matches(rel, disk[rel]):
                del self.changes[rel]  # another chat copied this plot since: its entry is the newer one
                continue
            if sha is None:
                disk.pop(rel, None)
            else:
                disk[rel] = sha
        self.index = disk

    def _matches(self, rel: str, sha: str) -> bool:
        p = self.dest / rel
        try:
            return not p.is_symlink() and p.is_file() and _sha(p.read_bytes()) == sha
        except OSError:
            return False

    def _read(self) -> dict[str, str] | None:
        """The index on disk: {} when there is none or it is not a list of copies, None when it can't be read."""
        try:
            data = json.loads((self.dest / INDEX).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        except ValueError:
            return {}
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} \
            if isinstance(data, dict) else {}

    def _load(self) -> dict[str, str]:
        return self._read() or {}

    def _lock(self) -> str:
        """Take the index lock: a new file, never through a link, holding a token only this copier knows.
        Returns the token. Raises OSError when another chat holds the lock."""
        lock = self.dest / LOCK
        token = f"{os.getpid()} {secrets.token_hex(8)}"
        end = time.monotonic() + LOCK_WAIT
        clears = 0
        while True:
            try:
                fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(token)
                return token
            except FileExistsError:
                if time.monotonic() > end:
                    raise
                if clears < LOCK_CLEARS and self._clear_stale(lock):
                    clears += 1  # bounded: where a rename makes a new file, a cleared lock can come back
                    continue
                time.sleep(0.02)

    @staticmethod
    def _clear_stale(path: Path) -> bool:
        """Delete path when it is a file left by a chat that stopped while writing (older than LOCK_STALE).
        The file is first renamed to a name of its own, so two chats can't both clear it; if what was renamed
        is not the stale file that was checked (another chat took the lock in between), it is put back. The
        check compares the file number, the time and the content: a new lock can get the file number of the
        stale one just deleted (normal on ext4 and tmpfs), but its token differs."""
        try:
            st, data = Copier._look(path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if time.time() - st.st_mtime <= LOCK_STALE:
            return False
        aside = path.with_name(f"{path.name}.{secrets.token_hex(8)}.stale")
        try:
            os.rename(path, aside)
        except FileNotFoundError:
            return True  # another chat cleared it
        except OSError:
            return False
        try:
            try:
                now, now_data = Copier._look(aside)
                same = (now.st_ino, now.st_mtime_ns, now_data) == (st.st_ino, st.st_mtime_ns, data)
            except OSError:
                same = False
            if not same:
                try:
                    os.link(aside, path)  # someone's live lock: put it back unless a new one is there
                except FileExistsError:
                    pass
                except OSError:  # no hard links on this drive (FAT, exFAT, some network shares)
                    if not path.exists() and not path.is_symlink():
                        os.rename(aside, path)
                        return True
            aside.unlink()
        except OSError:
            pass
        return True

    @staticmethod
    def _look(path: Path) -> tuple[os.stat_result, bytes]:
        """The state and the start of a lock or list file, never through a link. OSError when it is a link,
        not a file, or gone (FileNotFoundError)."""
        st = path.lstat()
        if path.is_symlink() or not path.is_file():
            raise OSError(f"{path} is not a file")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as f:
            return st, f.read(4096)

    def _unlock(self, token: str) -> None:
        lock = self.dest / LOCK
        try:
            if not lock.is_symlink() and lock.read_text(encoding="utf-8") == token:
                lock.unlink()
        except OSError:
            pass

    def _save(self, drop_empty: bool = False) -> None:
        """Write this copier's changes into the index on disk, keeping the entries other chats wrote. With
        drop_empty, an index left empty is deleted."""
        token = self._lock()
        try:
            self._refresh(strict=True)
            if drop_empty and not self.index:
                try:
                    (self.dest / INDEX).unlink()
                except FileNotFoundError:
                    pass
            else:
                tmp = self.dest / (INDEX + ".tmp")
                _write_new(tmp, (json.dumps(self.index, indent=1, sort_keys=True) + "\n").encode("utf-8"))
                os.replace(tmp, self.dest / INDEX)
            self.changes.clear()
        finally:
            self._unlock(token)

    def _try_save(self) -> None:
        """Save the index; on failure keep the changes for the next sync, and report it once if it keeps
        failing."""
        try:
            self._save()
            self.failed = 0
        except OSError:
            self.failed += 1
            if self.failed >= SAVE_TRIES and self.problem is None:
                self.problem = SAVE_PROBLEM

    def _safe_dest(self) -> bool:
        """plots/ is a real folder inside the chat folder (made if missing), not a link to somewhere else."""
        if self.dest.is_symlink() or not self.folder.is_dir():
            return False
        self.dest.mkdir(exist_ok=True)
        return self.dest.is_dir() and _inside(self.dest, self.folder)

    def sync(self) -> list[str]:
        """Copy new and changed plots. Returns the paths copied (relative to plots/, with /)."""
        copied: list[str] = []
        self._refresh()  # another chat may have copied plots since: those are Full Fat's too
        for root in self.sources:
            if not root.is_dir():
                continue
            try:
                found = list(root.rglob("*.png"))
            except OSError:
                continue
            for src in found:
                try:
                    if src.is_symlink() or not src.is_file():
                        continue
                    st = src.stat()
                    key = (st.st_mtime_ns, st.st_size)
                    rel = src.relative_to(root).as_posix()
                    if st.st_size > MAX_BYTES or (self.seen.get(src) == key and (self.dest / rel).is_file()):
                        continue  # too big, or copied already and the copy is still there
                    self.seen[src] = key
                    if self._copy(src, rel):
                        copied.append(rel)
                except (OSError, ValueError):
                    continue
        if self.changes and self._safe_dest_quiet():
            self._try_save()
        return copied

    def _safe_dest_quiet(self) -> bool:
        try:
            return self._safe_dest()
        except OSError:
            return False

    def _copy(self, src: Path, rel: str) -> bool:
        if not self._safe_dest():
            return False
        out = self.dest / rel
        if out.is_symlink() or (out.exists() and not self._ours(rel)):
            return False  # never replace a link or a file Full Fat did not copy
        if not _inside(out.parent, self.dest):  # before making folders: a linked subfolder leads elsewhere
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        if not _inside(out.parent, self.dest):
            return False
        data = src.read_bytes()
        if not data.startswith(b"\x89PNG"):
            return False
        tmp = out.with_name(out.name + ".full-fat-tmp")
        _write_new(tmp, data)
        os.replace(tmp, out)
        self.index[rel] = self.changes[rel] = _sha(data)
        return True

    def _ours(self, rel: str) -> bool:
        p = self.dest / rel
        try:
            return rel in self.index and p.is_file() and _sha(p.read_bytes()) == self.index[rel]
        except OSError:
            return False

    def remove_copies(self) -> int:
        """For uninstall: delete the copies that nobody changed, then the folders that are left empty (plots/
        itself too). Returns how many files were deleted."""
        if self.dest.is_symlink() or not self.dest.is_dir():
            return 0
        gone = 0
        for rel in list(self.index):
            p = self.dest / rel
            if self._ours(rel) and _inside(p, self.dest):
                try:
                    p.unlink()
                    gone += 1
                except OSError:
                    continue
            if not p.exists():
                del self.index[rel]
                self.changes[rel] = None
        try:
            self._save(drop_empty=True)
        except OSError:
            pass  # another chat holds the list: uninstall goes on
        for name in (LOCK, INDEX + ".tmp"):  # left by a chat that stopped while writing the list
            self._clear_stale(self.dest / name)
        for p in leftovers(self.dest):  # set aside while clearing a stale lock, by a chat that then stopped
            if p.name.endswith(".stale"):
                try:
                    p.unlink()
                except OSError:
                    pass
        for d in sorted((x for x in self.dest.rglob("*") if x.is_dir() and not x.is_symlink()),
                        key=lambda x: len(x.parts), reverse=True) + [self.dest]:
            try:
                d.rmdir()  # only when empty
            except OSError:
                pass
        return gone


def copies(folder: Path) -> list[Path]:
    """The unchanged copies Full Fat made in folder, and its list of them."""
    c = Copier([], folder)
    if c.dest.is_symlink() or not c.dest.is_dir():
        return []
    if not (c.dest / INDEX).is_file():
        return leftovers(c.dest)  # a chat stopped while writing the first list
    return [c.dest / rel for rel in c.index if c._ours(rel)] + [c.dest / INDEX] + leftovers(c.dest)


def leftovers(dest: Path) -> list[Path]:
    """Files a chat that stopped while writing the list left behind, once they are older than LOCK_STALE: the
    lock, the half-written list, and a stale lock set aside (<lock>.<random>.stale) while it was cleared."""
    out = []
    try:
        aside = sorted(dest.glob(LOCK + ".*.stale"))
    except OSError:
        aside = []
    for p in [dest / LOCK, dest / (INDEX + ".tmp")] + aside:
        try:
            if not p.is_symlink() and p.is_file() and time.time() - p.lstat().st_mtime > LOCK_STALE:
                out.append(p)
        except OSError:
            continue
    return out


def clear(folder: Path) -> int:
    """For uninstall: delete the plot copies Full Fat made in folder."""
    return Copier([], folder).remove_copies()
