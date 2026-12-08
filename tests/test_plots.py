import json
import os

import pytest

from full_fat import plots
from test_cli import env  # noqa: F401  (a fixture)

PNG = b"\x89PNG\r\n\x1a\n" + b"plot"


def jasp_temp(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    temp = tmp_path / "JASP" / "temp"
    (temp / "resources" / "3").mkdir(parents=True)
    (temp / "resources" / "3" / "_5.png").write_bytes(PNG + b"1")
    (temp / "resources" / "notes.txt").write_text("not a plot")
    folder = tmp_path / "Full Fat"
    folder.mkdir()
    return temp, folder


def test_copies_plots_into_the_chat_folder_at_the_same_path(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    c = plots.Copier([temp, tmp_path / "missing"], folder)
    assert c.sync() == ["resources/3/_5.png"]
    assert (folder / "plots" / "resources" / "3" / "_5.png").read_bytes() == PNG + b"1"
    assert not (folder / "plots" / "resources" / "notes.txt").exists()
    assert c.sync() == []  # unchanged: not copied again
    (temp / "resources" / "3" / "_5.png").write_bytes(PNG + b"22")  # JASP redraws the plot
    os.utime(temp / "resources" / "3" / "_5.png", ns=(1, 1))
    assert c.sync() == ["resources/3/_5.png"]
    assert (folder / "plots" / "resources" / "3" / "_5.png").read_bytes() == PNG + b"22"
    index = json.loads((folder / "plots" / plots.INDEX).read_text())
    assert list(index) == ["resources/3/_5.png"]


def test_never_replaces_a_file_full_fat_did_not_copy(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    mine = folder / "plots" / "resources" / "3" / "_5.png"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"my own picture")
    assert plots.Copier([temp], folder).sync() == []
    assert mine.read_bytes() == b"my own picture"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_never_writes_through_a_link(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (folder / "plots").symlink_to(elsewhere)
    assert plots.Copier([temp], folder).sync() == []
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_skips_links_and_files_that_are_not_png(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    secret = tmp_path / "secret.png"
    secret.write_bytes(PNG)
    (temp / "link.png").symlink_to(secret)
    (temp / "fake.png").write_text("not really a picture")
    assert plots.Copier([temp], folder).sync() == ["resources/3/_5.png"]


def test_uninstall_deletes_only_unchanged_copies(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    (temp / "resources" / "4").mkdir()
    (temp / "resources" / "4" / "_1.png").write_bytes(PNG + b"4")
    plots.Copier([temp], folder).sync()
    edited = folder / "plots" / "resources" / "4" / "_1.png"
    edited.write_bytes(PNG + b"edited by you")
    (folder / "plots" / "yours.txt").write_text("keep me")
    assert plots.clear(folder) == 1
    assert not (folder / "plots" / "resources" / "3").exists()
    assert edited.exists() and (folder / "plots" / "yours.txt").exists()
    edited.unlink()
    (folder / "plots" / "yours.txt").unlink()
    assert plots.clear(folder) == 0
    assert not (folder / "plots").exists()  # empty folders go too


def test_a_new_chat_keeps_the_copies_of_earlier_chats(tmp_path, monkeypatch):
    from full_fat import remote  # noqa: PLC0415
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    temp, folder = jasp_temp(tmp_path)
    plots.Copier([temp], folder).sync()
    (temp / "resources" / "3" / "_5.png").unlink()  # JASP has moved on; the earlier chat still links to the copy
    remote.watch(1, folder, [temp], 0, still_running=lambda: False, open_link=lambda u: None, sleep=lambda s: None)
    assert (folder / "plots" / "resources" / "3" / "_5.png").read_bytes() == PNG + b"1"


def test_a_copy_that_went_missing_is_made_again(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    c = plots.Copier([temp], folder)
    assert c.sync() == ["resources/3/_5.png"]
    (folder / "plots" / "resources" / "3" / "_5.png").unlink()
    assert c.sync() == ["resources/3/_5.png"]  # same plot, unchanged in JASP, copied again
    assert (folder / "plots" / "resources" / "3" / "_5.png").is_file()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_no_folders_are_made_through_a_linked_subfolder(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (folder / "plots").mkdir()
    (folder / "plots" / "resources").symlink_to(elsewhere, target_is_directory=True)
    assert plots.Copier([temp], folder).sync() == []
    assert list(elsewhere.iterdir()) == []  # not even the folder "3"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_never_writes_through_a_linked_temp_file(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    target = tmp_path / "target.txt"
    target.write_text("keep")
    dest = folder / "plots" / "resources" / "3"
    dest.mkdir(parents=True)
    (dest / "_5.png.full-fat-tmp").symlink_to(target)
    assert plots.Copier([temp], folder).sync() == []
    assert target.read_text() == "keep"


def test_an_interrupted_copy_is_replaced(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    dest = folder / "plots" / "resources" / "3"
    dest.mkdir(parents=True)
    (dest / "_5.png.full-fat-tmp").write_bytes(b"half")
    assert plots.Copier([temp], folder).sync() == ["resources/3/_5.png"]
    assert (dest / "_5.png").read_bytes() == PNG + b"1" and not (dest / "_5.png.full-fat-tmp").exists()


def test_uninstall_removes_the_plot_copies_and_the_folder(env):
    from full_fat import cli  # noqa: PLC0415
    from test_cli import setup_args  # noqa: PLC0415
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    temp, _ = jasp_temp(tmp_path / "j")
    plots.Copier([temp], tmp_path / "ws").sync()
    assert (tmp_path / "ws" / "plots" / "resources" / "3" / "_5.png").is_file()
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (tmp_path / "ws").exists()


def test_the_browser_helper_copies_plots_while_the_chat_runs(tmp_path, monkeypatch):
    from full_fat import remote  # noqa: PLC0415
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    temp, folder = jasp_temp(tmp_path)
    ticks = iter(range(4))

    def running():
        n = next(ticks)
        if n == 2:  # JASP draws a plot during the chat
            (temp / "resources" / "7").mkdir()
            (temp / "resources" / "7" / "_1.png").write_bytes(PNG + b"7")
        return n < 3
    remote.watch(1, folder, [temp], 0, still_running=running, open_link=lambda u: None, sleep=lambda s: None)
    assert (folder / "plots" / "resources" / "7" / "_1.png").is_file()
    assert (folder / "plots" / "resources" / "3" / "_5.png").is_file()


def test_two_chats_keep_each_others_index_entries(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    other = tmp_path / "JASP2" / "temp"
    (other / "2").mkdir(parents=True)
    (other / "2" / "b.png").write_bytes(PNG + b"b")
    a = plots.Copier([temp], folder)  # two chats in the same folder, started together
    b = plots.Copier([other, temp], folder)
    assert a.sync() == ["resources/3/_5.png"]
    assert sorted(b.sync()) == ["2/b.png", "resources/3/_5.png"]  # A's copy is Full Fat's: B may redo it
    (temp / "resources" / "4").mkdir()
    (temp / "resources" / "4" / "_1.png").write_bytes(PNG + b"4")
    assert a.sync() == ["resources/4/_1.png"]
    index = json.loads((folder / "plots" / plots.INDEX).read_text())
    assert sorted(index) == ["2/b.png", "resources/3/_5.png", "resources/4/_1.png"]
    (temp / "resources" / "4" / "_1.png").write_bytes(PNG + b"44")  # JASP redraws A's newest plot
    os.utime(temp / "resources" / "4" / "_1.png", ns=(1, 1))
    assert b.sync() == ["resources/4/_1.png"]  # B updates the copy A made
    assert sorted(p.relative_to(folder / "plots").as_posix() for p in plots.copies(folder)) == \
        [plots.INDEX, "2/b.png", "resources/3/_5.png", "resources/4/_1.png"]
    assert not (folder / "plots" / plots.LOCK).exists()


def test_a_failed_index_write_is_tried_again(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    blocker = folder / "plots" / (plots.INDEX + ".tmp")
    blocker.mkdir(parents=True)  # something that is not a file where the index is written first
    c = plots.Copier([temp], folder)
    assert c.sync() == ["resources/3/_5.png"]  # the copy is made, the index write fails quietly
    assert not (folder / "plots" / plots.INDEX).exists() and c.problem is None
    blocker.rmdir()
    assert c.sync() == []
    assert list(json.loads((folder / "plots" / plots.INDEX).read_text())) == ["resources/3/_5.png"]
    assert c.problem is None


def test_an_index_that_keeps_failing_is_reported_once(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    (folder / "plots" / (plots.INDEX + ".tmp")).mkdir(parents=True)
    c = plots.Copier([temp], folder)
    for _ in range(plots.SAVE_TRIES - 1):
        c.sync()
    assert c.problem is None
    c.sync()
    assert "could not update its list" in c.problem and "uninstall" in c.problem


def test_the_index_waits_for_another_chats_lock_and_clears_a_stale_one(tmp_path, monkeypatch):
    temp, folder = jasp_temp(tmp_path)
    monkeypatch.setattr(plots, "LOCK_WAIT", 0.05)
    lock = folder / "plots" / plots.LOCK
    lock.parent.mkdir()
    lock.write_text("")  # another chat is writing the index
    c = plots.Copier([temp], folder)
    assert c.sync() == ["resources/3/_5.png"]
    assert not (folder / "plots" / plots.INDEX).exists() and lock.exists()  # not written over its lock
    os.utime(lock, (1, 1))  # that chat stopped while writing long ago
    c.sync()
    assert list(json.loads((folder / "plots" / plots.INDEX).read_text())) == ["resources/3/_5.png"]
    assert not lock.exists()


def test_the_browser_link_opens_even_when_the_index_cannot_be_written(tmp_path, monkeypatch):
    from full_fat import remote  # noqa: PLC0415
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    temp, folder = jasp_temp(tmp_path)
    (folder / "plots" / (plots.INDEX + ".tmp")).mkdir(parents=True)
    ticks = iter(range(5))

    def running():
        n = next(ticks)
        if n == 2:  # Remote Control connects after the first copies
            (tmp_path / "cfg" / "sessions").mkdir(parents=True)
            (tmp_path / "cfg" / "sessions" / "1.json").write_text(
                json.dumps({"pid": 1, "bridgeSessionId": "session_01GJRQ6enC4B5E8duDNG3uJ2"}))
        return n < 4
    opened, state = [], {}
    assert remote.watch(1, folder, [temp], 0, still_running=running, open_link=lambda u: opened.append(u) or True,
                        sleep=lambda s: None, state=state) == "https://claude.ai/code/session_01GJRQ6enC4B5E8duDNG3uJ2"
    assert opened and "could not update its list" in state["problem"]


def test_uninstall_goes_on_while_another_chat_holds_the_list(tmp_path, monkeypatch):
    temp, folder = jasp_temp(tmp_path)
    monkeypatch.setattr(plots, "LOCK_WAIT", 0.05)
    plots.Copier([temp], folder).sync()
    (folder / "plots" / "resources" / "3" / "_5.png").write_bytes(PNG + b"yours")  # changed: stays listed
    (folder / "plots" / plots.LOCK).write_text("another chat")  # that chat is writing the list right now
    assert plots.clear(folder) == 0  # no error
    assert (folder / "plots" / plots.LOCK).read_text() == "another chat"


def test_uninstall_clears_what_a_stopped_chat_left_while_writing_the_list(env):
    from full_fat import cli  # noqa: PLC0415
    from test_cli import setup_args  # noqa: PLC0415
    tmp_path, conf = env
    cli.main(setup_args(tmp_path, conf))
    temp, _ = jasp_temp(tmp_path / "j")
    folder = tmp_path / "ws"
    plots.Copier([temp], folder).sync()
    for name in (plots.LOCK, plots.INDEX + ".tmp"):  # the chat stopped halfway through a write, long ago
        (folder / "plots" / name).write_text("left over")
        os.utime(folder / "plots" / name, (1, 1))
    assert set(plots.leftovers(folder / "plots")) <= set(plots.copies(folder))  # not counted as your files
    assert len(plots.copies(folder)) == 4
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not folder.exists()


def test_a_recent_lock_is_not_counted_as_left_over(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    plots.Copier([temp], folder).sync()
    (folder / "plots" / plots.LOCK).write_text("busy")
    assert plots.leftovers(folder / "plots") == []


def b_saw_stale(lock, old, monkeypatch):
    """Chat B looked at the stale lock (content "crashed") just before chat A cleared it and took a new one. The
    new lock reuses the stale one's file number and looks just as old, as can happen on ext4 and tmpfs: only
    the content tells them apart."""
    os.utime(lock, ns=(old.st_mtime_ns, old.st_mtime_ns))
    reused = lock.lstat()  # A's lock, with the stale lock's time
    real = plots.Copier._look
    calls = []

    def look(path):
        calls.append(path)
        return (reused, b"crashed") if len(calls) == 1 else real(path)
    monkeypatch.setattr(plots.Copier, "_look", staticmethod(look))


def test_only_one_chat_clears_a_stale_lock_and_nobody_removes_anothers_lock(tmp_path, monkeypatch):
    temp, folder = jasp_temp(tmp_path)
    (folder / "plots").mkdir()
    lock = folder / "plots" / plots.LOCK
    lock.write_text("crashed")
    os.utime(lock, (1, 1))
    a, b = plots.Copier([], folder), plots.Copier([], folder)
    old = lock.lstat()
    token = a._lock()  # A clears the stale lock and takes it
    assert lock.read_text() == token
    # B looked at the stale lock just before and now tries to clear it: A's live lock must survive
    b_saw_stale(lock, old, monkeypatch)
    b._clear_stale(lock)
    assert lock.read_text() == token  # put back
    b._unlock("not B's token")
    assert lock.read_text() == token  # B never deletes a lock it does not hold
    a._unlock(token)
    assert not lock.exists()
    assert [p.name for p in (folder / "plots").iterdir()] == []  # no renamed files left


def test_a_pending_entry_does_not_bring_back_an_older_copy(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    a = plots.Copier([temp], folder)
    (folder / "plots").mkdir()
    (folder / "plots" / (plots.INDEX + ".tmp")).mkdir()
    a.sync()  # A copied, but its list write failed
    (folder / "plots" / (plots.INDEX + ".tmp")).rmdir()
    (folder / "plots" / "resources" / "3" / "_5.png").unlink()  # the copy went missing
    (temp / "resources" / "3" / "_5.png").write_bytes(PNG + b"new")
    os.utime(temp / "resources" / "3" / "_5.png", ns=(1, 1))
    b = plots.Copier([temp], folder)
    assert b.sync() == ["resources/3/_5.png"]  # B makes it again from the newer plot and lists it
    newer = json.loads((folder / "plots" / plots.INDEX).read_text())
    a.seen.clear()
    a.sources = []
    a.sync()  # A's list write now works: it must not write its older entry over B's
    assert json.loads((folder / "plots" / plots.INDEX).read_text()) == newer


def test_clearing_stale_locks_is_bounded_where_a_rename_makes_a_new_file(tmp_path, monkeypatch):
    import shutil  # noqa: PLC0415
    import threading  # noqa: PLC0415
    temp, folder = jasp_temp(tmp_path)
    (folder / "plots").mkdir()
    lock = folder / "plots" / plots.LOCK
    lock.write_text("crashed")
    os.utime(lock, (1, 1))
    monkeypatch.setattr(plots, "LOCK_WAIT", 0.2)

    def copy_rename(a, b):  # some drives give a renamed file a new identity: it looks like a live lock
        shutil.copy2(a, b)
        os.unlink(a)
    monkeypatch.setattr(plots.os, "rename", copy_rename)
    result = {}

    def take():
        try:
            plots.Copier([], folder)._lock()
            result["r"] = "got"
        except OSError as e:
            result["r"] = type(e).__name__
    t = threading.Thread(target=take, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive() and result["r"] == "FileExistsError"  # gives up like for a held lock


def test_a_live_lock_is_put_back_where_the_drive_has_no_hard_links(tmp_path, monkeypatch):
    temp, folder = jasp_temp(tmp_path)
    (folder / "plots").mkdir()
    lock = folder / "plots" / plots.LOCK
    lock.write_text("crashed")
    os.utime(lock, (1, 1))
    a, b = plots.Copier([], folder), plots.Copier([], folder)
    old = lock.lstat()
    token = a._lock()
    b_saw_stale(lock, old, monkeypatch)

    def no_link(*args):
        raise OSError(1, "Operation not permitted")
    monkeypatch.setattr(plots.os, "link", no_link)
    monkeypatch.setattr(plots, "LOCK_WAIT", 0.05)
    b._clear_stale(lock)
    assert lock.read_text() == token  # put back by renaming
    os.utime(lock, None)
    with pytest.raises(FileExistsError):
        b._lock()  # A still holds it
    a._unlock(token)
    assert [p.name for p in (folder / "plots").iterdir()] == []


def test_leftovers_count_before_the_first_list_and_set_aside_locks(tmp_path):
    temp, folder = jasp_temp(tmp_path)
    (folder / "plots").mkdir()
    lock = folder / "plots" / plots.LOCK
    lock.write_text("crashed during the first list write")
    aside = folder / "plots" / (plots.LOCK + ".0123456789abcdef.stale")
    aside.write_text("set aside, then that chat stopped")
    for p in (lock, aside):
        os.utime(p, (1, 1))
    assert set(plots.copies(folder)) == {lock, aside}  # not counted as your files
    plots.clear(folder)
    assert not (folder / "plots").exists()
