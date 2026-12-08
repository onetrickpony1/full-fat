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

import contextlib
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


def _is_general(line: str) -> bool:
    s = line.strip()
    return s.startswith("[") and s.endswith("]") and s[1:-1].strip().lower() == "general"


def _general_bounds(lines: list[str]) -> tuple[int, int] | None:
    """(header index, end index) of the [General] section, or None. Matched the way Qt does: the name
    ignores case and spaces inside the brackets."""
    start = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if start is not None:
                return start, i
            if _is_general(s):
                start = i
    return (start, len(lines)) if start is not None else None


def ini_get(text: str, key: str) -> str | None:
    lines = [r[0] for r in _split(text)[1]]
    b = _general_bounds(lines)
    # Qt writes top-level keys under [General]; keys before any section count too.
    ranges = []
    first_section = next((i for i, ln in enumerate(lines) if ln.strip().startswith("[")), len(lines))
    ranges.append((0, first_section))
    if b:
        ranges.append((b[0] + 1, b[1]))
    for lo, hi in ranges:
        for line in lines[lo:hi]:
            k, sep, v = line.partition("=")
            if sep and k.strip() == key:
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] == '"':
                    v = v[1:-1]
                return v
    return None


def ini_set(text: str, key: str, value: str) -> str:
    """Set key=value in the [General] section, keeping everything else exactly as it was."""
    nl = _newline(text) if text else os.linesep if os.name == "nt" else "\n"
    bom, rows = _split(text)
    lines = [r[0] for r in rows]
    b = _general_bounds(lines)
    if b:
        for i in range(b[0] + 1, b[1]):
            k, sep, _ = lines[i].partition("=")
            if sep and k.strip() == key:
                rows[i][0] = f"{key}={value}"
                return _join(bom, rows, nl)
        # insert in sorted position among the keys, as Qt does, else at the end of the section
        insert = b[1]
        while insert > b[0] + 1 and not lines[insert - 1].strip():
            insert -= 1
        for i in range(b[0] + 1, insert):
            k, sep, _ = lines[i].partition("=")
            if sep and k.strip() > key:
                insert = i
                break
        rows.insert(insert, [f"{key}={value}", nl])
        return _join(bom, rows, nl)
    head = [["[General]", nl], [f"{key}={value}", nl]]
    if rows:
        head.append(["", nl])
    return _join(bom, head + rows, nl)


def ini_remove(text: str, key: str) -> str:
    nl = _newline(text)
    bom, rows = _split(text)
    lines = [r[0] for r in rows]
    b = _general_bounds(lines)
    if not b:
        return text
    keep = [r for i, r in enumerate(rows)
            if not (b[0] < i < b[1] and r[0].partition("=")[1] and r[0].partition("=")[0].strip() == key)]
    return _join(bom, keep, nl)


def _read(path: Path) -> str:
    """The file exactly as it is, line endings included. Bytes that aren't UTF-8 come back as they were."""
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


