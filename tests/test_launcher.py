import os
import stat
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from full_fat import launcher


def test_mac_script_quotes():
    s = launcher.mac_script(["/Users/o'neil/.local/bin/full-fat"], PurePosixPath("/Users/o'neil/Full Fat"))
    assert s.startswith("#!/bin/sh\n")
    assert "exec '/Users/o'\\''neil/.local/bin/full-fat' 'launch' '--dir' '/Users/o'\\''neil/Full Fat'" in s


def test_windows_script():
    s = launcher.windows_script([r"C:\Users\me\.local\bin\full-fat.exe"], PureWindowsPath(r"C:\Users\me\Full Fat"))
    assert "\r\n" in s and s.startswith("@echo off")
    assert r'"C:\Users\me\.local\bin\full-fat.exe" "launch" "--dir" "C:\Users\me\Full Fat"' in s
    # the window stays open after an error and after Ctrl+C, whose exit code 0xC000013A is negative
    assert s.endswith("\r\nif errorlevel 1 (pause) else if not errorlevel 0 pause\r\n")


def test_linux_entry():
    s = launcher.linux_entry(["/home/u/.local/bin/full-fat"], PurePosixPath("/home/u/Full Fat"))
    assert "Terminal=true" in s and 'Exec=/home/u/.local/bin/full-fat launch --dir "/home/u/Full Fat"' in s


def test_create_here(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    desk = tmp_path / "Desktop"
    desk.mkdir()
    made = launcher.create(tmp_path / "Full Fat", desktop=desk)
    assert made and made[0].parent == desk and "Full Fat" in made[0].name
    if os.name != "nt":
        assert made[0].stat().st_mode & stat.S_IXUSR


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
    desc = launcher.shortcut_env(lnk, tmp_path, tmp_path, tmp_path)["FULL_FAT_DESC"]
    for pad in (b"L\x00\x00\x00", b"L\x00\x00"):  # the text can start at an odd byte
        lnk.write_bytes(pad + desc.encode("utf-16-le") + b"\x00\x00")
        assert launcher.is_ours(lnk)
    lnk.write_bytes(b"L\x00\x00\x00" + "Some other shortcut".encode("utf-16-le"))
    assert not launcher.remove(lnk) and lnk.exists()


def test_windows_shortcut_with_the_script_in_full_fats_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    calls = []

    def shortcut(lnk, target, folder, icon):
        calls.append((lnk, target, folder, icon))
        lnk.write_bytes(launcher.shortcut_env(lnk, target, folder, icon)["FULL_FAT_DESC"].encode("utf-16-le"))
        return True
    monkeypatch.setattr(launcher, "make_shortcut", shortcut)
    desk = tmp_path / "Desktop"
    made = []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", desk, set(), made, [])
    lnk, script, ico = made
    assert lnk == desk / "Full Fat.lnk" and script == tmp_path / "cfg" / "Full Fat.cmd"
    assert ico.read_bytes() == launcher.icon_bytes("full-fat.ico")
    assert calls == [(lnk, script, tmp_path / "Full Fat", ico)]
    assert all(launcher.remove(m) for m in made)


def test_windows_falls_back_to_the_script_on_the_desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("FULL_FAT_CONFIG", str(tmp_path / "cfg"))
    monkeypatch.setattr(launcher, "make_shortcut", lambda *a: False)
    made = []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", tmp_path / "Desktop", set(), made, [])
    assert made == [tmp_path / "Desktop" / "Full Fat.cmd"]
    assert sorted(p.name for p in (tmp_path / "cfg").iterdir()) == []  # nothing left behind


def test_shortcut_paths_go_through_the_environment():
    assert "$env:FULL_FAT_TARGET" in launcher.SHORTCUT_PS and "'" + "C:" not in launcher.SHORTCUT_PS
    env = launcher.shortcut_env(PureWindowsPath(r"C:\Users\o'neil\OneDrive\Desktop\Full Fat.lnk"),
                                PureWindowsPath(r"C:\x\Full Fat.cmd"), PureWindowsPath(r"C:\Users\o'neil\Full Fat"),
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

    def shortcut(lnk, target, folder, icon):
        seen.append(lnk)
        lnk.write_bytes(launcher.shortcut_env(lnk, target, folder, icon)["FULL_FAT_DESC"].encode("utf-16-le"))
        return True
    monkeypatch.setattr(launcher, "make_shortcut", shortcut)
    made, left = [], []
    launcher._create_windows(["full-fat.exe"], tmp_path / "Full Fat", desk, set(), made, left)
    assert seen == [desk / "Full Fat 2.lnk"] and made[0] == desk / "Full Fat 2.lnk" and left == [theirs]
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
