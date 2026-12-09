"""Find JASP, its version, its settings and its plot folder, on Linux, Windows and macOS.

Everything here comes from JASP's own source (jasp-stats/jasp-desktop, checked at v0.98.0, v0.98.1,
v0.98.8, v0.99.0 and development on 2026-11-22):

- Desktop/main.cpp (v0.98.1 lines 424-440, v0.99.0 lines 284-300): on Windows the Qt organisation and
  application are "JASP" / "JASP", or "JASP-Stats-MSIX" / "JASPDesktop" for the Microsoft Store (MSIX)
  package, and settings use QSettings::IniFormat. On Linux and macOS they are "JASP" / "JASP" with the
  domain "jasp-stats.org" and the native format.
  So the settings are:
    Linux:   $XDG_CONFIG_HOME/JASP/JASP.conf (INI). Flatpak: ~/.var/app/org.jaspstats.JASP/config/JASP/JASP.conf
    Windows: %APPDATA%\\JASP\\JASP.ini (INI). MSIX: %APPDATA%\\JASP-Stats-MSIX\\JASPDesktop.ini, which
             Windows redirects to %LOCALAPPDATA%\\Packages\\<package family>\\LocalCache\\Roaming\\...
    macOS:   the preferences domain org.jasp-stats.JASP (Qt reverses the organisation domain and adds the
             application name), in ~/Library/Preferences/org.jasp-stats.JASP.plist. Edited with `defaults`.
- Desktop/utilities/settings.cpp (v0.98.1 lines 156-158): keys rpcServerEnabled (default false),
  rpcServerIp ("127.0.0.1") and rpcServerPort (48164). Lines 176-200: on Windows, group policy under
  HKLM/HKCU\\Software\\Policies\\JASP wins over the user's file, and the old registry key
  HKCU\\Software\\JASP\\JASP is read only when the INI file lacks the key. Development adds forced.json and
  macOS managed preferences above the user's settings.
- Common/dirs.cpp (v0.98.1 lines 52-104) and QMLComponents/utilities/appdirs.cpp (lines 174-180): plots
  and other results go to <AppLocalDataLocation>/temp/, which is ~/.local/share/JASP/JASP/temp (Flatpak:
  ~/.var/app/org.jaspstats.JASP/data/JASP/JASP/temp), %LOCALAPPDATA%\\JASP\\JASP\\temp (MSIX:
  %LOCALAPPDATA%\\Packages\\<family>\\LocalCache\\Local\\JASP-Stats-MSIX\\JASPDesktop\\temp) and
  ~/Library/Application Support/JASP/JASP/temp.
- Desktop/CMakeLists.txt (v0.99.0 line 103): the Windows program is JASPDesktop.exe.
- Tools/macOS/Info.plist.in: CFBundleExecutable JASP, CFBundleVersion is the full version and
  CFBundleShortVersionString only major.minor.
- Tools/windows/msix/AppxManifest-*.xml.in: package names 45842JASP.JASP (Store), 45842JASP.JASPBeta,
  JASP.STANDALONE and JASP.SIDELOAD.NIGHTLY; application id JASP.
- When rpcServerEnabled is read: only once, at the end of the main window's constructor
  (Desktop/mainwindow.cpp v0.98.0 line 198, v0.98.1 200, v0.98.8 215, v0.99.0 216, development 215:
  `if (rpcServerEnabled() && !_rpcServer->start())`). Nothing starts or stops the server later. JASP writes the
  key only when the user ticks one of its two checkboxes (PrefsAI.qml, PrefsAdvanced.qml `onCheckedChanged`)
  or resets the AI settings (preferencesmodel.cpp `resetAiDefaults`), and its setter returns early when the
  value is unchanged (`SET_PREF_FUNCTION`). QSettings writes back only keys JASP itself changed, so a value
  changed on disk while JASP runs stays. Hence the link: switch on, start JASP, wait until it answers, switch
  off (see link.py). Development also has a session-only `--rpcPort` argument (parsedarguments.cpp), not in
  any release up to 0.99.0.
"""

from __future__ import annotations

import bisect
import contextlib
import errno
import http.client
import ipaddress
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .prompts import parse_version

MIN_VERSION = (0, 98, 0)
DOWNLOAD_URL = "https://jasp-stats.org/download/"
FLATPAK_ID = "org.jaspstats.JASP"
MAC_DOMAIN = "org.jasp-stats.JASP"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 48164
KEY_ENABLED = "rpcServerEnabled"
MSIX_NAMES = ("45842JASP.JASP", "45842JASP.JASPBeta", "JASP.STANDALONE", "JASP.SIDELOAD.NIGHTLY")
WINDOWS_EXES = ("JASPDesktop.exe", "JASP.exe")


def system() -> str:
    """'linux', 'windows' or 'mac'."""
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


def run(cmd: list[str], timeout: float = 20) -> subprocess.CompletedProcess | None:
    """Run a helper program. On macOS and Linux in a session of its own: closing the Terminal sends SIGHUP
    to every program in the window's foreground group, often twice, and a `defaults` that Full Fat runs to
    switch JASP's connection off would die with it."""
    kw = {} if os.name == "nt" else {"start_new_session": True}
    env = None
    if cmd and cmd[0] == "flatpak":  # flatpak translates its labels ("Versie:"), so ask in English
        env = {k: v for k, v in os.environ.items() if k != "LANGUAGE"}
        env["LC_ALL"] = "C"
    try:
        # errors="replace": Windows programs such as tasklist write in the console's code page, which can hold
        # bytes Python's default (the ANSI code page) can't decode
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, env=env,
                              **kw)
    except (OSError, subprocess.SubprocessError):
        return None


# ---------------------------------------------------------------------------- Qt INI files

BOM = "\ufeff"


def _newline(text: str) -> str:
    """The file's main line ending: the commonest one."""
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    if not (crlf or lf or cr):
        return "\n"
    return max((lf, "\n"), (crlf, "\r\n"), (cr, "\r"))[1]


