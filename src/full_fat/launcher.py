"""The "Full Fat" icon on the Desktop.

- macOS: "Full Fat.command", a shell script that Terminal opens on double-click. Full Fat writes it
  itself, so it has no quarantine flag (only files that browsers and similar apps download get one) and
  is made executable here, so Gatekeeper doesn't stop it. Its Finder icon is set to the carton with
  NSWorkspace's setIcon (through osascript, no extra programs); if that fails it keeps Terminal's icon.
- Windows: "Full Fat.lnk", a shortcut with the carton icon (full-fat.ico in Full Fat's own folder), made with
  PowerShell's WScript.Shell, that starts `full-fat.exe launch --window` itself. No Command Prompt in between:
  cmd.exe asks "Terminate batch job (Y/N)?" when a program it runs ends after a Ctrl+C, and Ctrl+C is how a
  reply is stopped in the chat. Full Fat sets the window's code page and title and waits for a key after an
  error itself (cli.own_window). If the shortcut can't be made, "Full Fat.cmd" goes on the Desktop; it starts
  Full Fat in a window of its own with `start` and ends, so it doesn't ask either. The same script also stays
  in Full Fat's own folder, where older versions' shortcut pointed, so an icon pinned to the taskbar or Start
  from an older version keeps working. None of them holds the chat folder: `launch` takes the one setup
  recorded, so no folder name can trip up the shortcut's or cmd.exe's rules (% signs, a trailing backslash).
- Linux: "Full Fat.desktop" (Terminal=true) on the Desktop, full-fat.desktop in the applications menu, with
  Icon= the carton installed in ~/.local/share/icons/hicolor/<size>/apps/full-fat.png.
Each one runs `full-fat launch`, which checks JASP before starting the chat.

The icon files come with Full Fat (src/full_fat/icons, built by assets/icon/build.py). Everything create()
writes is recorded in Full Fat's state, and remove() deletes a file only while it still holds Full Fat's mark
(a launcher) or is byte for byte one of Full Fat's icons. create() replaces a launcher only if the state records
it and it still holds the mark. Anything else at that name (the user's own file, a link) is left alone and the
launcher gets the next free name ("Full Fat 2"). Files are written to a temporary file and moved into place, so
a link is never written through.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from importlib import resources
from pathlib import Path

from . import state

NAME = "Full Fat"
MARKS = ("(made by Full Fat)", "(Full Fat)")  # one is in every launcher Full Fat writes
ICON_SIZES = [16, 32, 48, 64, 128, 256, 512]
LINUX_ICON = "utilities-terminal"  # when the carton can't be installed
ICON_SUFFIXES = (".png", ".ico")


def icon_bytes(name: str) -> bytes:
    return resources.files("full_fat").joinpath("icons", name).read_bytes()


def icon_names() -> list[str]:
    return [f"full-fat-{s}.png" for s in ICON_SIZES] + ["full-fat.ico", "full-fat.icns"]


def full_fat_command() -> list[str]:
    """How to run this Full Fat again from a launcher."""
    exe = shutil.which("full-fat")
    if exe:
        return [str(Path(exe).absolute())]
    name = "full-fat.exe" if os.name == "nt" else "full-fat"
    bin_dir = os.environ.get("UV_TOOL_BIN_DIR") or os.environ.get("XDG_BIN_HOME")
    for c in ([Path(bin_dir) / name] if bin_dir else []) + [Path.home() / ".local" / "bin" / name,
                                                         Path(sys.executable).parent / name]:
        if c.is_file():
            return [str(c)]
    return [sys.executable, "-m", "full_fat"]


def desktop_dir() -> Path:
    home = Path.home()
    if sys.platform.startswith("win"):
        try:
            import winreg  # noqa: PLC0415
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                v = winreg.QueryValueEx(k, "Desktop")[0]
            p = Path(os.path.expandvars(v))
            if p.is_dir():
                return p  # also right when OneDrive moved the Desktop
        except OSError:
            pass
        return home / "Desktop"
    if sys.platform != "darwin":
        try:
            r = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True,
                               errors="replace", timeout=5)
            if r.returncode == 0 and r.stdout.strip() and Path(r.stdout.strip()) != home:
                return Path(r.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    return home / "Desktop"


def _sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def shell_command(cmd: list[str]) -> str:
    """A command to paste into this computer's terminal (PowerShell on Windows, the usual shell elsewhere)."""
    if os.name == "nt":
        return "& " + " ".join("'" + c.replace("'", "''") + "'" for c in cmd)
    return " ".join(c if c and all(ch.isalnum() or ch in "/._-=" for ch in c) else _sh_quote(c) for c in cmd)


def mac_script(cmd: list[str], folder: Path) -> str:
    args = " ".join(_sh_quote(c) for c in cmd + ["launch", "--dir", str(folder)])
    return ("#!/bin/sh\n"
            "# Launcher (made by Full Fat). Double-click to start a chat about what is open in JASP.\n"
            f"exec {args}\n")


