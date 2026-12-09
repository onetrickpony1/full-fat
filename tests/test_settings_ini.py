from pathlib import Path

from full_fat.jasp import BOM, KEY_ENABLED as KEY, Store, ini_get, ini_remove, ini_set

REAL = "[General]\naiEnabled=true\ncheckUpdates=true\nrecentFolders=/a, /b\nshowRSyntax=false\n\n[Other]\nrpcServerEnabled=false\n"


def test_get_only_general():
    assert ini_get(REAL, "rpcServerEnabled") is None
    assert ini_get(REAL, "aiEnabled") == "true"
    assert ini_get(REAL, "recentFolders") == ""  # a list for Qt, not text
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
    assert ini_get(text, "aiEnabled") == "true"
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


# What Qt 6.12's QSettings(IniFormat) reads for rpcServerEnabled in each file (checked with a small Qt program,
# 2026-12-08): (file, Full Fat's text, on for JASP)
QT_READS = [
    ("rpcServerEnabled=false\n[General]\nfoo=1\n", "false", False),           # above any section: General
    ("rpcServerEnabled=true\n[General]\nrpcServerEnabled=false\n", "false", False),  # the last one wins
    ("[General]\nrpcServerEnabled=false\nrpcServerEnabled=true\n", "true", True),
    ("[General] ;note\nrpcServerEnabled=true\n", "true", True),
    ("[General]\nrpcServerEnabled=true ; I want this on\n", "true", True),    # ";" starts a comment
    ('[General]\nrpcServerEnabled="fa;lse"\n', "fa;lse", True),              # not inside quotes
    ("[General]\nrpcServerEnabled=yes\n", "yes", True),                      # toBool: only "", 0, false are off
    ("[General]\nrpcServerEnabled=FALSE\n", "FALSE", False),
    ("[General]\nrpcServerEnabled=00\n", "00", True),
    ("[General]\nrpcServerEnabled= 0 \n", "0", False),
    ("[General]\nrpcServerEnabled=a, b\n", "", False),                       # a list
    ("[General]\nrpcServerEnabled=@Invalid()\n", "", False),
    ("[General]\nrpcServerEnabled=\\x30\n", "0", False),
    ("[General]\nrpcServerEnabled=tr\\\nue\n", "true", True),                # "\" joins the next line
    ("[General]\nrpcServer%45nabled=true\n", "true", True),
    ("[AI]\nrpcServerEnabled=true\n[%General]\nrpcServerEnabled=true\n", None, False),
    ("[General]\n;rpcServerEnabled=true\n#rpcServerEnabled=true\n", None, False),
    ('[General]\nx="a\n[AI]\nrpcServerEnabled=true\n"\n', None, False),     # inside x's quoted value
    ("[]\nrpcServerEnabled=true\n", None, False),
    # a byte order mark (U+FEFF) at the start of a key, section name or value is dropped, nowhere else
    ("[General]\n\ufeffrpcServerEnabled=true\n", "true", True),
    ("[General]\n \ufeffrpcServerEnabled=true\n", "true", True),
    ("[General]\nrpcServerEnabled=\ufefffalse\n", "false", False),
    ('[General]\nrpcServerEnabled="\ufeff0"\n', "0", False),
    ("[General]\n\ufeff rpcServerEnabled=true\n", None, False),   # the key is " rpcServerEnabled"
    ("[General]\nrpc\ufeffServerEnabled=true\n", None, False),
    ("[General]\n%72\ufeffpcServerEnabled=true\n", None, False),
    ("[\ufeffGeneral]\nrpcServerEnabled=true\n", None, False),    # the section "General/"
    ("\ufeff\ufeff[General]\nrpcServerEnabled=true\n", "true", True),  # no header: a key above any section
]


def test_reads_like_qt():
    from full_fat.jasp import qt_bool
    for text, value, on in QT_READS:
        assert ini_get(text, KEY) == value, text
        assert qt_bool(ini_get(text, KEY)) is on, text


def test_set_and_remove_change_every_line_qt_reads():
    for text, _, _ in QT_READS:
        for v in ("true", "false"):
            out = ini_set(text, KEY, v)
            assert ini_get(out, KEY) == v, text
        gone = ini_remove(text, KEY)
        assert ini_get(gone, KEY) is None, text
    out = ini_set("rpcServerEnabled=false\n[General]\nfoo=1\n", KEY, "true")
    assert out == "rpcServerEnabled=true\n[General]\nfoo=1\n"
    out = ini_set("[General]\nrpcServerEnabled=false\nfoo=1\nrpcServerEnabled=false\n", KEY, "true")
    assert out == "[General]\nfoo=1\nrpcServerEnabled=true\n"
    assert ini_set("[General] ;note\nfoo=1\n", KEY, "true") == "[General] ;note\nfoo=1\nrpcServerEnabled=true\n"
    assert ini_set("[General]\nrpcServerEnabled=no ; mine\n", KEY, "false") == \
        "[General]\nrpcServerEnabled=false ; mine\n"
    assert ini_remove("x=1\n[General]\nrpcServerEnabled=1\n[AI]\ny=2\n[general]\nrpcServerEnabled=0\n", KEY) == \
        "x=1\n[General]\n[AI]\ny=2\n[general]\n"