def _split(text: str) -> tuple[str, list[list[str]]]:
    """(BOM or "", [[line, its own ending], ...]). Lines end only at \\n, \\r\\n or \\r: str.splitlines also cuts
    at U+2028, U+0085 and others that can sit inside a value. Every line keeps its own ending."""
    bom = BOM if text.startswith(BOM) else ""
    parts = re.split(r"(\r\n|\n|\r)", text[len(bom):])
    rows = [[parts[i], parts[i + 1] if i + 1 < len(parts) else ""] for i in range(0, len(parts), 2)]
    if rows and rows[-1] == ["", ""]:
        rows.pop()
    return bom, rows


def _join(bom: str, rows: list[list[str]], nl: str) -> str:
    """Put the text back. A line keeps its own ending. One that is followed by another line and has none gets the
    main ending, and a last line without one stays as it is."""
    last = len(rows) - 1
    return bom + "".join(r[0] + (r[1] or (nl if i < last else "")) for i, r in enumerate(rows))


# How Qt reads an INI file (qtbase src/corelib/io/qsettings.cpp, checked on the dev branch and against Qt 6.12's
# QSettings on 2026-12-08): readIniLine, readIniFile, readIniSection, iniUnescapedKey, iniUnescapedStringList,
# stringToVariant. JASP reads its settings with QSettings, so Full Fat reads them the same way:
# - a logical line ends at \n or \r outside double quotes, or at a ";" outside quotes (the rest is a comment);
#   a backslash takes the next character with it, so "\" at the end of a line joins the next line;
# - a line that starts with "[" is a section header, named up to the first "]"; "general" in any case is the
#   General section, and so are the keys above any section;
# - the same key twice: the last one wins;
# - a value has quotes, escapes and ",": a value with an unquoted "," is a list;
# - keys and section names ignore case on Windows only (qsettings_p.h);
# - QVariant::toBool: a text is on unless it is empty, "0" or "false" in any case, and a list is off;
# - QString::fromUtf8 drops a byte order mark (U+FEFF) at the start of a key, a section name or a value.
_SPACE = " \t\n\r"
_SPECIAL = "\n\r\";=\\"
_TRIM = " \t\n\v\f\r"  # QByteArrayView::trimmed
_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", '"': '"', "?": "?",
            "'": "'", "\\": "\\"}
_HEX = "0123456789abcdefABCDEF"
_NOT_TEXT = object()  # a value Qt reads as something other than text (a rectangle, a list ...): off
_UNKNOWN = object()  # Qt's binary form (@Variant, @DateTime), which Full Fat doesn't decode: counted as on


class SettingsNotUnderstood(OSError):
    """A change to JASP's settings file would not read back the way Full Fat meant it, so it was not made."""


def _ini_lines(text: str, pos: int):
    """Qt's logical lines from pos on: (start, end, position of the "=" or -1). Port of readIniLine."""
    n = len(text)
    while True:
        in_quotes, eq = False, -1
        start = pos
        while start < n and text[start] in _SPACE:
            start += 1
        i = start
        while i < n:
            ch = text[i]
            i += 1
            if ch not in _SPECIAL:
                continue
            if ch == "=":
                if not in_quotes and eq == -1:
                    eq = i - 1
            elif ch in "\n\r":
                if i == start + 1:
                    start += 1
                elif not in_quotes:
                    i -= 1
                    break
            elif ch == "\\":
                if i < n:
                    c = text[i]
                    i += 1
                    if i < n and ((c == "\n" and text[i] == "\r") or (c == "\r" and text[i] == "\n")):
                        i += 1
            elif ch == '"':
                in_quotes = not in_quotes
            else:  # ";"
                if i == start + 1:
                    while i < n and text[i] not in "\n\r":
                        i += 1
                    while i < n and text[i] in _SPACE:
                        i += 1
                    start = i
                elif not in_quotes:
                    i -= 1
                    break
        pos = i
        if i <= start:
            return
        yield start, i, eq


def _ini_key(raw: str) -> str:
    """Port of iniUnescapedKey: "\\" is "/", %XX and %UXXXX are characters."""
    raw = raw.removeprefix(BOM)  # QString::fromUtf8
    out, i, n = [], 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\":
            out.append("/")
            i += 1
            continue
        if ch != "%" or i == n - 1:
            out.append(ch)
            i += 1
            continue
        first, digits = i + 1, 2
        if raw[i + 1] == "U":
            first, digits = i + 2, 4
        part = raw[first:first + digits]
        if first + digits > n or not part or any(c not in _HEX for c in part):
            out.append("%")
            i += 1
            continue
        out.append(chr(int(part, 16)))
        i = first + digits
    return "".join(out)


def _chop(s: str, limit: int) -> str:
    while len(s) > limit and s[-1] in " \t":
        s = s[:-1]
    return s


def _ini_value(raw: str):
    """Port of iniUnescapedStringList and stringToVariant: a str, a list of str, None (Qt's @Invalid()),
    _NOT_TEXT or _UNKNOWN."""
    cur, items, in_quotes, quoted = "", None, False, False
    i, n = 0, len(raw)

    def skip(i: int) -> int:
        while i < n and raw[i] in " \t":
            i += 1
        return i

    i = skip(i)
    limit = 0
    cut_short = False  # Qt's "goto end": the trailing spaces are not chopped
    first_chunk = True  # Qt's UTF-8 decoder drops a byte order mark at the start of the first text it decodes
    while i < n:
        c = raw[i]
        if c == "\\":
            i += 1
            if i >= n:
                cut_short = True
                break
            ch = raw[i]
            i += 1
            if ch in _ESCAPES:
                cur += _ESCAPES[ch]
            elif ch == "x" or ch in "01234567":
                base, ok = (16, _HEX) if ch == "x" else (8, "01234567")
                if ch == "x":
                    if i >= n:
                        cut_short = True
                        break
                    if raw[i] not in _HEX:
                        limit = len(cur)
                        continue
                    val = 0
                else:
                    val = int(ch)
                while i < n and raw[i] in ok:
                    val = (val * base + int(raw[i], 16)) & 0xFFFF
                    i += 1
                cur += chr(val)
                if i >= n:
                    cut_short = True
                    break
            elif ch in "\n\r":
                if i < n and raw[i] in "\n\r" and raw[i] != ch:
                    i += 1
            limit = len(cur)
        elif c == '"':
            i += 1
            quoted = True
            in_quotes = not in_quotes
            if not in_quotes:
                i = skip(i)
                limit = len(cur)
        elif c == "," and not in_quotes:
            if not quoted:
                cur = _chop(cur, limit)
            items = [] if items is None else items
            items.append(cur)
            cur, quoted = "", False
            i = skip(i + 1)
            limit = 0
        else:
            j = i + 1
            while j < n and raw[j] not in '\\",':
                j += 1
            chunk = raw[i:j]
            if first_chunk:
                chunk, first_chunk = chunk.removeprefix(BOM), False
            cur += chunk
            i = j
    if not cut_short and not quoted:
        cur = _chop(cur, limit)
    if items is not None:
        items.append(cur)
        if any(s.startswith("@") and not s.startswith("@@") for s in items):
            return _NOT_TEXT  # a list of other things
        return [s[1:] if s.startswith("@@") else s for s in items]
    return _qt_variant(cur)


