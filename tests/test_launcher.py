import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from e2e_check_launcher import desktop_exec_args
from full_fat import launcher


def test_mac_script_quotes():
    s = launcher.mac_script(["/Users/o'neil/.local/bin/full-fat"], PurePosixPath("/Users/o'neil/Full Fat"))
    assert s.startswith("#!/bin/sh\n")
    assert "exec '/Users/o'\\''neil/.local/bin/full-fat' 'launch' '--dir' '/Users/o'\\''neil/Full Fat'" in s


def test_windows_script_starts_full_fat_in_its_own_window():
    s = launcher.windows_script([r"C:\Users\me\100%x%\.local\bin\full-fat.exe"])
    assert "\r\n" in s and s.startswith("@echo off") and "(made by Full Fat)" in s
    # start ends the script at once, so cmd.exe never asks "Terminate batch job (Y/N)?" after a Ctrl+C;
    # %% is a % in a batch file, and the chat folder is not in the script at all
    assert s.endswith('\r\nstart "Full Fat" "C:\\Users\\me\\100%%x%%\\.local\\bin\\full-fat.exe" "launch" "--window"\r\n')
    assert "--dir" not in s and "pause" not in s
    # cmd.exe reads the lines after chcp 65001 as UTF-8, so a path with ü in it stays intact
    assert s.index("\r\nchcp 65001 >nul\r\n") < s.index("\r\nstart ")


def test_windows_icon_runs_launch_in_its_own_window():
    assert launcher.windows_command([r"C:\x\full-fat.exe"]) == [r"C:\x\full-fat.exe", "launch", "--window"]
    env = launcher.shortcut_env(PureWindowsPath(r"C:\d\Full Fat.lnk"), [r"C:\p\python.exe", "-m", "full_fat",
                                "launch", "--window"], PureWindowsPath(r"C:\Users\me\AppData\full-fat\full-fat.ico"))
    assert env["FULL_FAT_TARGET"] == r"C:\p\python.exe" and env["FULL_FAT_ARGS"] == "-m full_fat launch --window"
    assert env["FULL_FAT_DIR"] == r"C:\Users\me\AppData\full-fat"
    assert "$s.Arguments = $env:FULL_FAT_ARGS" in launcher.SHORTCUT_PS


def test_linux_entry():
    s = launcher.linux_entry(["/home/u/.local/bin/full-fat"], PurePosixPath("/home/u/Full Fat"))
    assert "Terminal=true" in s and 'Exec=/home/u/.local/bin/full-fat launch --dir "/home/u/Full Fat"' in s