def test_keys_ignore_case_on_windows_only(monkeypatch):
    from full_fat import jasp
    text = "[General]\nRPCSERVERENABLED=true\n"
    monkeypatch.setattr(jasp, "FOLD_CASE", False)  # as on Linux and macOS
    assert ini_get(text, KEY) is None
    monkeypatch.setattr(jasp, "FOLD_CASE", True)
    assert ini_get(text, KEY) == "true"
    assert ini_get(ini_set(text, KEY, "false"), KEY) == "false"


def test_a_change_that_would_read_back_wrong_is_refused(monkeypatch):
    import pytest
    from full_fat import jasp
    with pytest.raises(jasp.SettingsNotUnderstood):
        jasp._checked("[General]\nx=1\n", "[General]\nx=2\nrpcServerEnabled=true\n", KEY, "true")
    with pytest.raises(jasp.SettingsNotUnderstood):
        jasp._checked("[General]\nx=1\n", "[General]\nx=1\nrpcServerEnabled=false\n", KEY, "true")
    # an insert that goes wrong falls back to a line of its own at the top, which Qt reads as General
    monkeypatch.setattr(jasp, "_ini_insert", lambda text, key, value: text)
    assert ini_set("[AI]\nx=1\n", KEY, "true") == "rpcServerEnabled=true\n[AI]\nx=1\n"


def test_store_puts_the_file_back_when_it_reads_back_wrong(tmp_path, monkeypatch):
    import pytest
    from full_fat import jasp
    conf = tmp_path / "JASP.conf"
    conf.write_text("[General]\nrpcServerEnabled=true\nfoo=1\n")
    real = jasp._atomic_write
    calls = []

    def mangled(path, text):  # something else changes the file as it is written
        calls.append(text)
        real(path, text.replace("foo=1", "foo=2") if len(calls) == 1 else text)
    monkeypatch.setattr(jasp, "_atomic_write", mangled)
    with pytest.raises(jasp.SettingsNotUnderstood):
        Store("ini", "JASP", path=conf).set(KEY, False)
    assert conf.read_text() == "[General]\nrpcServerEnabled=true\nfoo=1\n"


def test_launch_cycle_with_the_key_above_general(tmp_path):
    """The key above [General] was read as off while Qt read the added line as on, and the connection stayed
    on after the launch (#23)."""
    from full_fat import link
    conf = tmp_path / "JASP.conf"
    conf.write_text("rpcServerEnabled=false\n[General]\nfoo=1\n")
    store = Store("ini", "JASP", path=conf)
    assert link.switch_on(store) is True
    assert conf.read_text().count(KEY) == 1
    link.switch_off(store)
    assert conf.read_text() == "rpcServerEnabled=false\n[General]\nfoo=1\n" and not link.left_on(store)


def test_on_in_any_form_qt_reads_is_the_users_own(tmp_path):
    from full_fat import link
    for value in ("yes", "true ; I want this on", "1", "True"):
        conf = tmp_path / f"{len(value)}.conf"
        conf.write_text(f"[General]\nrpcServerEnabled={value}\n")
        store = Store("ini", "JASP", path=conf)
        assert link.users_own(link.remember(store)), value
        assert link.switch_off(store) is False and store.enabled()


def test_qt_binary_form_counts_as_on(tmp_path):
    """@Variant(...) and @DateTime(...) are Qt's binary form, which Full Fat doesn't decode: on, so it is
    switched off after a launch, and never the user's own."""
    from full_fat import jasp, link
    for value in ("@Variant(\\0\\0\\0\\x1\\0\\x1)", "@DateTime(x)"):
        text = f"[General]\nrpcServerEnabled={value}\n"
        assert jasp.ini_enabled(text, KEY) and ini_get(text, KEY) == ""
        conf = tmp_path / f"{len(value)}.conf"
        conf.write_text(text)
        store = Store("ini", "JASP", path=conf)
        assert store.enabled() and not link.users_own(link.remember(store))
        assert link.switch_on(store) and jasp.ini_get(conf.read_text(), KEY) == "true"
        link.switch_off(store)
        assert jasp.ini_get(conf.read_text(), KEY) == "false" and not store.enabled()
    assert not jasp.ini_enabled("[General]\nrpcServerEnabled=@Rect(1 2 3 4)\n", KEY)


def test_taking_out_the_first_line_never_makes_a_byte_order_mark_the_files():
    text = "rpcServerEnabled=false\n\ufeff rpcServerEnabled=1\n[General]\nrpcServerEnabled=0\n"
    out = ini_remove(text, KEY)
    assert ini_get(out, KEY) is None and ini_get(out, " rpcServerEnabled") == "1"