def _qt_variant(s: str):
    if s.startswith("@"):
        if s.endswith(")"):
            if s.startswith("@ByteArray("):
                return s[11:-1]
            if s.startswith("@String("):
                return s[8:-1]
            if s.startswith(("@Variant(", "@DateTime(")):
                return _UNKNOWN
            for name, count in (("@Rect(", 4), ("@Size(", 2), ("@Point(", 2)):
                if s.startswith(name) and len(s[len(name):-1].split(" ")) == count:
                    return _NOT_TEXT
            if s == "@Invalid()":
                return None
        if s.startswith("@@"):
            return s[1:]
    return s


def qt_bool(value) -> bool:
    """QVariant::toBool for what Full Fat read: on unless empty, "0" or "false" (any case). Anything but text is
    off."""
    return isinstance(value, str) and not (value == "" or value == "0" or value.lower() == "false")


FOLD_CASE = os.name == "nt"  # keys ignore case in Qt's INI files on Windows only


def _same_key(a: str, b: str) -> bool:
    return a.lower() == b.lower() if FOLD_CASE else a == b


def _ini_parse(text: str) -> tuple[list[tuple[str, object, int, int]], list[tuple[int, int, bool]]]:
    """([(full key, value, start, end), ...] in file order, [(start, end, is General), ...] for the headers).
    A General key's full key is its name, and any other section's keys start with "<section>/". start and end are
    the logical line's span: end is before its line break or its ";" comment."""
    entries, headers = [], []
    section = ""
    for start, end, eq in _ini_lines(text, len(BOM) if text.startswith(BOM) else 0):
        line = text[start:end]
        if line.startswith("["):
            close = line.find("]")
            name = line[1:close if close >= 0 else len(line)].strip(_TRIM)
            if name.lower() == "general":
                section = ""
            elif name.lower() == "%general":
                section = name[1:] + "/"
            else:
                section = _ini_key(name) + "/"
            headers.append((start, end, section == ""))
        elif eq >= 0:
            entries.append((section + _ini_key(text[start:eq].strip(_TRIM)), _ini_value(text[eq + 1:end]),
                            start, end))
    return entries, headers


def _ini_find(text: str, key: str) -> list[tuple[str, object, int, int]]:
    return [e for e in _ini_parse(text)[0] if _same_key(e[0], key)]


def _ini_others(text: str, key: str) -> dict:
    """Every other key and the value Qt reads for it (the last one wins)."""
    out = {}
    for k, v, _, _ in _ini_parse(text)[0]:
        if not _same_key(k, key):
            out[k.lower() if FOLD_CASE else k] = v
    return out


def ini_enabled(text: str, key: str) -> bool:
    """Is the key on for JASP? A value in Qt's binary form counts as on: Full Fat then switches it off."""
    found = _ini_find(text, key)
    return bool(found) and (found[-1][1] is _UNKNOWN or qt_bool(found[-1][1]))


def ini_get(text: str, key: str) -> str | None:
    """The value Qt reads for a General key, as text (None when the key is not there). A value that is not text
    (a list, Qt's @Invalid() or binary form) reads as ""."""
    found = _ini_find(text, key)
    if not found:
        return None
    v = found[-1][1]
    return v if isinstance(v, str) else ""


def _row_bounds(text: str, start: int, end: int) -> tuple[int, int, int]:
    """(start of the row holding start, end of the row holding end, end of its line break)."""
    lo = max(text.rfind("\n", 0, start), text.rfind("\r", 0, start)) + 1
    m = re.compile(r"\r\n|\n|\r").search(text, end)
    return lo, (m.start() if m else len(text)), (m.end() if m else len(text))


def _cut(text: str, start: int, end: int) -> str:
    """Take one logical line out: its whole row when nothing else is on it, else only the line (a ";" comment
    after it stays as a comment)."""
    lo, hi, after = _row_bounds(text, start, end)
    if not text[lo:start].strip(" \t") and not text[end:hi].strip(" \t") and \
            not (lo == 0 and text.startswith(BOM, after)):  # a U+FEFF that comes first would count as the file's
        return text[:lo] + text[after:]
    return text[:start] + text[end:]


def _checked(old: str, new: str, key: str, value: str | None) -> str:
    """new, if Qt reads key in it as value (None: not there) and every other key as in old."""
    got = _ini_find(new, key)
    ok = (not got) if value is None else (bool(got) and got[-1][1] == value)
    if ok and _ini_others(new, key) == _ini_others(old, key):
        return new
    raise SettingsNotUnderstood("the file is laid out in a way Full Fat can't change safely, so it left it as "
                                "it was")