TMP_SUFFIX = ".full-fat-tmp"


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
        os.replace(tmp, real)
    except BaseException:  # a full disk or a locked file: leave nothing behind in JASP's folder
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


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
        if self.kind == "ini":
            try:
                return ini_get(_read(self.path), key)
            except OSError:
                return None
        r = run(["defaults", "read", self.domain, key])
        if r is None or r.returncode != 0:
            return None
        v = r.stdout.strip()
        return {"1": "true", "0": "false"}.get(v, v)

    def enabled(self) -> bool:
        return (self.get(KEY_ENABLED) or "").lower() in ("true", "1")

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

    def set(self, key: str, value: bool) -> None:
        if self.kind == "ini":
            text = _read(self.path) if self.exists() else ""
            _atomic_write(self.path, ini_set(text, key, "true" if value else "false"))
            return
        r = run(["defaults", "write", self.domain, key, "-bool", "true" if value else "false"])
        if r is None or r.returncode != 0:
            raise OSError(f"defaults write failed: {r.stderr if r else 'not found'}")

    def remove(self, key: str) -> None:
        if self.kind == "ini":
            if self.exists():
                _atomic_write(self.path, ini_remove(_read(self.path), key))
            return
        r = run(["defaults", "delete", self.domain, key])
        if r is None or r.returncode < 0:  # not run, or stopped by a signal (an absent key is exit code 1)
            raise OSError(f"defaults delete failed: {r.stderr if r else 'not found'}")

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
    back into JASP's (`msix_version`). Packages are listed in MSIX_NAMES order, the newest first.
    """
    out: list = []
    for full in _reg_subkeys(reg, reg.HKEY_CURRENT_USER, APPMODEL):
        m = re.match(r"^([^_]+)_([\d.]+)_[^_]*_[^_]*_([^_]+)$", full)
        if m and m.group(1) in MSIX_NAMES:
            out.append((m.group(1), m.group(2), f"{m.group(1)}_{m.group(3)}", full))
    out.sort(key=lambda t: (MSIX_NAMES.index(t[0]), [-x for x in parse_version(t[1]) or (0,)]))
    out = [(n, msix_version(reg, full, n, v), fam) for n, v, fam, full in out]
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


def pe_file_version(path: Path) -> str | None:
    """The file version in a Windows program's version resource (VS_FIXEDFILEINFO), or None.

    Reads only the headers and the resource section. No dependencies.
    """
    import struct
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
            if head[:2] != b"MZ":
                return None
            pe = struct.unpack_from("<I", head, 0x3C)[0]
            f.seek(pe)
            nt = f.read(24)
            if nt[:4] != b"PE\0\0":
                return None
            nsec, = struct.unpack_from("<H", nt, 6)
            optsize, = struct.unpack_from("<H", nt, 20)
            opt = f.read(optsize)
            magic, = struct.unpack_from("<H", opt, 0)
            dd = 96 if magic == 0x10B else 112
            if len(opt) < dd + 8 * 3:
                return None
            rva, size = struct.unpack_from("<II", opt, dd + 8 * 2)
            if not rva:
                return None
            secs = [struct.unpack_from("<8sIIII", f.read(40)) for _ in range(nsec)]

            def to_off(r):
                for _n, vsize, va, rsize, raw in secs:
                    if va <= r < va + max(vsize, rsize):
                        return raw + r - va
                return None

            base = to_off(rva)
            if base is None:
                return None
            f.seek(base)
            blob = f.read(min(max(size, 0), 16 * 1024 * 1024) or 1024 * 1024)

            def entries(off):
                nnamed, nid = struct.unpack_from("<HH", blob, off + 12)
                return [struct.unpack_from("<II", blob, off + 16 + 8 * i) for i in range(nnamed + nid)]

            node = None
            for ident, target in entries(0):
                if ident == 16 and target & 0x80000000:      # RT_VERSION
                    node = target & 0x7FFFFFFF
            for _ in range(2):                              # name level, then language level
                if node is None:
                    return None
                sub = entries(node)
                if not sub:
                    return None
                target = sub[0][1]
                node = target & 0x7FFFFFFF
            data_rva, dsize = struct.unpack_from("<II", blob, node)
            off = to_off(data_rva)
            if off is None:
                return None
            f.seek(off)
            data = f.read(min(dsize, 65536))
            i = data.find(b"\xbd\x04\xef\xfe")
            if i < 0 or len(data) < i + 16:
                return None
            ms, ls = struct.unpack_from("<II", data, i + 8)
            return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except (OSError, struct.error, IndexError):
        return None


def msix_version(reg, full: str, name: str, version: str) -> str:
    """JASP's version for an installed package: JASPDesktop.exe's own version when it can be read and fits the
    package's major and minor, else the one worked out from the package version (`msix_jasp_version`)."""
    guess = msix_jasp_version(name, version)
    folder = _reg_value(reg, reg.HKEY_CURRENT_USER, APPMODEL + "\\" + full, "PackageRootFolder")
    if isinstance(folder, str) and folder:
        exe = pe_file_version(Path(folder) / "JASPDesktop.exe")
        a, b = parse_version(exe), parse_version(guess)
        if a and b and a[:2] == b[:2] and a[2] < 65535:
            return exe
    return guess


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


def wait_closed(poll: float = 2.0, timeout: float | None = None, is_running=running) -> bool:
    start = time.monotonic()
    while is_running():
        if timeout is not None and time.monotonic() - start > timeout:
            return False
        time.sleep(poll)
    return True