def windows_command(cmd: list[str]) -> list[str]:
    """What the Windows icon runs. No --dir: launch takes the chat folder setup recorded (see the top)."""
    return cmd + ["launch", "--window"]


def windows_script(cmd: list[str]) -> str:
    """The Desktop "Full Fat.cmd", for when the shortcut can't be made. `start` opens Full Fat in a window of its
    own and this script ends at once, so Command Prompt never waits on the chat and never asks "Terminate batch
    job (Y/N)?" after a Ctrl+C. In a batch file %% is a percent sign, so a % in a path stays as it is. cmd.exe
    reads each line of a batch file in the window's code page when it gets to it, so chcp 65001 first makes it
    read the rest as UTF-8 (the file is UTF-8): a path such as C:\\Users\\Jürgen stays intact. The window it
    changes closes when the script ends; Full Fat sets up its own window (cli.own_window)."""
    args = " ".join('"' + c.replace("%", "%%") + '"' for c in windows_command(cmd))
    return ("@echo off\r\n"
            "rem Launcher (made by Full Fat). Double-click to start a chat about what is open in JASP.\r\n"
            "chcp 65001 >nul\r\n"
            f'start "{NAME}" {args}\r\n')


# The Desktop Entry Specification 1.5 (specifications.freedesktop.org/desktop-entry-spec), "The Exec key": an
# argument with one of these characters goes in double quotes, and inside them " ` $ and \ get a backslash.
EXEC_RESERVED = frozenset(' \t\n"\'\\><~|&;$*?#()`')


def _desktop_string(s: str) -> str:
    r"""A string value as a desktop entry stores it ("Possible value types"): a backslash, newline, tab and return
    become \\ \n \t \r, and a leading space \s, because readers drop spaces after the equals sign."""
    s = s.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    return "\\s" + s[1:] if s.startswith(" ") else s


def _desktop_quote(s: str) -> str:
    if s and not any(c in EXEC_RESERVED for c in s):
        return s
    return '"' + "".join("\\" + c if c in '"`$\\' else c for c in s) + '"'


def desktop_exec(args: list[str]) -> str:
    """The value of Exec=: each argument quoted, then the whole line escaped as a string, then % doubled (a
    single % starts a field code such as %f). GLib looks for the program before it turns %% into %, so a
    program whose path has a % is started through sh, where the path is an ordinary argument."""
    if "%" in args[0]:
        args = ["/bin/sh", "-c", 'exec "$0" "$@"', *args]
    return _desktop_string(" ".join(_desktop_quote(c) for c in args)).replace("%", "%%")


def label(path: str | Path) -> str:
    """The name a launcher shows: its file name, or "Full Fat 2" for the menu entry full-fat-2.desktop. Desktop
    entries show it as Name=, so two of them never share a label."""
    stem = Path(path).stem
    return NAME + stem[len("full-fat"):].replace("-", " ") if stem.startswith("full-fat") else stem


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def in_apps_menu(path: str | Path) -> bool:
    """Is this the Linux applications menu entry (as opposed to a file on the Desktop)?"""
    return Path(path).suffix == ".desktop" and Path(path).parent == data_home() / "applications"


def linux_entry(cmd: list[str], folder: Path, icon: str = LINUX_ICON, name: str = NAME) -> str:
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={_desktop_string(name)}\n"
            "Comment=Chat about what is open in JASP (Full Fat)\n"
            f"Exec={desktop_exec(cmd + ['launch', '--dir', str(folder)])}\n"
            f"Path={_desktop_string(str(folder))}\n"
            "Terminal=true\n"
            f"Icon={_desktop_string(icon)}\n"
            "Categories=Education;Science;\n")


def is_ours(path: Path) -> bool:
    """Does the file still hold Full Fat's mark (a launcher), or is it one of Full Fat's icons, unchanged?"""
    if path.suffix.lower() in ICON_SUFFIXES:
        data = path.read_bytes()
        return any(data == icon_bytes(n) for n in icon_names())
    data = path.read_bytes()
    texts = [data.decode("utf-8", errors="replace")]
    if path.suffix.lower() == ".lnk":  # a shortcut keeps its description in UTF-16
        texts.append(data.decode("utf-16-le", errors="replace"))
        texts.append(data[1:].decode("utf-16-le", errors="replace"))
    return any(m in t for t in texts for m in MARKS)