def _ini_insert(text: str, key: str, value: str) -> str:
    """Add key=value to the first [General] section in sorted position, as Qt does, else a [General] section at
    the top. Only for a key that is not in the file."""
    nl = _newline(text) if text else os.linesep if os.name == "nt" else "\n"
    bom, rows = _split(text)
    entries, headers = _ini_parse(text)
    general = next((h for h in headers if h[2]), None)
    if general is None:
        head = [["[General]", nl], [f"{key}={value}", nl]]
        if rows:
            head.append(["", nl])
        return _join(bom, head + rows, nl)
    starts, pos = [], len(bom)  # where each row starts in text
    for r in rows:
        starts.append(pos)
        pos += len(r[0]) + len(r[1])

    def row_of(offset: int) -> int:
        return max(bisect.bisect_right(starts, offset) - 1, 0)

    block_end = next((h[0] for h in headers if h[0] > general[0]), len(text))
    first = row_of(general[1]) + 1
    last = row_of(block_end) if block_end < len(text) else len(rows)
    keys = {row_of(s): k for k, _, s, _ in entries if general[1] <= s < block_end}
    insert = last
    while insert > first and not rows[insert - 1][0].strip():
        insert -= 1
    for i in range(first, insert):
        if i in keys and keys[i] > key:
            insert = i
            break
    rows.insert(insert, [f"{key}={value}", nl])
    return _join(bom, rows, nl)


def ini_set(text: str, key: str, value: str) -> str:
    """Set key=value in the General section, keeping everything else exactly as it was. Every line Qt would read
    for the key goes: the last one is changed, the others are taken out. Raises SettingsNotUnderstood when the
    result would not read back as meant."""
    found = _ini_find(text, key)
    if found:
        _, _, start, end = found[-1]
        end = start + len(text[start:end].rstrip(" \t"))
        new = text[:start] + f"{key}={value}" + text[end:]
        for _, _, s, e in reversed(found[:-1]):
            new = _cut(new, s, e)
        return _checked(text, new, key, value)
    try:
        return _checked(text, _ini_insert(text, key, value), key, value)
    except SettingsNotUnderstood:
        # a line of its own at the very top is a General key whatever follows it
        bom = BOM if text.startswith(BOM) else ""
        nl = _newline(text) if text else "\n"
        return _checked(text, bom + f"{key}={value}{nl}" + text[len(bom):], key, value)


def ini_remove(text: str, key: str) -> str:
    """Take out every line Qt would read for the key."""
    found = _ini_find(text, key)
    new = text
    for _, _, start, end in reversed(found):
        new = _cut(new, start, end)
    return _checked(text, new, key, None)


def _read(path: Path) -> str:
    """The file exactly as it is, line endings included. Bytes that aren't UTF-8 come back as they were."""
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


TMP_SUFFIX = ".full-fat-tmp"


_WINDOWS = os.name == "nt"


def _replace(src: Path, dst: Path, tries: int = 20) -> None:
    """os.replace, tried again for a moment on Windows, where it fails while another program (JASP, a virus
    scanner, or Full Fat reading the file in another thread) has the file open."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not _WINDOWS or i == tries - 1:
                raise
            time.sleep(0.1)


def _atomic_write(path: Path, text: str) -> None:
    """Replace the file safely: through a symlink to the real file, keeping its permissions."""
    real = Path(os.path.realpath(path))
    real.parent.mkdir(parents=True, exist_ok=True)
    tmp = real.with_name(f"{real.name}.{os.getpid()}-{threading.get_ident()}{TMP_SUFFIX}")  # one per writer
    try:
        with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:  # bytes that aren't UTF-8 stay
            f.write(text)
        if real.exists():
            shutil.copymode(real, tmp)
        _replace(tmp, real)
    except BaseException:  # a full disk or a locked file: leave nothing behind in JASP's folder
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


# ---------------------------------------------------------------------------- Qt's lock file

# QSettings saves under a QLockFile "<file>.lock": it takes the lock, reads the file again, merges the keys it
# changed and writes the result (qsettings.cpp syncConfFile). Full Fat takes the same lock for its own read,
# change and write, so neither undoes the other. The lock file is made with O_EXCL and holds QLockFile's lines
# (qlockfile.cpp asFileContents): pid, program name, host name, host id, boot id. Full Fat leaves the two ids
# empty, as Qt before 5.10 did; Qt then compares the host name. Like QLockFile (qlockfile_unix.cpp,
# qlockfile_win.cpp, checked on qtbase's dev branch 2026-12-08), a lock is stale when its file is older than
# 30 seconds, or when it is from this computer and its program has ended. On Linux and macOS Full Fat also
# holds flock() on it, and a stale lock is removed only when nobody holds that.
QT_LOCK_STALE = 30.0  # QLockFile's default staleLockTime, which QSettings uses
QT_LOCK_WAIT = 40.0   # Full Fat gives up after this long


class SettingsLocked(OSError):
    """Another program kept JASP's settings locked for longer than a stale lock lasts."""


def _process_name() -> str:
    """The name QLockFile's processNameByPid gives this process."""
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.WinDLL("kernel32").GetModuleFileNameW(None, buf, len(buf))
        name = buf.value[:n].rsplit("\\", 1)[-1]
        return name.rsplit(".", 1)[0] if "." in name else name
    try:
        exe = os.readlink("/proc/self/exe")
    except OSError:
        exe = os.path.realpath(sys.executable)
    return os.path.basename(exe.removesuffix(" (deleted)"))


def _host_name() -> str:
    return os.environ.get("COMPUTERNAME", "") if os.name == "nt" else socket.gethostname()


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _pid_alive(pid: int) -> bool:
    """Is this process still running? Anything unclear counts as running."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: there is no such process
        try:
            code = wintypes.DWORD()
            return not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value == 259  # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _lock_stale(lock: Path) -> os.stat_result | None:
    """The lock file's stat when the lock is stale (see above), else None."""
    try:
        st = os.stat(lock)
        with open(lock, "rb") as f:
            lines = f.read(4096).decode("utf-8", "replace").split("\n")
    except OSError:
        return None
    if abs(time.time() - st.st_mtime) > QT_LOCK_STALE:
        return st
    try:
        pid = int(lines[0])
    except ValueError:
        return None
    host = lines[2] if len(lines) > 2 else ""
    if pid <= 0 or (host and host != _host_name()):
        return None
    boot = lines[4] if len(lines) > 4 else ""
    if boot and _boot_id() and boot != _boot_id():
        return st
    if not _pid_alive(pid):
        return st
    if sys.platform.startswith("linux"):  # Qt: the pid now belongs to another program
        try:
            name = os.path.basename(os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)"))
        except OSError:
            return None
        if name != os.path.basename(lines[1] if len(lines) > 1 else ""):
            return st
    return None


