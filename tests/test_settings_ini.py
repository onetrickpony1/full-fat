from pathlib import Path

from full_fat.jasp import BOM, KEY_ENABLED as KEY, Store, ini_get, ini_remove, ini_set

REAL = "[General]\naiEnabled=true\ncheckUpdates=true\nrecentFolders=/a, /b\nshowRSyntax=false\n\n[Other]\nrpcServerEnabled=false\n"


def test_get_only_general():
    assert ini_get(REAL, "rpcServerEnabled") is None
    assert ini_get(REAL, "recentFolders") == "/a, /b"
    assert ini_get('[General]\nrpcServerIp="10.0.0.1"\n', "rpcServerIp") == "10.0.0.1"


def test_set_inserts_sorted_and_keeps_rest():
    out = ini_set(REAL, "rpcServerEnabled", "true")
    assert out == REAL.replace("recentFolders=/a, /b\n", "recentFolders=/a, /b\nrpcServerEnabled=true\n")
    assert ini_get(out, "rpcServerEnabled") == "true"
    # setting again replaces, not duplicates
    again = ini_set(out, "rpcServerEnabled", "false")
    assert again.count("rpcServerEnabled") == 2 and ini_get(again, "rpcServerEnabled") == "false"


def test_set_keeps_crlf():
    text = REAL.replace("\n", "\r\n")
    out = ini_set(text, "rpcServerEnabled", "true")
    assert "\r\nrpcServerEnabled=true\r\n" in out and "\n" not in out.replace("\r\n", "")


def test_set_without_general_or_empty():
    assert ini_set("", "rpcServerEnabled", "true").splitlines() == ["[General]", "rpcServerEnabled=true"]
    out = ini_set("[Other]\nx=1\n", "rpcServerEnabled", "true")
    assert out.startswith("[General]\nrpcServerEnabled=true\n\n[Other]")


def test_remove():
    out = ini_remove(ini_set(REAL, "rpcServerEnabled", "true"), "rpcServerEnabled")
    assert out == REAL


def test_store_backup_set_remove(tmp_path):
    conf = tmp_path / "JASP" / "JASP.conf"
    conf.parent.mkdir()
    conf.write_text(REAL)
    s = Store("ini", "JASP", path=conf)
    assert s.exists() and not s.enabled()
    b = s.backup(tmp_path / "bk")
    s.set("rpcServerEnabled", True)
    assert s.enabled() and b.read_text() == REAL
    s.backup(tmp_path / "bk")  # a second backup never replaces the original
    assert b.read_text() == REAL
    s.remove("rpcServerEnabled")
    assert conf.read_text() == REAL
    assert Store.from_json(s.to_json()) == s


def test_store_creates_missing_file(tmp_path):
    s = Store("ini", "JASP", path=tmp_path / "new" / "JASP.ini")
    assert s.backup(tmp_path / "bk") is None
    s.set("rpcServerEnabled", True)
    assert s.enabled()


def test_store_keeps_crlf_symlink_and_mode(tmp_path):
    import os
    import pytest
    if os.name == "nt":
        pytest.skip("symlinks and file modes are POSIX here")
    real = tmp_path / "real" / "JASP.ini"
    real.parent.mkdir()
    real.write_bytes(b"[General]\r\nfoo=1\r\n")
    os.chmod(real, 0o640)
    link = tmp_path / "JASP.ini"
    link.symlink_to(real)
    s = Store("ini", "JASP", path=link)
    s.set("rpcServerEnabled", True)
    assert link.is_symlink() and real.read_bytes() == b"[General]\r\nfoo=1\r\nrpcServerEnabled=true\r\n"
    assert oct(real.stat().st_mode & 0o777) == "0o640"
    s.remove("rpcServerEnabled")
    assert real.read_bytes() == b"[General]\r\nfoo=1\r\n"


ODD = "[General]\naiCommonSystemPrompt=line one line two\x85three four\x0bfive\x1cx\naiEnabled=true\n"


def test_unicode_line_separators_stay_inside_values():
    out = ini_set(ODD, "rpcServerEnabled", "true")
    assert out == ODD.replace("aiEnabled=true\n", "aiEnabled=true\nrpcServerEnabled=true\n")
    assert ini_remove(out, "rpcServerEnabled") == ODD
    assert ini_get(ODD, "aiCommonSystemPrompt") == "line one line two\x85three four\x0bfive\x1cx"
    changed = ini_set(ODD, "aiEnabled", "false")
    assert changed == ODD.replace("aiEnabled=true", "aiEnabled=false")


def test_lone_cr_line_endings_kept():
    text = REAL.replace("\n", "\r")
    out = ini_set(text, "rpcServerEnabled", "true")
    assert out == text.replace("recentFolders=/a, /b\r", "recentFolders=/a, /b\rrpcServerEnabled=true\r")
    assert ini_remove(out, "rpcServerEnabled") == text


def test_bom_is_kept_and_does_not_hide_general():
    text = BOM + REAL
    assert ini_get(text, "recentFolders") == "/a, /b"
    out = ini_set(text, "rpcServerEnabled", "true")
    assert out == BOM + ini_set(REAL, "rpcServerEnabled", "true")
    assert out.count("[General]") == 1 and ini_get(out, "rpcServerEnabled") == "true"
    assert ini_set(out, "rpcServerEnabled", "false").count("[General]") == 1
    assert ini_remove(out, "rpcServerEnabled") == text
    crlf = text.replace("\n", "\r\n")
    assert ini_set(crlf, "rpcServerEnabled", "true").startswith(BOM + "[General]\r\n")


def test_bom_first_key_and_no_general():
    text = BOM + "rpcServerEnabled=false\n[General]\nx=1\n"
    assert ini_get(text, "rpcServerEnabled") == "false"
    out = ini_set(BOM + "[Other]\nx=1\n", "rpcServerEnabled", "true")
    assert out.startswith(BOM + "[General]\nrpcServerEnabled=true\n")


def test_mixed_line_endings_survive():
    text = "[General]\r\naiEnabled=true\nrecentFolders=/a\rshowRSyntax=false\r\n\n[Other]\nx=1\r\n"
    out = ini_set(text, "rpcServerEnabled", "true")
    assert out == text.replace("recentFolders=/a\r", "recentFolders=/a\rrpcServerEnabled=true\r\n")
    assert ini_remove(out, "rpcServerEnabled") == text
    assert ini_set(text, "aiEnabled", "false") == text.replace("aiEnabled=true", "aiEnabled=false")


def test_no_final_line_break_is_kept():
    text = "[General]\naiEnabled=true"
    assert ini_set(text, "aiEnabled", "false") == "[General]\naiEnabled=false"
    assert ini_set(text, "zz", "1") == "[General]\naiEnabled=true\nzz=1\n"


def test_general_section_matched_like_qt():
    for head in ("[general]", "[ General ]", "[GENERAL]", "  [General]  "):
        text = f"{head}\naiEnabled=true\n"
        out = ini_set(text, "rpcServerEnabled", "true")
        assert out == f"{head}\naiEnabled=true\nrpcServerEnabled=true\n"
        assert ini_get(out, "rpcServerEnabled") == "true"
        assert ini_remove(out, "rpcServerEnabled") == text


def test_invalid_utf8_round_trips(tmp_path):
    path = tmp_path / "jasp.conf"
    raw = b"[General]\naiCommonSystemPrompt=caf\xe9 \xff\nshowRSyntax=false\n"
    path.write_bytes(raw)
    Store("ini", "test", path=path).set(KEY, True)
    assert path.read_bytes() == raw.replace(b"showRSyntax", b"rpcServerEnabled=true\nshowRSyntax")
