import sys
from pathlib import Path

from full_fat import jasp


class FakeReg:
    """Enough of winreg for the detection code. tree: {(root, path): {"keys": [...], "values": {...}}}"""
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, tree):
        self.tree = {(r, p.lower()): v for (r, p), v in tree.items()}

    class _Key:
        def __init__(self, node):
            self.node = node

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, root, path):
        node = self.tree.get((root, path.lower()))
        if node is None:
            raise OSError("no key")
        return self._Key(node)

    def EnumKey(self, key, i):
        keys = key.node.get("keys", [])
        if i >= len(keys):
            raise OSError("no more")
        return keys[i]

    def QueryValueEx(self, key, name):
        if name not in key.node.get("values", {}):
            raise OSError("no value")
        return key.node["values"][name], 1


ENV = {"APPDATA": r"C:\Users\me\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\me\AppData\Local"}


def test_msix_store_package():
    reg = FakeReg({("HKCU", jasp.APPMODEL): {"keys": [
        "Microsoft.Something_1.0.0.0_x64__abc",
        "45842JASP.JASP_0.98.1.0_x64__mmd5dc4ns5ztr",
        "45842JASP.JASP_0.98.8.0_x64__mmd5dc4ns5ztr",
    ]}})
    assert jasp.msix_packages(reg)[0] == ("45842JASP.JASP", "0.98.8.0", "45842JASP.JASP_mmd5dc4ns5ztr")
    j = jasp.detect_windows(ENV, reg=reg, home=Path(r"C:\Users\me"))
    assert j.flavour == "msix" and j.version == "0.98.8.0"
    first = str(j.stores[0].path).replace("\\", "/")
    assert first.endswith("Packages/45842JASP.JASP_mmd5dc4ns5ztr/LocalCache/Roaming/JASP-Stats-MSIX/JASPDesktop.ini")
    assert str(j.plot_dirs[0]).replace("\\", "/").endswith(
        "LocalCache/Local/JASP-Stats-MSIX/JASPDesktop/temp")
    assert j.open_cmd == ["explorer.exe", r"shell:AppsFolder\45842JASP.JASP_mmd5dc4ns5ztr!JASP"]


def test_msi_install_and_policy():
    sub = jasp.UNINSTALL + r"\{GUID-1}"
    reg = FakeReg({
        ("HKLM", jasp.UNINSTALL): {"keys": ["{GUID-1}", "Other"]},
        ("HKLM", sub): {"values": {"DisplayName": "JASP", "DisplayVersion": "0.99.0.0",
                                    "InstallLocation": r"C:\Program Files\JASP"}},
        ("HKLM", jasp.UNINSTALL + r"\Other"): {"values": {"DisplayName": "JASPer tools", "DisplayVersion": "1"}},
        ("HKCU", r"Software\Policies\JASP"): {"values": {"rpcServerEnabled": "false"}},
    })
    assert jasp.msi_installs(reg) == [("0.99.0.0", r"C:\Program Files\JASP")]
    j = jasp.detect_windows(ENV, reg=reg, home=Path(r"C:\Users\me"))
    assert j.flavour == "msi" and j.version == "0.99.0.0"
    assert str(j.stores[0].path).replace("\\", "/").endswith("Roaming/JASP/JASP.ini")
    assert str(j.plot_dirs[0]).replace("\\", "/").endswith("Local/JASP/JASP/temp")
    assert any("organisation" in n for n in j.notes)