def _same_file(path: Path, fd: int) -> bool:
    try:
        a, b = os.stat(path), os.fstat(fd)
    except OSError:
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _flock(fd: int) -> bool:
    """flock() the lock file. False when someone else holds it; True when held or when the drive can't."""
    try:
        import fcntl
    except ImportError:  # Windows: an open lock file can't be deleted, which does the same
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        return e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES)
    return True


def _remove_stale(lock: Path, st: os.stat_result) -> bool:
    if os.name == "nt":
        try:
            os.remove(lock)  # fails while its owner has it open
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True
    try:
        fd = os.open(lock, os.O_WRONLY)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        now = os.fstat(fd)
        if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino) or not _flock(fd):
            return False  # a new lock since, or its owner is still there
        if _same_file(lock, fd):
            os.unlink(lock)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def _take_lock(lock: Path) -> int | None:
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(lock, flags, 0o666)
    except FileExistsError:
        return None
    except PermissionError:
        if os.path.lexists(lock):  # Windows: a lock file that is being deleted
            return None
        raise
    try:
        if not _flock(fd):
            os.close(fd)
            return None
        data = f"{os.getpid()}\n{_process_name()}\n{_host_name()}\n\n\n".encode("utf-8", "replace")
        while data:
            data = data[os.write(fd, data):]
        if os.name != "nt" and not _same_file(lock, fd):  # removed as stale in between: not ours
            os.close(fd)
            return None
    except BaseException:  # a full disk: leave no lock behind
        mine = os.name == "nt" or _same_file(lock, fd)
        if mine and os.name != "nt":
            with contextlib.suppress(OSError):
                os.unlink(lock)
        os.close(fd)
        if mine and os.name == "nt":
            with contextlib.suppress(OSError):
                os.remove(lock)
        raise
    return fd


def _release_lock(lock: Path, fd: int) -> None:
    if os.name == "nt":
        os.close(fd)
        for _ in range(500):  # as QLockFile::unlock: someone may be reading it for a moment
            try:
                os.remove(lock)
                return
            except FileNotFoundError:
                return
            except OSError:
                time.sleep(0.001)
        return
    try:
        if _same_file(lock, fd):
            os.unlink(lock)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextlib.contextmanager
def qt_lock(path: Path, anyway: bool = False):
    """Hold Qt's lock for an INI settings file (QLockFile "<file>.lock"), waiting while another program holds
    it. The lock sits next to the path as given: QSettings doesn't follow links for it. anyway: when the wait runs
    out, go on without the lock instead of raising SettingsLocked (a switch-off must not be left undone)."""
    lock = Path(os.path.abspath(path) + ".lock")
    deadline = time.monotonic() + QT_LOCK_WAIT
    pause = 0.02
    while True:
        fd = _take_lock(lock)
        if fd is not None:
            break
        st = _lock_stale(lock)
        if st is not None and _remove_stale(lock, st):
            continue
        if time.monotonic() > deadline:
            if anyway:
                yield
                return
            raise SettingsLocked(errno.EBUSY, "another program kept them locked for too long")
        time.sleep(pause)
        pause = min(pause * 2, 0.5)
    try:
        yield
    finally:
        _release_lock(lock, fd)


# ---------------------------------------------------------------------------- settings stores

@dataclass
class Store:
    """One place where JASP keeps its settings."""
    kind: str                 # "ini" or "defaults"
    label: str
    path: Path | None = None  # INI file
    domain: str | None = None  # macOS preferences domain

    def ident(self) -> str:
        return str(self.path) if self.kind == "ini" else f"defaults:{self.domain}"

    def exists(self) -> bool:
        if self.kind == "ini":
            return self.path is not None and self.path.is_file()
        plist = Path.home() / "Library" / "Preferences" / f"{self.domain}.plist"
        return plist.is_file()

    def get(self, key: str) -> str | None:
        try:
            return self.read(key)
        except OSError:
            return None

    def read(self, key: str) -> str | None:
        """The value, or None when the key is not there. Raises OSError when it can't be read."""
        if self.kind == "ini":
            return ini_get(_read(self.path), key) if self.exists() else None
        r = run(["defaults", "read", self.domain, key])
        if r is None or r.returncode < 0:  # not run, or stopped by a signal
            raise OSError(f"defaults read failed: {r.stderr if r else 'not found'}")
        if r.returncode != 0:  # the key (or the whole domain) is not there
            return None
        v = r.stdout.strip()
        return {"1": "true", "0": "false"}.get(v, v)

    def enabled(self) -> bool:
        if self.kind == "ini":
            try:
                return self.exists() and ini_enabled(_read(self.path), KEY_ENABLED)
            except OSError:
                return False
        return qt_bool(self.get(KEY_ENABLED))

    def backup(self, folder: Path) -> Path | None:
        """Copy the whole settings to the backup folder (once: the first copy is the original)."""
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", self.ident()).strip("_")[-120:]
        if self.kind == "ini":
            dest = folder / (name + ".bak")
            if not dest.exists() and self.exists():
                shutil.copy2(self.path, dest)
            return dest if dest.exists() else None
        dest = folder / (name + ".plist")
        if not dest.exists() and self.exists():
            r = run(["defaults", "export", self.domain, str(dest)])
            if r is None or r.returncode != 0:
                return None
        return dest if dest.exists() else None

    def set(self, key: str, value: bool, anyway: bool = False) -> None:
        """anyway: write an INI file also when Qt's lock stays taken (see qt_lock)."""
        if self.kind == "ini":
            self._change(key, "true" if value else "false", anyway)
            return
        r = run(["defaults", "write", self.domain, key, "-bool", "true" if value else "false"])
        if r is None or r.returncode != 0:
            raise OSError(f"defaults write failed: {r.stderr if r else 'not found'}")

    def remove(self, key: str, anyway: bool = False) -> None:
        if self.kind == "ini":
            if self.exists():
                self._change(key, None, anyway)
            return
        r = run(["defaults", "delete", self.domain, key])
        if r is None or r.returncode < 0:  # not run, or stopped by a signal (an absent key is exit code 1)
            raise OSError(f"defaults delete failed: {r.stderr if r else 'not found'}")

    def _change(self, key: str, value: str | None, anyway: bool = False) -> None:
        """Set (value) or take out (None) a key in the INI file under Qt's lock, then read the file again: when
        it doesn't say what was meant, put back what was there and stop."""
        Path(os.path.abspath(self.path)).parent.mkdir(parents=True, exist_ok=True)
        with qt_lock(self.path, anyway):
            existed = self.exists()
            text = _read(self.path) if existed else ""
            new = ini_remove(text, key) if value is None else ini_set(text, key, value)
            if new == text:
                return
            _atomic_write(self.path, new)
            try:
                _checked(text, _read(self.path), key, value)
            except OSError:
                if existed:
                    _atomic_write(self.path, text)
                else:
                    with contextlib.suppress(OSError):
                        os.unlink(os.path.realpath(self.path))
                raise SettingsNotUnderstood("the file did not read back as Full Fat wrote it, so Full Fat put "
                                            "back what was there") from None

    def to_json(self) -> dict:
        return {"kind": self.kind, "label": self.label,
                "path": str(self.path) if self.path else None, "domain": self.domain}

    @staticmethod
    def from_json(d: dict) -> "Store":
        return Store(kind=d["kind"], label=d.get("label", ""),
                     path=Path(d["path"]) if d.get("path") else None, domain=d.get("domain"))