def test_create_here(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    desk = tmp_path / "Desktop"
    desk.mkdir()
    made = launcher.create(tmp_path / "Full Fat", desktop=desk)
    # on Windows the first one is the script in Full Fat's own folder, for an older pinned icon
    on_desk = [p for p in made if p.parent == desk]
    assert on_desk and "Full Fat" in on_desk[0].name
    if os.name != "nt":
        assert on_desk[0].stat().st_mode & stat.S_IXUSR


def test_shell_command_for_pasting():
    import os
    from full_fat import launcher
    if os.name == "nt":
        assert launcher.shell_command(["C:/Users/a b/full-fat.exe", "launch"]) == "& 'C:/Users/a b/full-fat.exe' 'launch'"
    else:
        assert launcher.shell_command(["/Users/a b/.local/bin/full-fat", "launch"]) == \
            "'/Users/a b/.local/bin/full-fat' launch"


# ---------------------------------------------------------------------------- the carton icon

def test_icon_files_come_with_full_fat():
    for name in launcher.icon_names():
        data = launcher.icon_bytes(name)
        assert data[:4] in (b"\x89PNG", b"\x00\x00\x01\x00", b"icns"), name
    assert launcher.icon_bytes("full-fat-256.png")[16:24] == (256).to_bytes(4, "big") * 2


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="the Linux launcher")
def test_linux_launchers_show_the_carton(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    desk = tmp_path / "Desktop"
    desk.mkdir()
    made = launcher.create(tmp_path / "Full Fat", desktop=desk)
    png = tmp_path / "share" / "icons" / "hicolor" / "256x256" / "apps" / "full-fat.png"
    assert png.read_bytes() == launcher.icon_bytes("full-fat-256.png")
    for entry in (desk / "Full Fat.desktop", tmp_path / "share" / "applications" / "full-fat.desktop"):
        assert f"\nIcon={png}\n" in entry.read_text()
    assert png in made and len([m for m in made if launcher.is_icon_file(m)]) == len(launcher.ICON_SIZES)
    for m in made:  # what uninstall does with the recorded files
        assert launcher.remove(m)
    assert not png.exists()


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="the Linux launcher")
@pytest.mark.parametrize("size", [16, 512])  # 512: the other sizes are written before it fails
def test_linux_launcher_falls_back_to_the_terminal_icon(tmp_path, monkeypatch, size):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    hicolor = tmp_path / "share" / "icons" / "hicolor"
    theirs = hicolor / f"{size}x{size}" / "apps" / "full-fat.png"
    theirs.parent.mkdir(parents=True)
    theirs.write_bytes(b"someone else's full-fat icon")
    made = launcher.create(tmp_path / "Full Fat", desktop=tmp_path)
    assert theirs.read_bytes() == b"someone else's full-fat icon"  # never replaced
    assert "\nIcon=utilities-terminal\n" in made[0].read_text()
    written = sorted(p for p in hicolor.rglob("*.png") if p != theirs)
    assert len(written) == launcher.ICON_SIZES.index(size)
    assert written == sorted(m for m in made if launcher.is_icon_file(m))  # all recorded
    for m in made:  # so uninstall removes them
        assert launcher.remove(m)
    assert [p for p in hicolor.rglob("*.png")] == [theirs]


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="the Linux launcher")
def test_icons_are_recorded_when_a_later_launcher_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    desk = tmp_path / "Desktop"
    desk.mkdir()
    (tmp_path / "share" / "applications").mkdir(parents=True)
    real = launcher._write_file

    def write(p, *a, **k):
        if p.suffix == ".desktop" and p.parent != desk:
            raise OSError("disk full")
        return real(p, *a, **k)
    monkeypatch.setattr(launcher, "_write_file", write)
    made = []
    with pytest.raises(OSError):
        launcher.create(tmp_path / "Full Fat", desktop=desk, made=made)
    assert made[0] == desk / "Full Fat.desktop"
    assert len([m for m in made if launcher.is_icon_file(m)]) == len(launcher.ICON_SIZES)


def test_remove_keeps_changed_icons(tmp_path):
    p = tmp_path / "full-fat.png"
    p.write_bytes(launcher.icon_bytes("full-fat-32.png") + b"edited")
    assert not launcher.remove(p) and p.exists()
    p.write_bytes(launcher.icon_bytes("full-fat-32.png"))
    assert launcher.remove(p) and not p.exists()


def test_a_shortcut_is_recognised_by_its_description(tmp_path):
    lnk = tmp_path / "Full Fat.lnk"
    desc = launcher.shortcut_env(lnk, ["full-fat.exe"], tmp_path / "full-fat.ico")["FULL_FAT_DESC"]
    for pad in (b"L\x00\x00\x00", b"L\x00\x00"):  # the text can start at an odd byte
        lnk.write_bytes(pad + desc.encode("utf-16-le") + b"\x00\x00")
        assert launcher.is_ours(lnk)
    lnk.write_bytes(b"L\x00\x00\x00" + "Some other shortcut".encode("utf-16-le"))
    assert not launcher.remove(lnk) and lnk.exists()