def test_nothing_installed(tmp_path):
    j = jasp.detect_windows({"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}, reg=FakeReg({}), home=tmp_path)
    assert not j.found


def test_zip_copy_found_by_settings(tmp_path):
    (tmp_path / "JASP").mkdir()
    (tmp_path / "JASP" / "JASP.ini").write_text("[General]\n")
    j = jasp.detect_windows({"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}, reg=FakeReg({}), home=tmp_path)
    assert j.found and j.flavour == "zip" and j.version is None


def test_tasklist():
    out = '"System","4","Services","0","1,234 K"\n"JASPDesktop.exe","9000","Console","1","300,000 K"\n'
    assert jasp.parse_tasklist(out)
    assert not jasp.parse_tasklist('"notepad.exe","1","Console","1","1 K"\n')
    assert not jasp.parse_tasklist("INFO: No tasks are running which match the specified criteria.")


def _both(tmp_path, with_exe: bool):
    """A Store (MSIX) JASP 0.98.8 the user has opened, and a newer installed (MSI) JASP 0.99.0 not opened yet."""
    appdata, local, prog = tmp_path / "Roaming", tmp_path / "Local", tmp_path / "Program Files" / "JASP"
    prog.mkdir(parents=True)
    if with_exe:
        (prog / "JASPDesktop.exe").write_bytes(b"MZ")
    family = "45842JASP.JASP_mmd5dc4ns5ztr"
    msix_ini = local / "Packages" / family / "LocalCache" / "Roaming" / "JASP-Stats-MSIX" / "JASPDesktop.ini"
    msix_ini.parent.mkdir(parents=True)
    msix_ini.write_text("[General]\nrpcServerEnabled=false\n")
    sub = jasp.UNINSTALL + r"\{GUID-1}"
    reg = FakeReg({
        ("HKCU", jasp.APPMODEL): {"keys": ["45842JASP.JASP_0.98.8.0_x64__mmd5dc4ns5ztr"]},
        ("HKLM", jasp.UNINSTALL): {"keys": ["{GUID-1}"]},
        ("HKLM", sub): {"values": {"DisplayName": "JASP", "DisplayVersion": "0.99.0.0", "InstallLocation": str(prog)}},
    })
    j = jasp.detect_windows({"APPDATA": str(appdata), "LOCALAPPDATA": str(local)}, reg=reg, home=tmp_path)
    return j, appdata / "JASP" / "JASP.ini", msix_ini, prog


def test_both_installed_switches_the_setting_of_the_jasp_it_opens(tmp_path):
    j, msi_ini, msix_ini, prog = _both(tmp_path, with_exe=True)
    assert j.flavour == "msi" and j.version == "0.99.0.0"
    assert j.open_cmd == [str(prog / "JASPDesktop.exe")]
    # The MSI JASP's settings don't exist yet, but they are the ones the opened JASP reads
    assert j.write_store().path == msi_ini
    assert all(s.path != msix_ini for s in j.stores)


def test_both_installed_without_the_msi_program_opens_and_switches_the_store_jasp(tmp_path):
    j, msi_ini, msix_ini, _ = _both(tmp_path, with_exe=False)
    assert j.flavour == "msix" and j.version == "0.98.8.0"
    assert j.open_cmd == ["explorer.exe", r"shell:AppsFolder\45842JASP.JASP_mmd5dc4ns5ztr!JASP"]
    assert j.write_store().path == msix_ini
    assert all(s.path != msi_ini for s in j.stores)


def test_msi_without_its_program_still_uses_its_own_settings(tmp_path):
    sub = jasp.UNINSTALL + r"\{GUID-1}"
    reg = FakeReg({("HKLM", jasp.UNINSTALL): {"keys": ["{GUID-1}"]},
                   ("HKLM", sub): {"values": {"DisplayName": "JASP", "DisplayVersion": "0.99.0.0"}}})
    j = jasp.detect_windows({"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}, reg=reg, home=tmp_path)
    assert j.flavour == "msi" and j.open_cmd is None
    assert j.write_store().path == tmp_path / "JASP" / "JASP.ini"


def test_program_text_that_cant_be_decoded_is_no_crash():
    """tasklist writes process names in the console's code page; a byte Python can't decode must not crash."""
    r = jasp.run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'M\\x81ller.exe\\n')"])
    assert r is not None and r.returncode == 0 and r.stdout.startswith("M")


# ---- MSIX package versions are not JASP's versions (JASP's AppxManifest-*.xml.in, CMake JASP_VERSION_MSIX_*)

def test_msix_jasp_version_per_package():
    f = jasp.msix_jasp_version
    store, other = "45842JASP.JASP", "JASP.STANDALONE"
    assert f(store, "0.98.10.0") == "0.98.0"
    assert f(store, "0.98.11.0") == "0.98.1"
    assert f(store, "0.98.185.0") == "0.98.8"
    assert f(store, "0.99.10.0") == "0.99.0"
    assert f(store, "0.99.110.0") == "0.99.10"        # from 0.99 nothing is a postfix
    assert f(other, "0.98.85.0") == "0.98.8"
    assert f(other, "0.98.0.0") == "0.98.0"
    assert f("45842JASP.JASPBeta", "0.99.3.0") == "0.99.3"
    assert f(store, "0.98.8.0") == "0.98.8.0"         # no leading 1: not a Store number, left alone
    assert f(store, "weird") == "weird"


def test_msix_refs_end_to_end():
    from full_fat import prompts
    for name, pkg, ref in [("45842JASP.JASP", "0.98.10.0", "v0.98.0"), ("45842JASP.JASP", "0.98.185.0", "v0.98.8"),
                           ("45842JASP.JASP", "0.99.10.0", "v0.99.0"), ("JASP.STANDALONE", "0.98.85.0", "v0.98.8")]:
        assert prompts.candidate_refs(jasp.msix_jasp_version(name, pkg))[0] == ref


def _fake_pe(version=(0, 98, 8, 0)):
    """A tiny PE file with one .rsrc section holding a VS_VERSIONINFO (RT_VERSION) resource."""
    import struct
    ms, ls = (version[0] << 16) | version[1], (version[2] << 16) | version[3]
    info = b"\0" * 8 + struct.pack("<IIIIIIIII", 0xFEEF04BD, 0x10000, ms, ls, ms, ls, 0, 0, 0)
    dirnode = lambda off: struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", *off)
    rsrc = (dirnode((16, 0x80000000 | 24)) + dirnode((1, 0x80000000 | 48)) + dirnode((0x409, 72))
            + struct.pack("<IIII", 0x1000 + 88, len(info), 0, 0))
    rsrc += b"\0" * (88 - len(rsrc)) + info
    # data directory 2 sits 16 bytes after directory 0
    opt = bytearray(struct.pack("<H", 0x20B).ljust(112 + 16 + 8, b"\0"))
    struct.pack_into("<II", opt, 112 + 16, 0x1000, len(rsrc))
    coff = struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, len(opt), 0)
    sec = struct.pack("<8sIIIIIIHHI", b".rsrc", len(rsrc), 0x1000, len(rsrc), 0x400, 0, 0, 0, 0, 0)
    head = b"MZ" + b"\0" * 0x3A + struct.pack("<I", 0x40) + b"PE\0\0" + coff + bytes(opt) + sec
    return head.ljust(0x400, b"\0") + rsrc


def test_pe_file_version(tmp_path):
    exe = tmp_path / "JASPDesktop.exe"
    exe.write_bytes(_fake_pe((0, 98, 8, 0)))
    assert jasp.pe_file_version(exe) == "0.98.8.0"
    exe.write_bytes(b"not a program")
    assert jasp.pe_file_version(exe) is None
    assert jasp.pe_file_version(tmp_path / "missing.exe") is None


def test_msix_version_from_exe_and_fallback(tmp_path):
    full = "45842JASP.JASP_0.98.185.0_x64__mmd5dc4ns5ztr"
    folder = tmp_path / "pkg"
    folder.mkdir()
    (folder / "JASPDesktop.exe").write_bytes(_fake_pe((0, 98, 8, 0)))

    def reg(root):
        return FakeReg({("HKCU", jasp.APPMODEL): {"keys": [full]},
                        ("HKCU", jasp.APPMODEL + "\\" + full): {"values": {"PackageRootFolder": str(root)}}})
    assert jasp.msix_packages(reg(folder))[0][1] == "0.98.8.0"
    assert jasp.msix_packages(reg(tmp_path / "gone"))[0][1] == "0.98.8"     # no exe: worked out from the package
    (folder / "JASPDesktop.exe").write_bytes(_fake_pe((1, 2, 3, 0)))         # a resource that doesn't fit is ignored
    assert jasp.msix_packages(reg(folder))[0][1] == "0.98.8"