# ---------------------------------------------------------------------------- the JASP install

@dataclass
class Jasp:
    found: bool = False
    flavour: str = "unknown"   # flatpak, linux, msix, msi, zip, mac, custom
    version: str | None = None
    stores: list[Store] = field(default_factory=list)
    plot_dirs: list[Path] = field(default_factory=list)
    open_cmd: list[str] | None = None
    notes: list[str] = field(default_factory=list)

    def version_ok(self) -> bool | None:
        v = parse_version(self.version)
        return None if v is None else v >= MIN_VERSION

    def write_store(self) -> Store | None:
        """The store to switch on: the first one that exists, else the first candidate."""
        for s in self.stores:
            if s.exists():
                return s
        return self.stores[0] if self.stores else None

    def host_port(self) -> tuple[str, int]:
        s = self.write_store()
        host = connect_host(s.get("rpcServerIp") if s else None)
        try:
            port = int((s.get("rpcServerPort") if s else None) or DEFAULT_PORT)
        except ValueError:
            port = DEFAULT_PORT
        return host, port

    def enabled(self) -> bool:
        s = self.write_store()
        return bool(s and s.enabled())  # not exists(): cfprefsd may not have written the plist yet


def connect_host(host: str | None) -> str:
    """The address to connect to for the address JASP listens on: a listen-all address means this computer."""
    h = (host or "").strip().strip("[]").strip()
    if not h or h == "0":
        return DEFAULT_HOST
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return h  # a host name
    if ip.is_unspecified:
        return DEFAULT_HOST if ip.version == 4 else "::1"
    return h


def rpc_url(host: str, port: int) -> str:
    """JASP's connection address as a URL; an IPv6 address goes in brackets."""
    h = connect_host(host)
    return f"http://[{h}]:{port}/rpc" if ":" in h else f"http://{h}:{port}/rpc"


def _xdg(env: dict, name: str, default: Path) -> Path:
    v = env.get(name)
    return Path(v) if v and os.path.isabs(v) else default


def detect_linux(home: Path, env: dict, runner=run, which=shutil.which) -> Jasp:
    j = Jasp()
    r = runner(["flatpak", "info", FLATPAK_ID])
    if r is not None and r.returncode == 0:
        j.found, j.flavour = True, "flatpak"
        m = re.search(r"^\s*Version:\s*(\S+)", r.stdout, re.M)
        j.version = m.group(1) if m else None
        base = home / ".var" / "app" / FLATPAK_ID
        j.stores = [Store("ini", "JASP (Flatpak)", path=base / "config" / "JASP" / "JASP.conf")]
        j.plot_dirs = [base / "data" / "JASP" / "JASP" / "temp"]
        j.open_cmd = ["flatpak", "run", FLATPAK_ID]
        return j
    conf = _xdg(env, "XDG_CONFIG_HOME", home / ".config") / "JASP" / "JASP.conf"
    data = _xdg(env, "XDG_DATA_HOME", home / ".local" / "share") / "JASP" / "JASP"
    exe = which("jasp") or which("JASP")
    if exe or conf.is_file():
        j.found, j.flavour = True, "linux"
        j.stores = [Store("ini", "JASP", path=conf)]
        j.plot_dirs = [data / "temp"]
        j.open_cmd = [exe] if exe else None
    return j


def _winreg():
    import winreg  # noqa: PLC0415 (Windows only)
    return winreg


def _reg_subkeys(reg, root, path: str) -> list[str]:
    try:
        with reg.OpenKey(root, path) as k:
            out, i = [], 0
            while True:
                try:
                    out.append(reg.EnumKey(k, i))
                except OSError:
                    return out
                i += 1
    except OSError:
        return []


def _reg_value(reg, root, path: str, name: str):
    try:
        with reg.OpenKey(root, path) as k:
            return reg.QueryValueEx(k, name)[0]
    except OSError:
        return None


APPMODEL = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL_WOW = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"