def remove(path: Path) -> bool:
    """Delete a launcher or icon file. Only for paths recorded in Full Fat's state, and not if the contents were
    replaced. A link is left alone, even to a file of Full Fat's: Full Fat never writes a link."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
    except FileNotFoundError:
        return False
    if not is_ours(path):
        return False
    path.unlink()
    return True


def is_icon_file(path: str | Path) -> bool:
    """An icon picture Full Fat installed, as opposed to a launcher the user double-clicks."""
    return Path(path).suffix.lower() in ICON_SUFFIXES


def _mode(executable: bool) -> int:
    umask = os.umask(0)
    os.umask(umask)
    return (0o777 if executable else 0o666) & ~umask


def _write_file(dest: Path, data: bytes, executable: bool = False) -> None:
    """Write through a new temporary file that then replaces dest, so a link at dest is replaced, not followed."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".full-fat-tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, _mode(executable))
        _replace(tmp, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _replace(tmp: str, dest: Path) -> None:
    """os.replace, tried a few times on Windows, where a virus scanner or Explorer's preview may hold dest for a
    moment. (The temporary file sits next to dest, so on Windows it may show on the Desktop for that moment.)"""
    for attempt in range(5):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 4:
                raise
            time.sleep(0.1)


def _taken(path: Path, recorded: set[str]) -> bool:
    """Is there something at path that Full Fat may not replace? Only a launcher that Full Fat's state records
    and that still holds Full Fat's mark may be replaced."""
    if not os.path.lexists(path):
        return False
    if path.is_symlink() or not path.is_file() or str(path) not in recorded:
        return True
    try:
        return not is_ours(path)
    except OSError:
        return True


def _free_path(path: Path, recorded: set[str], left: list[Path]) -> Path | None:
    """path, or the next free "<name> 2" up to "<name> 9" when something that isn't Full Fat's is there (it is
    added to left). None if every name is taken."""
    sep = " " if " " in path.stem else "-"
    for n in range(1, 10):
        p = path if n == 1 else path.with_name(f"{path.stem}{sep}{n}{path.suffix}")
        if not _taken(p, recorded):
            return p
        if n == 1:
            left.append(path)
    return None


def _write_icon(name: str, dest: Path) -> Path:
    data = icon_bytes(name)
    if dest.exists() and not dest.is_symlink() and dest.read_bytes() == data:
        return dest
    if os.path.lexists(dest) and (dest.is_symlink() or not dest.is_file() or not is_ours(dest)):
        raise OSError(f"{dest} is not Full Fat's")
    _write_file(dest, data)
    return dest


def linux_icons(data_home: Path, written: list[Path] | None = None) -> list[Path]:
    """Put the carton into the user's icon theme folder, every size. Returns the files. Each one is added to
    written as soon as it is there, so a size that fails later doesn't hide the ones already written."""
    written = [] if written is None else written
    for s in ICON_SIZES:
        written.append(_write_icon(f"full-fat-{s}.png",
                                   data_home / "icons" / "hicolor" / f"{s}x{s}" / "apps" / "full-fat.png"))
    return written


def mac_icon_script() -> str:
    """JavaScript for osascript: set a file's Finder icon to an image (argv: image, file). Prints true or false."""
    return ('function run(argv) { ObjC.import("AppKit"); '
            'var img = $.NSImage.alloc.initWithContentsOfFile(argv[0]); '
            'if (img.isNil()) return "false"; '
            'return $.NSWorkspace.sharedWorkspace.setIconForFileOptions(img, argv[1], 0) ? "true" : "false"; }')


def set_mac_icon(path: Path) -> bool:
    """Give the .command file the carton icon in Finder. False (and the file as it was) when that fails."""
    try:
        with resources.as_file(resources.files("full_fat").joinpath("icons", "full-fat.icns")) as icns:
            r = subprocess.run(["osascript", "-l", "JavaScript", "-e", mac_icon_script(), str(icns), str(path)],
                               capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip() == "true"


# TargetPath: WScript.Shell saves a target with %NAME% in it as one Windows expands when the shortcut starts,
# so a user folder whose name holds such a pair could point elsewhere. The program's path was in the shortcut
# (through the old script) before too, so this is no new risk; the arguments hold no paths at all.
SHORTCUT_PS = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:FULL_FAT_LNK); "
               "$s.TargetPath = $env:FULL_FAT_TARGET; $s.Arguments = $env:FULL_FAT_ARGS; "
               "$s.WorkingDirectory = $env:FULL_FAT_DIR; "
               "$s.IconLocation = $env:FULL_FAT_ICON + ',0'; $s.Description = $env:FULL_FAT_DESC; "
               "$s.WindowStyle = 1; $s.Save()")


def shortcut_env(lnk: Path, cmd: list[str], icon: Path) -> dict[str, str]:
    """The paths go to PowerShell as environment variables, so no quoting can break them. The arguments are
    quoted by Windows' own rules (list2cmdline). The window starts in Full Fat's own folder, next to the icon:
    launch moves to the chat folder itself."""
    return {"FULL_FAT_LNK": str(lnk), "FULL_FAT_TARGET": cmd[0], "FULL_FAT_ARGS": subprocess.list2cmdline(cmd[1:]),
            "FULL_FAT_DIR": str(icon.parent), "FULL_FAT_ICON": str(icon),
            "FULL_FAT_DESC": "Chat about what is open in JASP (made by Full Fat)"}