def test_windows_shortcut_starts_full_fat_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    calls = []

    def shortcut(lnk, cmd, icon):
        calls.append((lnk, cmd, icon))
        lnk.write_bytes(launcher.shortcut_env(lnk, cmd, icon)["FULL_FAT_DESC"].encode("utf-16-le"))
        return True
    monkeypatch.setattr(launcher, "make_shortcut", shortcut)
    desk = tmp_path / "Desktop"
    made = []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", desk, set(), made, [])
    old_target, lnk, ico = made
    assert lnk == desk / "Full Fat.lnk" and ico == tmp_path / "cfg" / "full-fat.ico"
    assert ico.read_bytes() == launcher.icon_bytes("full-fat.ico")
    assert calls == [(lnk, ["full-fat.exe", "launch", "--window"], ico)]  # no Command Prompt in between
    # where older versions' shortcut pointed, for a pinned old icon; the same script as the Desktop fallback
    assert old_target == tmp_path / "cfg" / "Full Fat.cmd"
    assert old_target.read_bytes() == launcher.windows_script(["full-fat.exe"]).encode()
    assert all(launcher.remove(m) for m in made)


def test_windows_falls_back_to_the_script_on_the_desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    monkeypatch.setattr(launcher, "make_shortcut", lambda *a: False)
    made = []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", tmp_path / "Desktop", set(), made, [])
    assert made == [tmp_path / "cfg" / "Full Fat.cmd", tmp_path / "Desktop" / "Full Fat.cmd"]
    assert sorted(p.name for p in (tmp_path / "cfg").iterdir()) == ["Full Fat.cmd"]  # no icon left behind


def test_windows_leaves_a_script_that_isnt_full_fats_in_its_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    monkeypatch.setattr(launcher, "make_shortcut", lambda *a: False)
    theirs = tmp_path / "cfg" / "Full Fat.cmd"
    theirs.parent.mkdir()
    theirs.write_bytes(b"@echo mine\r\n")
    made = []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", tmp_path / "Desktop", set(), made, [])
    assert made == [tmp_path / "Desktop" / "Full Fat.cmd"] and theirs.read_bytes() == b"@echo mine\r\n"


def test_shortcut_paths_go_through_the_environment():
    assert "$env:FULL_FAT_TARGET" in launcher.SHORTCUT_PS and "'" + "C:" not in launcher.SHORTCUT_PS
    env = launcher.shortcut_env(PureWindowsPath(r"C:\Users\o'neil\OneDrive\Desktop\Full Fat.lnk"),
                                [r"C:\Users\o'neil\.local\bin\full-fat.exe", "launch", "--window"],
                                PureWindowsPath(r"C:\x\full-fat.ico"))
    assert env["FULL_FAT_LNK"].endswith(r"Desktop\Full Fat.lnk") and "(made by Full Fat)" in env["FULL_FAT_DESC"]


def test_mac_icon_is_set_with_osascript(tmp_path, monkeypatch):
    seen = {}

    class R:
        returncode, stdout = 0, "true\n"

    def run(cmd, **kw):
        seen["cmd"] = cmd
        return R()
    monkeypatch.setattr(launcher.subprocess, "run", run)
    f = tmp_path / "Full Fat.command"
    assert launcher.set_mac_icon(f)
    cmd = seen["cmd"]
    assert cmd[:4] == ["osascript", "-l", "JavaScript", "-e"] and "setIconForFileOptions" in cmd[4]
    assert cmd[5].endswith("full-fat.icns") and cmd[6] == str(f)
    R.stdout = "false\n"
    assert not launcher.set_mac_icon(f)
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no osascript")))
    assert not launcher.set_mac_icon(f)


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
@pytest.mark.xfail(strict=False, reason="not yet seen on a real Mac; if it fails, the file keeps Terminal's icon")
def test_mac_icon_really_sets(tmp_path):
    f = tmp_path / "Full Fat.command"
    f.write_text("#!/bin/sh\n")
    assert launcher.set_mac_icon(f)


# ---------------------------------------------------------------------------- files that aren't Full Fat's

linux_only = pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="the Linux launcher")