def msix_packages(reg) -> list[tuple[str, str, str]]:
    """[(package name, JASP version, family name)] of installed JASP MSIX packages for this user.

    Package full names look like 45842JASP.JASP_0.98.11.0_x64__abcdef1234567; the family name is
    <name>_<publisher id>. The package version is not JASP's version (`msix_jasp_version`), so it is turned
    back into JASP's (`msix_jasp_version`). Packages are listed in MSIX_NAMES order, the newest first.
    """
    out: list = []
    for full in _reg_subkeys(reg, reg.HKEY_CURRENT_USER, APPMODEL):
        m = re.match(r"^([^_]+)_([\d.]+)_[^_]*_[^_]*_([^_]+)$", full)
        if m and m.group(1) in MSIX_NAMES:
            out.append((m.group(1), m.group(2), f"{m.group(1)}_{m.group(3)}", full))
    out.sort(key=lambda t: (MSIX_NAMES.index(t[0]), [-x for x in parse_version(t[1]) or (0,)]))
    out = [(n, msix_jasp_version(n, v), fam) for n, v, fam, full in out]
    return out


def msix_jasp_version(name: str, version: str) -> str:
    """JASP's own version for an MSIX package version.

    JASP's manifests (Tools/windows/msix/AppxManifest-*.xml.in, v0.98.0 to v0.99.0) do not use the plain version.
    The Store package (45842JASP.JASP) puts a literal 1 before the patch: 0.98.0 is 0.98.10.0. In v0.98.8 the
    CMake setting JASP_VERSION_MSIX_PATCH_POSTFIX "5" is appended to the patch (Store 0.98.185.0, standalone
    0.98.85.0). From v0.99.0 the postfix defaults to 0 and is folded in arithmetically, so the patch is not
    guessed at there. Only the postfix of 0.98 and older is stripped, and only from a patch of two or more digits.
    A version that does not fit the shape is returned as it is.
    """
    v = parse_version(version)
    if not v or len(v) < 3:
        return version
    major, minor, patch = v[:3]
    p = str(patch)
    if name == "45842JASP.JASP":
        if not p.startswith("1") or len(p) < 2:
            return version
        p = p[1:]
    if (major, minor) <= (0, 98) and len(p) > 1:
        p = p[:-1]
    return f"{major}.{minor}.{p}"


def msi_installs(reg) -> list[tuple[str, str | None]]:
    """[(version, install folder)] from the uninstall entries whose name starts with JASP."""
    out = []
    for root in (reg.HKEY_LOCAL_MACHINE, reg.HKEY_CURRENT_USER):
        for base in (UNINSTALL, UNINSTALL_WOW):
            for sub in _reg_subkeys(reg, root, base):
                p = base + "\\" + sub
                name = _reg_value(reg, root, p, "DisplayName")
                if isinstance(name, str) and re.match(r"^JASP\b", name.strip()):
                    ver = _reg_value(reg, root, p, "DisplayVersion")
                    loc = _reg_value(reg, root, p, "InstallLocation")
                    if ver:
                        out.append((str(ver), str(loc) if loc else None))
    out.sort(key=lambda t: parse_version(t[0]) or (0,), reverse=True)
    return out


def windows_policy(reg) -> str | None:
    """The value an administrator forces for rpcServerEnabled, if any (settings.cpp v0.98.1 lines 179-189)."""
    for root in (reg.HKEY_LOCAL_MACHINE, reg.HKEY_CURRENT_USER):
        v = _reg_value(reg, root, r"Software\Policies\JASP", KEY_ENABLED)
        if v is not None:
            return str(v).lower()
    return None