def make_shortcut(lnk: Path, cmd: list[str], icon: Path) -> bool:
    """Only the exit code counts, so PowerShell's text is never decoded: Windows PowerShell writes its errors in
    the console's code page, which isn't the one Python would decode them with (a path with ü in an error
    made that fail)."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", SHORTCUT_PS], env=dict(os.environ, **shortcut_env(lnk, cmd, icon)),
                           capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return r.returncode == 0 and lnk.is_file()


def folders(desktop: Path) -> list[Path]:
    """The folders create() writes into, and makes when they are missing."""
    if sys.platform.startswith("win"):
        return [desktop]
    if sys.platform == "darwin":
        return []
    share = data_home()
    return [share / "icons" / "hicolor" / f"{s}x{s}" / "apps" for s in ICON_SIZES] + [share / "applications"]


def create(folder: Path, desktop: Path | None = None, recorded: Iterable[str | Path] = (),
           made: list[Path] | None = None, left: list[Path] | None = None,
           lost_picture: list[Path] | None = None) -> list[Path]:
    """Write the launcher(s). Returns the files written, which are also added to made as they are written (so a
    caller still knows them when a later step fails). recorded: the files Full Fat's state records, the only ones
    that may be replaced. left gets the paths that were in the way and left alone. lost_picture gets a macOS
    launcher that was rewritten and could not get the carton picture again."""
    desktop = desktop or desktop_dir()
    cmd = full_fat_command()
    made = [] if made is None else made
    left = [] if left is None else left
    rec = {str(x) for x in recorded}
    if sys.platform.startswith("win"):
        _create_windows(cmd, folder, desktop, rec, made, left)
    elif sys.platform == "darwin":
        p = _free_path(desktop / f"{NAME}.command", rec, left)
        if p:
            rewritten = os.path.lexists(p)
            _write_file(p, mac_script(cmd, folder).encode("utf-8"), executable=True)
            made.append(p)
            if not set_mac_icon(p) and rewritten and lost_picture is not None:
                lost_picture.append(p)
    else:
        share = data_home()
        icon = LINUX_ICON
        icons: list[Path] = []
        try:
            linux_icons(share, icons)
            icon = str(icons[ICON_SIZES.index(256)])
        except OSError:
            pass  # the sizes written so far are still recorded below, so uninstall removes them
        try:
            apps = share / "applications"
            for p in (desktop / f"{NAME}.desktop", apps / "full-fat.desktop"):
                if p.parent == desktop and not desktop.is_dir():
                    continue
                p = _free_path(p, rec, left)
                if p is None:
                    continue
                _write_file(p, linux_entry(cmd, folder, icon, label(p)).encode("utf-8"), executable=True)
                made.append(p)
                try:  # GNOME asks before running untrusted desktop files
                    subprocess.run(["gio", "set", str(p), "metadata::trusted", "true"],
                                   capture_output=True, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
        finally:
            made += icons
    return made


def _create_windows(cmd: list[str], folder: Path, desktop: Path, recorded: set[str], made: list[Path],
                    left: list[Path]) -> None:
    """The shortcut with the carton on the Desktop (its icon in Full Fat's own folder), or, if the shortcut
    can't be made, the script on the Desktop. The script also goes into Full Fat's own folder, for icons that an
    older version made and the user pinned (see the top). folder is not written into any of them."""
    data = windows_script(cmd).encode("utf-8")
    old_target = state.config_dir() / f"{NAME}.cmd"
    with contextlib.suppress(OSError):
        if not _taken(old_target, recorded):  # never another name: only this path is pinned anywhere
            _write_file(old_target, data)
            made.append(old_target)
    icon = None
    with contextlib.suppress(OSError):
        icon = _write_icon("full-fat.ico", state.config_dir() / "full-fat.ico")
    lnk = _free_path(desktop / f"{NAME}.lnk", recorded, left) if icon else None
    if lnk:  # a free name, so the shortcut tool never opens and saves a shortcut that isn't Full Fat's
        desktop.mkdir(parents=True, exist_ok=True)
        if make_shortcut(lnk, windows_command(cmd), icon):
            made += [lnk, icon]
            return
        with contextlib.suppress(OSError):  # PowerShell may have saved it before it failed
            if not lnk.is_symlink() and lnk.is_file() and is_ours(lnk):
                lnk.unlink()
    if icon:
        with contextlib.suppress(OSError):
            icon.unlink()
    p = _free_path(desktop / f"{NAME}.cmd", recorded, left)
    if p:
        _write_file(p, data)
        made.append(p)