@linux_only
def test_linux_leaves_the_users_own_launcher_and_takes_the_next_name(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    desk = tmp_path / "Desktop"
    desk.mkdir()
    theirs = desk / "Full Fat.desktop"
    theirs.write_text("[Desktop Entry]\nName=My own thing\n")
    left = []
    made = launcher.create(tmp_path / "Full Fat", desktop=desk, left=left)
    assert theirs.read_text() == "[Desktop Entry]\nName=My own thing\n"
    assert left == [theirs] and made[0] == desk / "Full Fat 2.desktop" and launcher.is_ours(made[0])
    again = launcher.create(tmp_path / "Full Fat", desktop=desk, recorded=made)  # a rerun reuses its own name
    assert again[0] == desk / "Full Fat 2.desktop" and not (desk / "Full Fat 3.desktop").exists()


@linux_only
def test_linux_never_writes_through_a_link(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    notes = tmp_path / "notes.txt"
    notes.write_text("precious")
    link = tmp_path / "share" / "applications" / "full-fat.desktop"
    link.parent.mkdir(parents=True)
    link.symlink_to(notes)
    made = launcher.create(tmp_path / "Full Fat", desktop=tmp_path, recorded=[str(link)])  # even when recorded
    assert notes.read_text() == "precious" and link.is_symlink()
    assert link.with_name("full-fat-2.desktop") in made


@linux_only
def test_linux_replaces_only_recorded_launchers_that_are_still_full_fats(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    entry = tmp_path / "Full Fat.desktop"
    for text, recorded, replaced in (("old (Full Fat)", True, True), ("old (Full Fat)", False, False),
                                     ("edited by the user", True, False)):
        entry.write_text(text)
        made = launcher.create(tmp_path / "Full Fat", desktop=tmp_path, recorded=[str(entry)] if recorded else [])
        assert (entry.read_text() != text) == replaced and (entry in made) == replaced
        for m in made:
            if m != entry:
                launcher.remove(m)


def test_windows_never_opens_a_shortcut_that_isnt_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    desk = tmp_path / "Desktop"
    desk.mkdir()
    theirs = desk / "Full Fat.lnk"
    theirs.write_bytes(b"L\x00\x00\x00" + "Someone's shortcut".encode("utf-16-le"))
    seen = []

    def shortcut(lnk, cmd, icon):
        seen.append(lnk)
        lnk.write_bytes(launcher.shortcut_env(lnk, cmd, icon)["FULL_FAT_DESC"].encode("utf-16-le"))
        return True
    monkeypatch.setattr(launcher, "make_shortcut", shortcut)
    made, left = [], []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", desk, set(), made, left)
    assert seen == [desk / "Full Fat 2.lnk"] and made[1] == desk / "Full Fat 2.lnk" and left == [theirs]
    assert theirs.read_bytes().startswith(b"L\x00\x00\x00S")


def test_mac_leaves_the_users_own_command_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "set_mac_icon", lambda p: True)
    theirs = tmp_path / "Full Fat.command"
    theirs.write_text("#!/bin/sh\necho mine\n")
    made = launcher.create(tmp_path / "Full Fat", desktop=tmp_path)
    assert theirs.read_text() == "#!/bin/sh\necho mine\n" and made == [tmp_path / "Full Fat 2.command"]
    if os.name != "nt":
        assert made[0].stat().st_mode & stat.S_IXUSR


# ---------------------------------------------------------------------------- odd folder names in a desktop entry

ODD_NAMES = ["Full Fat", "Bob's Full Fat", 'a "q" b', "cost $5 x", "tick`x` y", "100% Full Fat", "back\\slash x",
             "tab\there", " leading space", "Ħarsa ta' Rużann ü (日本)", "all % \" $ ` \\ \\s \\\\ ; & | * ? # ~"]


def entry_values(text: str) -> dict[str, str]:
    return dict(x.split("=", 1) for x in text.splitlines() if "=" in x)


def _unescape(v: str) -> str:
    out, i = [], 0
    esc = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
    while i < len(v):
        if v[i] == "\\" and v[i + 1:i + 2] in esc:
            out.append(esc[v[i + 1]])
            i += 2
        else:
            out.append(v[i])
            i += 1
    return "".join(out)


@pytest.mark.parametrize("name", ODD_NAMES)
def test_desktop_entry_follows_the_specification(name):
    folder = PurePosixPath("/home/u") / name
    cmd = ["/home/u/my bin/full-fat"]
    v = entry_values(launcher.linux_entry(cmd, folder, icon=f"/home/u/{name}/full-fat.png"))
    assert desktop_exec_args(v["Exec"]) == cmd + ["launch", "--dir", str(folder)]
    assert _unescape(v["Path"]) == str(folder)
    assert _unescape(v["Icon"]) == f"/home/u/{name}/full-fat.png"


@pytest.mark.skipif(sys.platform in ("win32", "darwin")
                    or not shutil.which("desktop-file-validate") and not os.environ.get("CI"),
                    reason="needs desktop-file-validate (CI installs it, so there it must run)")
def test_desktop_entry_passes_desktop_file_validate(tmp_path):
    for i, name in enumerate(ODD_NAMES):
        f = tmp_path / f"full-fat-{i}.desktop"
        f.write_text(launcher.linux_entry(["/home/u/my bin/full-fat"], PurePosixPath("/home/u") / name,
                                          icon=f"/home/u/{name}/full-fat.png"), encoding="utf-8")
        r = subprocess.run(["desktop-file-validate", str(f)], capture_output=True, text=True, timeout=30)
        assert r.returncode == 0 and "error" not in r.stdout.lower(), (name, r.stdout + r.stderr)


@pytest.mark.skipif(sys.platform in ("win32", "darwin") or not shutil.which("gio"), reason="needs Linux and gio")
@pytest.mark.parametrize("name", ODD_NAMES + ["%prog dir"])
def test_desktop_entry_starts_in_the_folder_with_glib(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    record = folder / "record.py"  # a program path with the odd name too
    seen = tmp_path / "seen.json"
    record.write_text("import json, os, sys\n"
                      "open(sys.argv[1] + '.tmp', 'w').write(json.dumps([os.getcwd()] + sys.argv[2:]))\n"
                      "os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n")
    entry = tmp_path / "full-fat-check.desktop"
    record.write_text(f"#!{sys.executable}\n" + record.read_text())
    record.chmod(0o755)
    text = launcher.linux_entry([str(record), str(seen)], folder)
    entry.write_text(text.replace("Terminal=true", "Terminal=false"), encoding="utf-8")  # no terminal window
    r = subprocess.run(["gio", "launch", str(entry)], capture_output=True, text=True, timeout=30,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    for _ in range(100):  # gio starts the program and returns at once
        if seen.exists():
            break
        time.sleep(0.1)
    assert json.loads(seen.read_text()) == [str(folder), "launch", "--dir", str(folder)]


def test_a_launcher_is_labelled_by_its_name():
    assert launcher.label("/d/Full Fat 2.lnk") == "Full Fat 2" and launcher.label("/d/Full Fat.command") == "Full Fat"
    assert launcher.label("/a/full-fat.desktop") == "Full Fat" and launcher.label("/a/full-fat-3.desktop") == "Full Fat 3"


def test_a_program_path_with_a_percent_sign_goes_through_sh():
    args = desktop_exec_args(launcher.desktop_exec(["/home/u/100% x/full-fat", "launch"]))
    assert args == ["/bin/sh", "-c", 'exec "$0" "$@"', "/home/u/100% x/full-fat", "launch"]


def test_windows_removes_a_shortcut_saved_before_powershell_failed(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    desk = tmp_path / "Desktop"

    def half_shortcut(lnk, cmd, icon):  # saved, then failed
        lnk.write_bytes(launcher.shortcut_env(lnk, cmd, icon)["FULL_FAT_DESC"].encode("utf-16-le"))
        return False
    monkeypatch.setattr(launcher, "make_shortcut", half_shortcut)
    made = []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", desk, set(), made, [])
    assert made[-1:] == [desk / "Full Fat.cmd"] and not (desk / "Full Fat.lnk").exists()


def test_windows_replace_retries_while_the_file_is_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    real, calls = os.replace, []

    def busy(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(src, dst)
    monkeypatch.setattr(launcher.os, "replace", busy)
    launcher._write_file(tmp_path / "x.cmd", b"data")
    assert (tmp_path / "x.cmd").read_bytes() == b"data" and len(calls) == 3
    calls.clear()

    def always_busy(src, dst):
        calls.append(dst)
        raise PermissionError("in use")
    monkeypatch.setattr(launcher.os, "replace", always_busy)
    with pytest.raises(PermissionError):
        launcher._write_file(tmp_path / "y.cmd", b"data")
    assert len(calls) == 5 and not list(tmp_path.glob("*full-fat-tmp"))


def test_mac_says_when_a_rewritten_launcher_lost_its_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "set_mac_icon", lambda p: False)
    lost = []
    made = launcher.create(tmp_path / "Full Fat", desktop=tmp_path, lost_picture=lost)
    assert lost == []  # a new file never had the picture
    launcher.create(tmp_path / "Full Fat", desktop=tmp_path, recorded=made, lost_picture=lost)
    assert lost == made


@pytest.mark.skipif(os.name == "nt", reason="making links needs extra rights on Windows")
def test_remove_leaves_a_link_alone(tmp_path):
    ours = tmp_path / "elsewhere.desktop"
    ours.write_text("[Desktop Entry]\nComment=Chat about JASP (Full Fat)\n")
    link = tmp_path / "Full Fat.desktop"
    link.symlink_to(ours)
    assert not launcher.remove(link) and link.is_symlink() and ours.exists()
    assert not launcher.remove(tmp_path / "gone.desktop")


def test_a_shortcut_error_with_an_accented_path_is_no_crash(tmp_path, monkeypatch):
    """Windows PowerShell 5.1 writes its errors in the OEM code page (cp850: u-umlaut is 0x81), which the ANSI
    code page (cp1252) can't decode. Only the exit code matters, so nothing may be decoded."""
    def run(cmd, **kw):
        out = "C:\\Users\\M\u00fcller\\Desktop\\Full Fat.lnk: access denied".encode("cp850")
        if kw.get("text") or kw.get("encoding") or kw.get("universal_newlines"):
            out.decode("cp1252")  # what Python does on such a Windows PC: raises UnicodeDecodeError
        return subprocess.CompletedProcess(cmd, 1, out, out)
    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.make_shortcut(tmp_path / "Full Fat.lnk", ["full-fat.exe"], tmp_path / "full-fat.ico") is False

    def broken(cmd, **kw):
        raise UnicodeDecodeError("charmap", b"\x81", 0, 1, "undefined")
    monkeypatch.setattr(launcher.subprocess, "run", broken)
    assert launcher.make_shortcut(tmp_path / "Full Fat.lnk", ["full-fat.exe"], tmp_path / "full-fat.ico") is False


@pytest.mark.skipif(os.name != "nt", reason="runs the script with cmd.exe")
def test_the_windows_script_starts_a_program_in_an_odd_folder(tmp_path):
    """The Desktop "Full Fat.cmd" run by cmd.exe: a program in a folder with a space, %x%, &, ^ and ü must get
    `launch --window`. The program is a copy of Python (it finds its library through PYTHONHOME)."""
    odd = tmp_path / "Jürgen 100%x% & ^co" / "bin"
    odd.mkdir(parents=True)
    base = Path(getattr(sys, "_base_executable", sys.executable))
    exe = odd / "full-fat.exe"
    shutil.copy2(base, exe)
    out = tmp_path / "args.txt"
    code = ("import os, sys; p = os.environ['FF_OUT']; "
            "open(p + '.t', 'w', encoding='utf-8').write(chr(10).join(sys.argv[1:])); os.replace(p + '.t', p)")
    script = tmp_path / "Full Fat.cmd"
    script.write_bytes(launcher.windows_script([str(exe), "-c", code]).encode("utf-8"))
    env = dict(os.environ, FF_OUT=str(out), PYTHONHOME=sys.base_prefix,
               PATH=str(base.parent) + os.pathsep + os.environ.get("PATH", ""))
    subprocess.run(["cmd", "/c", str(script)], env=env, cwd=tmp_path, timeout=60, check=True)
    deadline = time.monotonic() + 30  # start returns at once; the program runs in its own window
    while not out.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert out.read_text(encoding="utf-8").splitlines() == ["launch", "--window"]