def detect_windows(env: dict, reg=None, home: Path | None = None) -> Jasp:
    reg = reg or _winreg()
    home = home or Path.home()
    appdata = Path(env.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
    j = Jasp()
    pkgs = msix_packages(reg)
    msis = msi_installs(reg)
    if pkgs:
        name, ver, family = pkgs[0]
        j.found, j.flavour, j.version = True, "msix", ver
        cache = local / "Packages" / family / "LocalCache"
        j.stores = [
            Store("ini", "JASP (Microsoft Store)", path=cache / "Roaming" / "JASP-Stats-MSIX" / "JASPDesktop.ini"),
            Store("ini", "JASP (Microsoft Store, unredirected)", path=appdata / "JASP-Stats-MSIX" / "JASPDesktop.ini"),
        ]
        j.plot_dirs = [cache / "Local" / "JASP-Stats-MSIX" / "JASPDesktop" / "temp",
                       local / "JASP-Stats-MSIX" / "JASPDesktop" / "temp"]
        j.open_cmd = ["explorer.exe", f"shell:AppsFolder\\{family}!JASP"]
    if msis:
        ver, loc = msis[0]
        exe = next((Path(loc) / n for n in WINDOWS_EXES if loc and (Path(loc) / n).is_file()), None)
        newer = not j.found or (parse_version(ver) or (0,)) > (parse_version(j.version) or (0,))
        # The setting must be switched on in the settings of the JASP Full Fat opens, and only there (link.py).
        # So a newer installed (MSI) JASP wins over a Store one only when Full Fat can open it. Its settings are
        # used even before they exist: they are the ones it reads when it starts.
        if newer and (exe or not j.found):
            # The installed (MSI) JASP uses %APPDATA%\JASP\JASP.ini
            j.found, j.flavour, j.version = True, "msi", ver
            j.stores = [Store("ini", "JASP", path=appdata / "JASP" / "JASP.ini")]
            j.plot_dirs = [local / "JASP" / "JASP" / "temp"] + j.plot_dirs
            j.open_cmd = [str(exe)] if exe else None
    if not j.found and (appdata / "JASP" / "JASP.ini").is_file():
        # A ZIP copy, or one we can't see in the registry.
        j.found, j.flavour = True, "zip"
        j.stores = [Store("ini", "JASP", path=appdata / "JASP" / "JASP.ini")]
        j.plot_dirs = [local / "JASP" / "JASP" / "temp"]
    if j.found:
        pol = windows_policy(reg)
        if pol is not None and pol not in ("true", "1"):
            j.notes.append("Your organisation's Windows settings keep the JASP connection switched off. "
                           "Ask whoever manages this computer to allow it.")
    return j


def mac_app_paths(home: Path) -> list[Path]:
    return [Path("/Applications/JASP.app"), home / "Applications" / "JASP.app"]


def mac_bundle_version(app: Path) -> str | None:
    try:
        with open(app / "Contents" / "Info.plist", "rb") as f:
            info = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    return str(info.get("CFBundleVersion") or info.get("CFBundleShortVersionString") or "") or None


def detect_mac(home: Path) -> Jasp:
    j = Jasp()
    app = next((p for p in mac_app_paths(home) if p.is_dir()), None)
    if app is None:
        # Spotlight finds it anywhere else
        r = run(["mdfind", "kMDItemCFBundleIdentifier == 'org.jaspstats.jasp'"])
        hits = [Path(x) for x in (r.stdout.splitlines() if r and r.returncode == 0 else []) if x.endswith(".app")]
        app = hits[0] if hits else None
    prefs = home / "Library" / "Preferences" / f"{MAC_DOMAIN}.plist"
    if app or prefs.is_file():
        j.found, j.flavour = True, "mac"
        j.version = mac_bundle_version(app) if app else None
        j.stores = [Store("defaults", "JASP", domain=MAC_DOMAIN)]
        j.plot_dirs = [home / "Library" / "Application Support" / "JASP" / "JASP" / "temp"]
        j.open_cmd = ["open", str(app)] if app else ["open", "-a", "JASP"]
    return j


def detect(settings_file: str | None = None, version: str | None = None) -> Jasp:
    """Find JASP on this computer. settings_file points at a stand-in INI file (for tests and CI)."""
    home = Path.home()
    if settings_file:
        p = Path(settings_file).expanduser()
        j = Jasp(found=True, flavour="custom", stores=[Store("ini", "JASP", path=p)],
                 plot_dirs=[p.parent / "temp"])
        osj = _detect_os(home)
        j.open_cmd = osj.open_cmd
        j.version = version or osj.version
        return j
    j = _detect_os(home)
    if version:
        j.version = version
    return j


def _detect_os(home: Path) -> Jasp:
    s = system()
    if s == "windows":
        return detect_windows(dict(os.environ), home=home)
    if s == "mac":
        return detect_mac(home)
    return detect_linux(home, dict(os.environ))


# ---------------------------------------------------------------------------- running and reachable

def parse_tasklist(csv_text: str) -> bool:
    names = {n.lower() for n in WINDOWS_EXES}
    for line in csv_text.splitlines():
        first = line.split(",")[0].strip().strip('"').lower()
        if first in names:
            return True
    return False


PROC = Path("/proc")  # tests point this at a made-up folder
SESSION_MARK = b"APPCHECK_SESSION="


def _session_jasp(pid_dir: Path) -> bool:
    """Is this JASP a hidden test session's, not the user's?

    A JASP testing tool (app-check) starts its own JASP on an invisible desktop,
    with its own settings, and every process of such a session has APPCHECK_SESSION in its environment. The
    user cannot see or close that JASP, so Full Fat must not take it for the user's open JASP.
    An environment that cannot be read counts as the user's JASP (False), as before this check: Full Fat then
    at worst waits for a JASP to close, and never opens a second JASP over one the user has open.
    """
    try:
        env = (pid_dir / "environ").read_bytes()
    except OSError:
        return False
    return any(v.startswith(SESSION_MARK) for v in env.split(b"\0"))


def _dead(pid_dir: Path) -> bool:
    """Has this process exited but not been collected yet (a zombie, state Z, or X)? It is not open any more.

    The state is the first field after the last ")" of /proc/<pid>/stat, because the name inside can hold ")".
    A process whose main thread has ended shows Z too while its other threads still run, so Z or X only counts
    as dead when /proc/<pid>/status says it has one thread at most. Anything unreadable counts as alive, so a
    live JASP is never missed.
    """
    try:
        rest = (pid_dir / "stat").read_text().rsplit(")", 1)[1].split()
        if not rest or rest[0] not in ("Z", "X"):
            return False
        for line in (pid_dir / "status").read_text().splitlines():
            if line.startswith("Threads:"):
                return int(line.split()[1]) <= 1
    except (OSError, IndexError, ValueError):
        pass
    return False


def running() -> bool:
    """Is JASP open? A JASP of a hidden test session (APPCHECK_SESSION, Linux only) does not count."""
    s = system()
    if s == "windows":
        r = run(["tasklist", "/FO", "CSV", "/NH"])
        return bool(r and parse_tasklist(r.stdout))
    if s == "mac":
        r = run(["pgrep", "-x", "JASP"])
        return bool(r and r.returncode == 0)
    try:
        for d in PROC.iterdir():
            if d.name.isdigit():
                try:
                    if (d / "comm").read_text().strip() in ("JASP", "jasp") and not _dead(d) and not _session_jasp(d):
                        return True
                except OSError:
                    continue
    except OSError:
        r = run(["pgrep", "-x", "JASP"])
        return bool(r and r.returncode == 0)
    return False


BUSY = -32000  # JASP's "Procedure call already in flight"


def ping(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 3) -> bool:
    """Does JASP answer on its connection? (JSON-RPC ping, as jasp-mcp does.) A result counts, and so does
    JASP's busy error, but not another program's JSON-RPC error. A busy JASP answers every call with -32000
    "Procedure call already in flight" while an analysis runs (jasprpcdispatcher.cpp v0.99.0 line 552), and it
    still has its connection."""
    host = connect_host(host)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError:
        return False
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}).encode()
    req = urllib.request.Request(rpc_url(host, port), data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except (OSError, ValueError, http.client.HTTPException):
        return False
    if not isinstance(data, dict) or data.get("id") != 1:
        return False
    error = data.get("error")
    return "result" in data or (isinstance(error, dict) and error.get("code") == BUSY)


def open_jasp(j: Jasp) -> bool:
    if not j.open_cmd:
        return False
    try:
        kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        subprocess.Popen(j.open_cmd, **kw)
        return True
    except OSError:
        return False
