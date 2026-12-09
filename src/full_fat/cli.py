"""full-fat: chat with Claude or ChatGPT about your JASP analyses, using the subscription you already pay for."""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
from pathlib import Path

from . import __version__, apps, connector, jasp, launcher, link, plots, prompts, remote, state, workspace
from .ui import UI, keep, waiting

GITHUB = "https://github.com/onetrickpony1/full-fat"


# ---------------------------------------------------------------------------- shared steps

AUTO = "auto"  # --jasp-version auto: forget a saved version and use the one found


def _detect_saved(settings_file: str | None, typed: str | None, st: dict,
                  setup: bool = False) -> tuple[jasp.Jasp, str | None]:
    """JASP, and the version a person set (typed now or saved earlier) that was used for it, if any."""
    auto = (typed or "").lower() == AUTO
    used = None if auto else typed or st.get("jasp_version_set")
    j = jasp.detect(settings_file, used)
    legacy = st.get("jasp_version") if "jasp_version_set" not in st and not auto and not used else None
    if legacy:
        old, now = jasp.parse_version(legacy), jasp.parse_version(j.version)
        # Setup is stricter: a 0.1.0 setup passed a version below the minimum only with a typed value.
        if old and (now is None or old > now) and (not setup or j.version_ok() is False):
            j.version, used = legacy, legacy
    return j, used


def detect_saved(settings_file: str | None, typed: str | None, st: dict) -> jasp.Jasp:
    """Detect JASP afresh. Only a version the user typed (now, or saved at setup) wins over what is found.
    A state from Full Fat 0.1.0 has the version under "jasp_version" (found or typed, no way to tell): it counts
    only when it is newer than what is found, as with a Flatpak that reports an older version than it is."""
    return _detect_saved(settings_file, typed, st)[0]


def find_jasp(a, ui: UI, st: dict | None = None) -> jasp.Jasp | None:
    while True:
        st = st or {}
        j, used = _detect_saved(a.settings_file, a.jasp_version, st, setup=True)
        if j.found:
            if used and used != a.jasp_version:
                when = "saved by an older Full Fat" if "jasp_version_set" not in st else "as you set earlier"
                ui.say(f"  Using JASP version {used}, {when}. "
                       f"Run setup with --jasp-version {AUTO} to use the version Full Fat finds instead.")
            a.legacy_version = None
            if used and (used == a.jasp_version or "jasp_version_set" in st):
                a.jasp_version = used  # only a version typed, now or at an earlier setup, is saved as typed
            elif used:
                a.legacy_version = used  # from Full Fat 0.1.0: stays under its old key, which drops away later
            return j
        ui.problem("Full Fat could not find JASP on this computer.")
        ui.say(f"  Download JASP from {jasp.DOWNLOAD_URL} , install it and open it once.")
        if not ui.enter("Press Enter when JASP is installed (or Ctrl+C to stop)."):
            return None


def check_version(j: jasp.Jasp, ui: UI) -> bool:
    ok = j.version_ok()
    need = prompts.version_string(jasp.MIN_VERSION)
    if ok is False:
        ui.problem(f"This JASP reports version {j.version}. Full Fat needs JASP {need} or newer, "
                   "which has the connection for AI apps.")
        ui.say(f"  Download the newest JASP from {jasp.DOWNLOAD_URL} , install it, then run this again.")
        return False
    if ok is None:
        ui.say(f"  Full Fat could not tell which JASP version this is. It needs JASP {need} or newer "
               "and will use the newest JASP instructions.")
    else:
        ui.ok(f"JASP found (it reports version {j.version}; use --jasp-version if that is wrong).")
    for n in j.notes:
        ui.say("  " + n)
    return True


GRACE = 15  # seconds JASP may take to show up as running after Full Fat opens it


def quit_hint() -> str:
    return "press Cmd+Q in JASP" if sys.platform == "darwin" else "close its window"


def prepare_link(j: jasp.Jasp, ui: UI, folder: Path | None = None) -> bool:
    """Setup's part: back up JASP's settings, note the original value, and leave the setting off. The chat folder
    (default: ~/Full Fat) and the old setup.sh's ~/JASP-AI are checked for that script, which switched the setting
    on for good and kept no record."""
    folders = [folder or state.default_workspace(), Path.home() / workspace.OLD_SCRIPT_DIR]
    store = j.write_store()
    if store is None:
        ui.problem("Full Fat could not find JASP's settings.")
        ui.say("  Run Full Fat again after opening and closing JASP once.")
        return False
    with link.LaunchLock() as launch:
        try:
            mine = launch.acquire()
        except OSError as e:
            _records_problem(ui, e)
            return False
        if not mine:  # the setting is on only while that launch opens JASP, and it switches it off again
            ui.ok("Full Fat is opening JASP in another window right now. JASP's connection for chats is switched "
                  "off again when JASP has started.")
            return True
        return _prepare_link(store, ui, folders)


def _prepare_link(store: jasp.Store, ui: UI, folders: list[Path]) -> bool:
    try:
        old_script = link.record(store) is None and store.enabled() and \
            any(workspace.made_by_old_script(f) for f in folders)
        if old_script:  # not the user's own: setup.sh left it on
            link.remember(store, previous=None)
        rec = link.refresh(store, link.remember(store))
        if link.users_own(rec):
            ui.ok("JASP's connection for chats was already switched on in JASP before Full Fat, so it stays on.")
            return True
        was_on = store.enabled()
        link.switch_off(store)
    except OSError as e:
        _setting_problem(ui, store, e, "get JASP ready for chats", "then run full-fat setup again.")
        return False
    if old_script:
        ui.ok("Switched JASP's connection for chats off. Full Fat's old setup script had switched it on for "
              "good. From now on Full Fat switches it on only while it opens JASP for a chat.")
    elif was_on:
        ui.ok("Switched JASP's connection for chats off again. From now on Full Fat switches it on only while "
              "it opens JASP for a chat.")
    else:
        ui.ok("JASP is ready. Full Fat switches on its connection for chats only while it opens JASP for you.")
    return True


def chosen_apps(a, st: dict, ui: UI) -> list[str]:
    if a.app:
        return ["claude", "codex"] if a.app == "both" else [a.app]
    installed = [k for k, v in apps.APPS.items() if apps.find(v)]
    default = st.get("apps") or installed or ["claude"]
    if ui.yes:
        return default
    current = 3 if len(default) == 2 else (2 if default == ["codex"] else 1)
    n = ui.choose("Which do you pay for?", ["Claude", "ChatGPT", "Both"], current)
    return [["claude"], ["codex"], ["claude", "codex"]][n - 1]


def chatgpt_place(a, st: dict, ui: UI) -> str:
    """Where a ChatGPT chat opens: "app" (the Codex side of the ChatGPT desktop app) or "terminal" (Codex)."""
    if getattr(a, "open_in", None) == "terminal":
        return "terminal"
    if getattr(a, "open_in", None) == "app":
        if apps.desktop_app_found():
            return "app"
        ui.problem("Full Fat could not find the ChatGPT app, so ChatGPT chats open in the Terminal instead.")
        return "terminal"
    if not apps.desktop_app_found():
        return "terminal"
    saved = st.get("chatgpt_in")
    if (saved == "terminal" and isinstance(st.get("apps"), list) and "codex" not in st["apps"]
            and st.get("claude_in") != "terminal"):
        saved = None  # Full Fat 0.1.0 saved "terminal" for every Claude-only setup: nobody chose it
    default = saved or "app"
    if ui.yes:
        return default
    n = ui.choose("The ChatGPT app is installed on this computer. Where do you want to chat with ChatGPT?",
                  ["In the ChatGPT app", "In a Terminal window like this one"], 1 if default == "app" else 2)
    return "app" if n == 1 else "terminal"


def claude_place(a, st: dict) -> str:
    """Where a Claude chat opens: "browser" (the Terminal and claude.ai/code, the default) or "terminal"."""
    if getattr(a, "open_in", None) in ("browser", "terminal"):
        return a.open_in
    return "terminal" if st.get("claude_in") == "terminal" else "browser"


def ensure_app(app: apps.App, ui: UI, may_install: bool, may_sign_in: bool, agreed: bool = False) -> str | None:
    """agreed: install without asking (--install-apps). Otherwise only a person's yes installs anything."""
    exe = apps.find(app)
    if not exe:
        provider = "Anthropic" if app.key == "claude" else "OpenAI"
        if not may_install:
            ui.problem(f"{app.product} is not installed. Run Full Fat setup again to install it.")
            return None
        if ui.yes and not agreed:
            ui.problem(f"{app.product} is not installed. Full Fat installs it only when you say so: run Full Fat "
                       "setup in a Terminal window and answer yes.")
            return None
        ui.say(f"To chat with {app.name.split(' (')[0]}, you need {app.product}, the free app from {provider} "
               "that you chat in.")
        if not agreed and not ui.yes_no(f"Install {app.product} now? It takes a minute or two.", True,
                                        on_eof=False):
            return None
        ui.say(f"Installing {app.product} with {provider}'s own installer...")
        if not apps.install(app):
            ui.problem(f"{app.product} could not be installed.")
            ui.say(f"  Install it by hand: {keep(app.install_windows if os.name == 'nt' else apps.posix_line(app))}")
            return None
        exe = apps.find(app)
    ui.ok(f"{app.product} is installed.")
    if not may_sign_in:
        return exe
    s = apps.signed_in(app, exe)
    if s:
        ui.ok(f"You are signed in to {app.product}.")
    elif ui.yes:
        ui.say(f"  You are not signed in to {app.product} yet. Full Fat asks you to when you start a chat.")
    else:
        sign_in(app, exe, ui)
    return exe


def sign_in(app: apps.App, exe: str, ui: UI) -> bool:
    account = "Claude" if app.key == "claude" else "ChatGPT"
    ui.say(f"Now sign in with your {account} account (the one with your paid plan).")
    ui.say("  A browser window opens. Sign in there, allow access, then come back to this window.")
    ui.enter("Press Enter to open the sign-in page.")
    done = apps.sign_in(app, exe)
    if done:
        ui.ok(f"Signed in to {app.product}.")
    else:
        ui.problem(f"Not signed in to {app.product} yet. You can do it later: Full Fat asks again when you start a chat.")
    return done


def warm_connector(folder: Path, ui: UI) -> bool:
    import json  # noqa: PLC0415
    try:
        server = json.loads((folder / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["jasp"]
    except (OSError, ValueError, KeyError):
        return False
    ui.say("  Getting the link between the chat and JASP ready (the first time this takes a minute)...")
    ok, detail = connector.warm(server, folder)
    if ok:
        ui.ok("The chat can reach JASP's tools.")
    else:
        ui.problem("The part that lets the chat use JASP could not be prepared.")
        ui.say("  " + connector.explain(detail))
    return ok


def codex_update_line() -> str:
    return apps.CODEX.install_windows if os.name == "nt" else apps.CODEX.install_posix


def settings_mistake(where: str) -> str:
    return f"Codex's own settings file in {keep(apps.codex_home())} has a mistake ({where}), so Codex can't start."


SETTINGS_FIX = "correct the mistake or move that file away, then run Full Fat setup again"


def settings_hint(where: str) -> str:
    """For the ChatGPT app, where no Codex for the Terminal can say whether it reads the file: Full Fat's own
    reader knows only an older form of the file's language, so this may be no mistake for Codex."""
    return (f"Full Fat could not read Codex's own settings file in {keep(apps.codex_home())} ({where}). If ChatGPT "
            "chats in the app don't start, look for a mistake there.")


def codex_reads_folder(exe: str, folder: Path, ui: UI) -> bool:
    """Setup's check that this Codex can read the chat folder's settings (an older one refuses them). When
    Codex failed and the user's own settings file doesn't read either, that file's mistake is named instead."""
    if apps.codex_folder_problem(exe, folder) is None:
        return True
    where = apps.codex_settings_mistake()
    if where:
        ui.problem(settings_mistake(where))
        ui.say(f"  To fix it, {SETTINGS_FIX}.")
        return False
    ui.problem("Codex could not read the chat folder's settings. This Codex is probably older than Full Fat "
               "needs.")
    ui.say(f"  Update Codex with this line in a Terminal window: {keep(codex_update_line())}")
    ui.say("  Then run Full Fat setup again.")
    return False


def codex_distrusts(folder: Path) -> bool:
    """Does the user's Codex settings file mark the chat folder as untrusted? Codex then skips the folder's own
    settings (the JASP connector, the read-only sandbox) and doesn't ask about the folder again."""
    try:
        text = apps.read_keep(apps.codex_home() / "config.toml")
    except (OSError, UnicodeDecodeError):
        return False
    return apps.codex_trust_state(text, str(folder)) == "untrusted"


DISTRUST = "Codex was told not to trust the chat folder, so it ignores the folder's settings and has no JASP tools."


def distrust_fix(folder: Path) -> str:
    return (f'open Codex\'s own settings file in {keep(apps.codex_home())}, find the lines for {keep(folder)} and '
            'change "untrusted" to "trusted"')


def remove_launcher(recorded: str, ui: UI) -> bool:
    """Remove an icon that Full Fat's state records. False means it is still there to remove another time."""
    try:
        if launcher.remove(Path(recorded)):
            ui.ok(f"Removed {keep(recorded)}")
    except OSError as e:
        ui.problem(f"Could not remove {keep(recorded)}: {e}")
        return False
    return True


def pick_persona(wanted: str | None, p: prompts.Prompts, ui: UI) -> str:
    wanted = wanted or "alfred"
    if wanted == "none" or wanted in p.personas:
        return wanted
    fallback = next(iter(p.personas), "none")
    ui.say(f"  JASP has no persona '{wanted}' (it has: {', '.join(p.personas) or 'none'}), "
           f"so Full Fat uses {fallback}.")
    return fallback


# ---------------------------------------------------------------------------- setup

def folder_problem(folder: Path) -> str | None:
    """Why Full Fat can't write the chat folder there, in plain words: a file at that path, or a folder it may
    not write in or make."""
    if os.path.lexists(folder) and not folder.is_dir():
        return f"{keep(folder)} is a file, not a folder."
    have = folder
    while not os.path.lexists(have) and have.parent != have:
        have = have.parent
    if not have.is_dir():
        return f"Full Fat can't make {keep(folder)}: {keep(have)} is a file, not a folder."
    if not os.access(have, os.W_OK | os.X_OK):
        return (f"Full Fat may not write in {keep(folder)}." if have == folder else
                f"Full Fat may not make {keep(folder)}: you can't write in {keep(have)}.")
    return None


def settings_folder_problem(folder: Path) -> str | None:
    """Full Fat writes Claude Code's and Codex's settings and instructions into the chat folder. In the home
    folder (or above it), or in the folders that hold their own settings, those would apply everywhere."""
    home = Path.home().resolve()
    if folder == home or folder in home.parents:
        return f"{keep(folder)} is your home folder or holds it."
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser().resolve()
    for own, sub in ((apps.codex_home().expanduser().resolve(), ".codex"), (claude, ".claude")):
        if folder == own or own in folder.parents or folder / sub == own:
            return f"{keep(folder)} holds the settings {'Codex' if sub == '.codex' else 'Claude Code'} uses for " \
                   "every folder."
    return None


def check_folder(folder: Path, ui: UI) -> bool:
    """The chat folder is one Full Fat may use. A folder with other files in it only after a yes."""
    unsafe = settings_folder_problem(folder)
    if unsafe:
        ui.problem(unsafe + " Full Fat's settings there would change Claude Code and Codex for all your work, "
                   "so it does not use it.")
        ui.say("  Choose another chat folder with --dir, or leave --dir out to use "
               f"{keep(state.default_workspace())}.")
        return False
    problem = folder_problem(folder)
    if problem:
        ui.problem(problem)
        ui.say("  Choose another chat folder with --dir and run Full Fat again.")
        return False
    if workspace.has_other_files(folder):
        about = (f"{keep(folder)} already has files that Full Fat did not make. Full Fat adds its own there: "
                 "AGENTS.md and CLAUDE.md (the chat's instructions), .mcp.json, and settings for Claude Code "
                 "and Codex in .claude and .codex. These settings switch off running programs and changing "
                 "files for chats in this folder. A file of yours that Full Fat changes is kept as a copy.")
        if ui.yes:
            ui.problem(about)
            ui.say("  Full Fat does not use such a folder without asking. Choose a new or empty folder with "
                   "--dir, or run setup without --yes to be asked.")
            return False
        ui.say(about)
        if not ui.yes_no("Use this folder anyway?", False, on_eof=False):
            ui.say("  Choose another chat folder with --dir and run Full Fat again.")
            return False
    return True


def missing_folders(path: Path) -> list[Path]:
    """The folder and those above it that are not there yet (setup makes them), the deepest first."""
    out = []
    while not os.path.lexists(path) and path.parent != path:
        out.append(path)
        path = path.parent
    return out


def made_folders(st: dict) -> list[str]:
    v = st.get("folders_made")
    return [x for x in v if isinstance(x, str) and os.path.isabs(x)] if isinstance(v, list) else []


def remove_made_folders(recorded: list[str]) -> list[str]:
    """Remove the folders setup made (above the chat folder, for the icons and the menu entry) that are empty
    now, the deepest first. Returns the ones still there."""
    home = Path.home()
    for x in sorted(recorded, key=lambda x: len(Path(x).parts), reverse=True):
        d = Path(x)
        if d == home or d in home.parents:
            continue
        try:
            if not d.is_symlink() and d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass
    return [x for x in recorded if os.path.lexists(x)]


def cmd_setup(a, ui: UI) -> int:
    st = state.load()
    older = from_0_1_0(st)
    if older:  # an update from Full Fat 0.1.0: record what it did not, so uninstall still finds it all
        state.save(older)
        st.update(older)
    folder = _workspace_from(a, st)
    careful = st.get("careful", False) if a.careful is None else a.careful
    ui.say("Full Fat sets up a chat with Claude or ChatGPT that can see and work with JASP.")
    ui.say("It uses the subscription you already pay for. It asks a few simple questions on the way.")
    if not check_folder(folder, ui):
        return 1

    ui.heading("JASP")
    j = find_jasp(a, ui, st)
    if j is None or not check_version(j, ui):
        return 1
    if not prepare_link(j, ui, folder):
        return 1

    ui.heading("Chat app")
    keys = chosen_apps(a, st, ui)
    # --open-in terminal or app is ChatGPT's place too, also when ChatGPT isn't set up this time
    place = chatgpt_place(a, st, ui) if "codex" in keys or a.open_in in ("app", "terminal") else st.get("chatgpt_in")
    claude_in = claude_place(a, st)
    exes = {}
    for k in keys:
        if k == "codex" and place == "app":  # the app brings its own Codex and its own sign-in
            ui.ok("ChatGPT chats open in the ChatGPT app.")
            exes[k] = "app"
            continue
        exe = ensure_app(apps.APPS[k], ui, may_install=not a.no_install_apps, may_sign_in=not a.no_sign_in,
                         agreed=a.install_apps)
        if exe:
            exes[k] = exe

    ui.heading("Chat folder")
    if workspace.find_uvx() == "uvx" and not shutil.which("uvx"):
        ui.problem("uv is missing (the chat app needs it to reach JASP).")
        ui.say(f"  Run the Full Fat install line again: {GITHUB}#install")
    try:
        p = prompts.load_prompts(j.version)
    except (urllib.error.URLError, OSError, RuntimeError) as e:
        ui.problem(f"Could not download JASP's instructions from GitHub ({e}).")
        ui.say("  Check the internet connection and run Full Fat again.")
        return 1
    persona = pick_persona(a.persona or st.get("persona"), p, ui)
    host, port = j.host_port()
    new_folders = missing_folders(folder.parent)  # the chat folder itself goes with its files at uninstall
    try:
        res = workspace.build(folder, p, persona, careful, host, port, j.plot_dirs,
                              connector_url=connector.pick_url())
    except OSError as e:
        ui.problem(f"Full Fat could not write the chat folder {keep(folder)} ({e.strerror or e}).")
        ui.say("  Choose another chat folder with --dir, or check that you may write there, and run Full Fat "
               "again.")
        return 1
    ui.ok(f"Chat folder ready: {keep(folder)} (JASP instructions from {p.ref}, persona {persona}"
          f"{', careful mode' if careful else ''}).")
    for n in p.notes:
        ui.say("  " + n)
    own = {str(folder / r["kept_as"]): r for r in res.set_aside}
    for old in res.kept_old:
        r = own.get(old)
        if r and r.get("unreadable"):
            ui.say("  Full Fat could not read your own settings file there (it has a mistake in it), so it wrote a "
                   f"new one. Your own file is kept as {keep(old)}")
        elif r:
            ui.say(f"  Full Fat writes its own file at that name, so your own file is kept as {keep(old)}")
        else:
            ui.say(f"  You had changed a file Full Fat updates, so your copy is kept as {keep(old)}")
    for was, old in res.linked:
        ui.say(f"  {keep(was)} was a link, so Full Fat did not write through it. The link is kept as {keep(old)} "
               "and what it points to is unchanged.")
    for rel in res.removed:
        ui.say(f"  Full Fat no longer needs {keep(folder / rel)}, so it was removed.")
    for rel in res.dropped:
        ui.say(f"  {keep(folder / rel)} is yours now (you changed it), so Full Fat left it.")
    connector_ok = warm_connector(folder, ui)

    if "codex" in keys and a.no_trust and codex_distrusts(folder):  # told not to change it, but say so
        ui.problem(DISTRUST)
        ui.say(f"  To change that, {distrust_fix(folder)}. Then run Full Fat setup again.")
        connector_ok = False
    if "codex" in keys and not a.no_trust:
        made_config = not os.path.lexists(apps.codex_home() / "config.toml")
        made_home = not os.path.lexists(apps.codex_home())
        backup = apps.codex_home() / "config.toml.before-full-fat"
        made_backup = not os.path.lexists(backup)
        r = apps.trust_codex_folder(folder)
        if r == "added":
            # every folder whose trust entry Full Fat added, so uninstall removes them all
            added = [x for x in trusted_folders(st) if x != str(folder)] + [str(folder)]
            made = {"codex_config_made": True} if made_config else {}
            if made_home:
                made["codex_home_made"] = True
            if made_backup and os.path.lexists(backup):  # this run made the backup, so it is Full Fat's
                made["codex_backup_made"] = True
            state.save({"codex_trust_added": added, **made})
            ui.ok("Codex trusts the chat folder, so it uses the folder's settings.")
        elif r == "already":
            ui.ok("Codex already trusts the chat folder.")
        elif r == "untrusted":  # Codex won't ask again, and Full Fat never changes the user's own entry
            ui.problem(DISTRUST)
            ui.say(f"  To change that, {distrust_fix(folder)}. Then run Full Fat setup again.")
            connector_ok = False
        else:
            ui.say("  Full Fat could not safely change Codex's settings file, so it left it alone.")
            ui.say("  When Codex asks whether you trust this folder, choose yes.")

    if exes.get("codex") not in (None, "app") and not codex_reads_folder(exes["codex"], folder, ui):
        connector_ok = False
    if exes.get("codex") == "app" and (where := apps.codex_settings_mistake()):
        ui.say(f"  {settings_hint(where)}")

    launchers: list[str] = []
    icon_place = "on your Desktop"
    if not a.no_launcher:
        if sys.platform == "darwin":
            ui.say("  If your Mac asks whether Terminal may use your Desktop folder, click Allow.")
        made: list[Path] = []  # filled as files are written, so a failure halfway still records them
        left: list[Path] = []
        lost_picture: list[Path] = []
        desktop = launcher.desktop_dir()
        new_folders += [d for x in launcher.folders(desktop) for d in missing_folders(x)]
        try:
            launcher.create(folder, desktop=desktop, recorded=st.get("launchers", []), made=made, left=left,
                            lost_picture=lost_picture)
        except OSError:
            start = len(made)
            try:
                launcher.create(folder, desktop=Path.home(), recorded=[*st.get("launchers", []), *made],
                                made=made, left=left, lost_picture=lost_picture)
                icon_place = "in your home folder"
                shown = next((x for x in made[start:] if not launcher.is_icon_file(x)), Path.home())
                ui.say(f"  Full Fat could not put the icon on the Desktop, so it is in your home folder: "
                       f"{keep(shown)}")
            except OSError as e:
                ui.problem(f"Full Fat could not make the Full Fat icon ({e}).")
        launchers = list(dict.fromkeys(str(x) for x in made))
        for x in dict.fromkeys(left):
            ui.say(f"  There is already a file {keep(x)} that isn't Full Fat's (or was changed), so Full Fat "
                   "left it alone.")
        for x in lost_picture:
            ui.say(f"  Full Fat updated {keep(x)} but could not give it the carton picture again, so it shows "
                   "Terminal's icon. Double-clicking it still works.")
        for x in launchers:
            if not launcher.is_icon_file(x) and Path(x).parent != state.config_dir():
                ui.ok(f'"{launcher.label(x)}" icon: {keep(x)}')

    old_launchers = [x for x in st.get("launchers", []) if x not in launchers]
    if launchers:  # new icons were written, so they replace the ones recorded earlier
        old_launchers = [x for x in old_launchers if not remove_launcher(x, ui)]
    saved = {"dir": str(folder), "dirs": [x for x in chat_folders(st) if x != str(folder)] + [str(folder)],
             "apps": keys, "persona": persona, "careful": careful,
             "launchers": launchers + old_launchers, "settings_file": a.settings_file,
             "folders_made": list(dict.fromkeys(made_folders(st) + [str(d) for d in new_folders if d.is_dir()])),
             "jasp_version_set": None if (a.jasp_version or "").lower() == AUTO else a.jasp_version or None,
             "jasp_version": None, "chatgpt_in": place, "claude_in": claude_in}
    legacy = getattr(a, "legacy_version", None)
    if legacy:  # a version from Full Fat 0.1.0 that was used stays its old kind: not one you typed
        del saved["jasp_version_set"]
        saved["jasp_version"] = legacy
    state.save(saved)

    if not exes:
        ui.heading("Not finished")
        ui.say("No chat app is ready yet, so there is nothing to chat in. Run Full Fat setup again in a Terminal "
               "window: it offers to install the app and helps you sign in.")
        return 1
    ui.heading("Done" if connector_ok else "Almost done")
    ui.say("To chat about your JASP work:")
    clickable = [x for x in launchers if not launcher.is_icon_file(x) and Path(x).parent != state.config_dir()]
    menu = next((x for x in clickable if launcher.in_apps_menu(x)), None)
    shown = next((x for x in clickable if not launcher.in_apps_menu(x)), None)
    if shown:
        ui.say(f'  Double-click "{launcher.label(shown)}" {icon_place}'
               + (f', or find "{launcher.label(menu)}" in your apps menu.' if menu else "."))
    elif menu:
        ui.say(f'  Open "{launcher.label(menu)}" from your apps menu.')
    else:
        ui.say("  Open a new Terminal window and type: full-fat launch")
        ui.say(f"  (or, in this window: {keep(launcher.shell_command(launcher.full_fat_command() + ['launch']))})")
    ui.say("  Full Fat opens JASP for you. If JASP is already open, it may ask you to close it first, so save your "
           "work in JASP before you start.")
    first_run_notes(list(exes), ui, app_route=place == "app", browser=claude_in == "browser")
    if not connector_ok:
        return 1
    if not ui.yes and not a.no_start and ui.yes_no("Start a chat now?", True, on_eof=False):
        a.app = next(iter(exes)) if len(exes) == 1 else None
        return cmd_launch(a, ui)
    return 0


def first_run_notes(keys: list[str], ui: UI, app_route: bool = False, browser: bool = False) -> None:
    if "codex" in keys and app_route:
        ui.say("ChatGPT chats open in the ChatGPT app:")
        for line in APP_NOTES:
            ui.say("  - " + line)
    terminal = [k for k in keys if k == "claude" or not app_route]
    if not terminal:
        return
    ui.say("The first time you start a chat in the Terminal:")
    if "claude" in terminal:
        ui.say("  - Claude shows a few welcome screens (for example a choice of colours). Press Enter on each.")
        ui.say('  - Claude asks whether you trust the chat folder. Press the Down arrow once, so that "Yes, I trust '
               'this folder" is picked, then press Enter. (Enter alone picks "No, exit".)')
    if "codex" in terminal:
        ui.say("  - Codex may show a welcome screen or ask about the folder. Choose the first option and press Enter.")
    ui.say("  - Before the chat loads a data file, or writes a report or an annotation into JASP, it asks you. To "
           'let it, choose the first option ("Yes" in Claude, "Allow" in ChatGPT) and press Enter.')
    if sys.platform == "darwin":
        ui.say("  - If your Mac offers to install \"command line developer tools\", click Cancel. The chat "
               "doesn't need them.")
    if "claude" in terminal and browser:
        ui.say("Claude chats also open in your web browser:")
        for line in BROWSER_NOTES:
            ui.say("  - " + line)


# ---------------------------------------------------------------------------- launch

APP_NOTES = [
    "Full Fat opens JASP, then the ChatGPT app with a new chat on its Codex side, in the chat folder.",
    "The first time, the app may ask you to sign in. Sign in with your ChatGPT account.",
    "The first message is already typed in for you. Press Enter to send it, and the chat says hello.",
    "If the app asks before it loads a data file, or writes a report or an annotation into JASP, choose Allow.",
    "To change the model or the effort, use the picker under the message box.",
    "Once the app is open, you can close the Terminal window. JASP stays open and connected.",
]


BROWSER_NOTES = [
    f'Once Claude is ready, the chat also opens in your web browser, at {remote.CODE_URL} (it is called '
    f'"{remote.NAME}" there). You can type there or in the Terminal window.',
    "If the browser asks you to sign in, sign in to claude.ai with your Claude account (the one you pay "
    "for). The first time it may ask you to sign in again to check this computer, and may offer "
    "notifications: those are up to you.",
    "Keep the Terminal window open while you chat: closing it ends the chat.",
    "To finish, type /exit in the Terminal window and press Enter, then close it.",
]
BROWSER_REFUSED = ("Claude did not open the chat in the browser (your Claude plan, or whoever manages it, may "
                   "not allow that), so the chat starts again and stays in this window.")
BROWSER_UNAVAILABLE = {
    "account": "Your chat stays in this window: opening it in the browser needs Claude Code signed in with a "
               "paid Claude subscription.",
    "old": "Your chat stays in this window: this Claude Code is too old to open it in the browser. To get "
           "that, update Claude Code (type claude update in a Terminal window).",
}


def chat_path(path) -> Path:
    r"""A chat folder path as the system sees it: absolute, no "..", and on Linux and macOS links followed (macOS
    /tmp is /private/tmp), as Codex's working folder is, which it looks its trust entry up by. On Windows only
    abspath and normpath: resolve() would turn a mapped drive into a \\server\share path and a subst drive into
    its real folder, which need not match the path Codex is started in (not checked with a real Codex there)."""
    path = Path(path).expanduser()
    if os.name == "nt":
        return Path(os.path.normpath(os.path.abspath(path)))
    return path.resolve()


def _workspace_from(a, st: dict) -> Path:
    return chat_path(a.dir or st.get("dir") or state.default_workspace())


def connect(j: jasp.Jasp, host: str, port: int, ui: UI, is_running=None, ping=None,
            start_wait: float = 120) -> bool:
    """Make sure JASP is open and answers. Its connection is switched on only while Full Fat opens JASP, and
    is off again on disk however this ends (see link.py)."""
    store = j.write_store()
    launch = link.LaunchLock()
    with StopSignals() as stops, console_close_guard(store, owns=lambda: launch.held):
        try:
            return _connect(j, store, host, port, ui, is_running or jasp.running, ping or jasp.ping, start_wait,
                            launch)
        finally:
            with stops.held():
                try:
                    # Another launch that holds the lock is opening JASP: the setting is its to switch off
                    if store is not None and _owns(launch):
                        with SETTING_LOCK:
                            try:
                                link.switch_off(store)
                            except OSError as e:
                                if link.record(store) is not None:  # else Full Fat never got as far as changing it
                                    _setting_problem(ui, store, e, "switch JASP's connection off again",
                                                     "then run full-fat setup to switch it off.")
                finally:
                    launch.release()


def _owns(launch: link.LaunchLock) -> bool:
    """This launch holds the launch lock, or can take it now. A lock that can't be made at all (tried a few times
    over a moment) doesn't stop a switch-off."""
    for attempt in range(3):
        try:
            return launch.acquire()
        except OSError:
            if attempt < 2:
                time.sleep(0.1)
    return True


# Windows' console handler runs on a thread of its own: it and the main thread change the setting one at a time.
# Once the window is closing, the main thread no longer switches the setting on.
SETTING_LOCK = threading.Lock()
WINDOW_CLOSING = threading.Event()


class StopSignals:
    """Closing the Terminal (SIGHUP) or logging out and shutting down (SIGTERM) would end Full Fat without its
    `finally`, and JASP's connection setting would stay on. While this is active they stop Full Fat the way
    Ctrl+C does, so the setting is switched off first. Only the first signal stops it: any later one (a Terminal
    often sends SIGHUP twice) is kept for later, so it cannot cut the switch-off short. Inside held(), the first
    signal waits too, until the block is done. Handlers, not SIG_IGN, so JASP started from here gets the
    default for each. On Windows Ctrl+Break (SIGBREAK) stops it like Ctrl+C: without a handler Windows would end
    Full Fat at once."""

    NAMES = ("SIGINT", "SIGHUP", "SIGTERM")
    WINDOWS_NAMES = ("SIGINT", "SIGBREAK")

    def __init__(self):
        self.old: dict[int, object] = {}
        self.holding = False
        self.stopping = False
        self.pending: int | None = None

    def _stop(self, signum, frame) -> None:
        if self.holding or self.stopping:
            self.pending = self.pending or signum
            return
        self.stopping = True
        if signum in (signal.SIGINT, getattr(signal, "SIGBREAK", None)):
            raise KeyboardInterrupt
        raise SystemExit(128 + signum)

    def __enter__(self) -> "StopSignals":
        names = self.NAMES if os.name != "nt" else self.WINDOWS_NAMES
        for n in [getattr(signal, n) for n in names if hasattr(signal, n)]:
            try:
                self.old[n] = signal.signal(n, self._stop)
            except ValueError:  # not the main thread
                break
        return self

    def __exit__(self, *exc) -> None:
        for n, old in self.old.items():
            signal.signal(n, old)
        self.old = {}

    @contextlib.contextmanager
    def held(self):
        self.holding = True
        try:
            yield
        finally:
            self.holding = False
            if self.pending is not None and not self.stopping:  # already stopping: no need to stop twice
                n, self.pending = self.pending, None
                self._stop(n, None)


CTRL_BREAK_EVENT, CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT = 1, 2, 5, 6


class _WindowsConsole:
    """SetConsoleCtrlHandler through ctypes. The callback object is kept so Windows never calls a freed one."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
        self.kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        self.kept = {}

    def add(self, fn) -> None:
        cb = self.kind(fn)
        if not self.kernel32.SetConsoleCtrlHandler(cb, True):
            raise OSError("SetConsoleCtrlHandler failed")
        self.kept[fn] = cb

    def remove(self, fn) -> None:
        self.kernel32.SetConsoleCtrlHandler(self.kept.pop(fn), False)


@contextlib.contextmanager
def console_close_guard(store: jasp.Store | None, console=None, owns=lambda: True):
    """Windows ends a console program when its window is closed without any `finally` (Python sees no signal
    for it). Windows first calls the handlers set with SetConsoleCtrlHandler, on a thread of their own, and
    gives them about 5 seconds: this one switches JASP's connection setting off. Logoff and shutdown are
    handled the same way, but Windows sends them only to console programs that have not loaded user32.dll,
    and Python's ssl loads it, so only closing the window is promised. Ctrl+Break is handled the same way, in
    case Python has no SIGBREAK handler (StopSignals sets one on the main thread). The handler returns False, so
    Windows then ends Full Fat as usual (or Python sees Ctrl+Break, and its `finally` switches the setting off
    again too), and Ctrl+C still reaches Python. console stands in for Windows in tests. owns: whether this launch
    holds the launch lock (another launch's setting is left alone)."""
    if store is None or (console is None and os.name != "nt"):
        yield
        return

    def closing(event: int) -> bool:
        if event in (CTRL_BREAK_EVENT, CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT) and owns():
            locked = SETTING_LOCK.acquire(timeout=4)  # the main thread may be writing; Windows waits about 5 s
            WINDOW_CLOSING.set()
            try:
                with contextlib.suppress(Exception):
                    link.switch_off(store, recheck=False)  # Windows waits only about 5 s
            finally:
                if locked:
                    SETTING_LOCK.release()
        return False
    try:
        console = console or _WindowsConsole()
        console.add(closing)
    except Exception:  # no console API: carry on without
        yield
        return
    try:
        yield
    finally:
        with contextlib.suppress(Exception):
            console.remove(closing)
        WINDOW_CLOSING.clear()


def _reason(e: OSError) -> str:
    """The plain reason, without the name of Full Fat's temporary file."""
    return re.sub(r"(\.\d+-\d+)?" + re.escape(jasp.TMP_SUFFIX), "", e.strerror or str(e))


def _records_problem(ui: UI, e: OSError) -> None:
    ui.problem(f"Full Fat could not save its own records in {keep(state.config_dir())}: {_reason(e)}.")
    ui.say("  Check that there is free disk space and that you can change that folder, then try again.")


def _in_own_folder(e: OSError) -> bool:
    """The error is about Full Fat's own folder (its records or its backup of JASP's settings)."""
    if isinstance(e, state.RecordsError):
        return True
    if not e.filename:
        return False
    try:
        return Path(os.path.normcase(os.path.abspath(e.filename))).is_relative_to(
            os.path.normcase(os.path.abspath(state.config_dir())))
    except (TypeError, ValueError):
        return False


def _setting_problem(ui: UI, store: jasp.Store, e: OSError, what: str, then: str) -> None:
    """What failed (what: "switch JASP's connection on"), where (JASP's settings or Full Fat's own folder) and what
    to do (then: "then try again."), never the raw error text: the `defaults` tool's output or a temp file name."""
    if _in_own_folder(e):
        ui.problem(f"Full Fat could not {what}, because it could not save its own records in "
                   f"{keep(state.config_dir())}: {_reason(e)}.")
        ui.say(f"  Check that there is free disk space and that you can change that folder, {then}")
        return
    if store.kind == "defaults":
        ui.problem(f"Full Fat could not {what}, because macOS did not accept the change to JASP's settings.")
    else:
        ui.problem(f"Full Fat could not {what}, because it could not change JASP's settings in "
                   f"{keep(store.path)}: {_reason(e)}.")
    ui.say(f"  Check that you can change JASP's settings (or ask whoever manages this computer), {then}")


def _connect(j, store, host, port, ui: UI, is_running, ping, start_wait, launch: link.LaunchLock) -> bool:
    if ping(host, port):
        return True
    if store is None:
        ui.problem("Full Fat could not find JASP's settings, so it cannot connect to JASP.")
        ui.say("  Open and close JASP once, then run Full Fat setup again.")
        return False
    try:
        mine = launch.acquire()
    except OSError as e:
        _records_problem(ui, e)
        return False
    if not mine:
        # Another Full Fat is opening JASP (the icon clicked twice): only wait for JASP to answer, and take over
        # if that launch ends first. Never switch the setting or open JASP while it runs.
        waiting(ui, "Full Fat is already opening JASP in another window. Waiting for JASP to answer...",
                lambda: ping(host, port) or _owns(launch), timeout=start_wait)
        if ping(host, port):
            return True
        if not launch.held:
            ui.problem("JASP has not answered yet. Try again when the other Full Fat window is done.")
            return False
    if is_running():
        if store.enabled() and waiting(ui, "JASP is open. Waiting for it to answer... If JASP shows a question "
                                       "(for example about checking for updates), answer it first.",
                                       lambda: ping(host, port), timeout=start_wait):
            return True
        ui.say("JASP is open, but it was started without its connection for chats, and JASP only switches that "
               "on when it starts.")
        ui.say(f"  Save your work, then close JASP ({quit_hint()}). Full Fat then opens JASP again for you.")
        if ui.yes:
            return False
        waiting(ui, "  Waiting for JASP to close...", lambda: not is_running())
        time.sleep(2)  # let JASP finish quitting
    try:
        with SETTING_LOCK:
            link.remember(store)
    except OSError as e:
        if store.kind == "ini" and e.filename and Path(e.filename) == store.path:  # the backup could not read it
            ui.problem(f"Full Fat could not read JASP's settings in {keep(store.path)}: {_reason(e)}.")
            ui.say("  Check that you can open that file (or ask whoever manages this computer), then try again.")
        else:
            _records_problem(ui, e)
        return False
    try:
        with SETTING_LOCK:
            if WINDOW_CLOSING.is_set():  # Windows ends Full Fat in a moment: don't switch it on again
                return False
            on = link.switch_on(store)
    except OSError as e:
        _setting_problem(ui, store, e, "switch JASP's connection on", "then try again.")
        return False
    if not on:
        ui.problem("Full Fat changed the setting, but JASP's settings still say it is off.")
        for n in j.notes:
            ui.say("  " + n)
        return False
    opened = jasp.open_jasp(j)
    if opened:
        msg = ("Opening JASP for you. This can take a minute. If JASP asks a question (for example about "
               "checking for updates), answer it: JASP connects after that.")
    else:
        msg = "Open JASP now. Full Fat waits until it answers."
    while True:
        started = time.monotonic()
        gone = {"since": None}

        def answered_or_gone() -> bool:
            """Stop waiting when JASP answers, or when the JASP Full Fat opened is gone (it closed or crashed)."""
            if ping(host, port):
                return True
            if opened and time.monotonic() - started > GRACE and not is_running():
                gone["since"] = gone["since"] or time.monotonic()
                return time.monotonic() - gone["since"] > GRACE
            gone["since"] = None
            return False
        waiting(ui, msg, answered_or_gone, timeout=start_wait)
        if ping(host, port):
            return True
        if gone["since"]:
            ui.problem("JASP closed again, or it did not start.")
            prompt = "Open JASP yourself, then press Enter (or Ctrl+C to stop)."
        else:
            prompt = ("JASP has not answered yet. If JASP shows a question, answer it. Then press Enter to keep "
                      "waiting (or Ctrl+C to stop).")
        if ui.yes or not ui.enter(prompt):
            return False
        opened = False
        msg = "Waiting for JASP to answer..."


def cmd_launch(a, ui: UI) -> int:
    st = state.load()
    folder = _workspace_from(a, st)
    missing = workspace.missing_files(folder)
    if missing:
        ui.problem(f"The chat folder {keep(folder)} is missing or incomplete.")
        ui.say("  Run Full Fat setup again (run the install line again, or: full-fat setup).")
        return 1
    keys = [a.app] if getattr(a, "app", None) in apps.APPS else list(st.get("apps") or ["claude"])
    if len(keys) > 1:
        n = ui.choose("Chat with which?", ["Claude", "ChatGPT"], 1)
        keys = [keys[n - 1]]
    app = apps.APPS[keys[0]]
    chosen = getattr(a, "open_in", None)
    in_app = app.key == "codex" and (chosen if chosen in ("app", "terminal") else st.get("chatgpt_in")) == "app"
    if in_app and not apps.desktop_app_found():
        ui.problem("Full Fat could not find the ChatGPT app, so the chat starts here in the Terminal instead.")
        in_app = False
    exe = None
    if not in_app:
        exe = terminal_app(app, a, ui)
        if not exe:
            return 1
    j = detect_saved(st.get("settings_file"), None, st)
    m = workspace.read_manifest(folder)
    host = jasp.connect_host(m.get("host")) if m.get("host") else j.host_port()[0]
    port = int(m.get("port") or j.host_port()[1])
    if not connect(j, host, port, ui, start_wait=getattr(a, "wait", None) or 120):
        return 1
    if in_app:
        ui.ok("JASP is open and connected. Opening the chat in the ChatGPT app...")
        if apps.open_desktop_app(apps.deep_link(folder, prompts.INTRO_MESSAGE)):
            return app_opened(ui)
        ui.problem("The ChatGPT app did not open, so the chat starts here in the Terminal instead.")
        exe = terminal_app(app, a, ui)
        if not exe:
            return 1
    else:
        ui.ok("JASP is open and connected. Starting the chat...")
    browser = app.key == "claude" and claude_place(a, st) == "browser" and in_browser(exe, ui)
    os.chdir(folder)
    if os.name != "nt":
        real_terminal_input()
        if not browser:  # hand the Terminal over to the chat app
            os.execv(exe, apps.launch_command(app, exe, prompts.INTRO_MESSAGE, folder))
            return 0  # not reached
    return run_chat(app, exe, folder, j.plot_dirs, browser, ui)


def run_chat(app: apps.App, exe: str, folder: Path, plot_dirs: list[Path], browser: bool, ui: UI) -> int:
    """Run the chat app in this window and wait for it; returns its exit code. With browser, the chat also
    opens at claude.ai/code (remote.py), and if Claude Code refuses that at once (an admin can switch Remote
    Control off for a Team, Enterprise or Education plan), the chat starts again in the Terminal only."""
    cmd = apps.launch_command(app, exe, prompts.INTRO_MESSAGE, folder, remote.NAME if browser else None)
    with chat_owns_ctrl_c():
        started = time.monotonic()
        with subprocess.Popen(cmd) as p:
            helper = remote.start_thread(p, folder, plot_dirs) if browser else None
            code = p.wait()
        if helper is None:
            return code
        opened = helper.finish()
        if helper.problem:
            ui.say("")
            ui.problem(helper.problem)
        if not remote.refused(code, time.monotonic() - started, opened):
            return code
        ui.say("")
        ui.problem(BROWSER_REFUSED)
        with subprocess.Popen(apps.launch_command(app, exe, prompts.INTRO_MESSAGE, folder)) as p:
            return p.wait()


def _ignore_ctrl_c(signum, frame) -> None:
    """Ctrl+C while the chat app runs is the chat app's."""


@contextlib.contextmanager
def chat_owns_ctrl_c():
    """While Full Fat waits for the chat app in the same window, Ctrl+C reaches both. The chat app handles it
    (Claude Code and Codex use it to stop a reply or to quit); Full Fat must not stop then, or it would return
    while the chat still runs (the Windows icon's window would ask for Enter over the chat). So Full Fat does
    nothing on Ctrl+C until the chat app ends, and returns its exit code. A handler, not SIG_IGN: an ignored
    signal stays ignored in a program started from here, a handler goes back to the default."""
    try:
        old = signal.signal(signal.SIGINT, _ignore_ctrl_c)
    except ValueError:  # not the main thread
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, old)


def in_browser(exe: str, ui: UI) -> bool:
    """Can this chat also open in the browser? Says what happens either way."""
    why = remote.unavailable(exe)
    if why:
        ui.say("  " + BROWSER_UNAVAILABLE[why])
        ui.say("  Keep this window open while you chat. To finish, type /exit and press Enter, or close it.")
        return False
    ui.ok("Your chat also opens in your web browser once Claude is ready. If it doesn't, go to "
          f'{remote.CODE_URL} and click "{remote.NAME}". Claude also shows the chat\'s own link below.')
    for line in BROWSER_NOTES[1:]:
        ui.say("  " + line)
    return True


def terminal_app(app: apps.App, a, ui: UI) -> str | None:
    """The chat app for the Terminal, installed (with a yes) and signed in, or None."""
    exe = ensure_app(app, ui, may_install=True, may_sign_in=False, agreed=getattr(a, "install_apps", False))
    if not exe or (apps.signed_in(app, exe) is False and not sign_in(app, exe, ui)):
        return None
    return exe


def app_opened(ui: UI) -> int:
    ui.ok("The ChatGPT app is opening a new chat on its Codex side, in the chat folder.")
    for line in APP_NOTES[1:]:
        ui.say("  " + line)
    if not ui.yes:
        try:
            ui.enter("Press Enter to close this window.")
        except (KeyboardInterrupt, EOFError):
            print()  # Ctrl+C here is just closing the window: nothing was stopped
    return 0


def real_terminal_input() -> None:
    """Give the chat app the terminal itself as its input, not /dev/tty.

    The install line runs setup with input from /dev/tty, and "Start a chat now?" then starts the chat app with
    that input. On macOS, programs that watch their input with kqueue cannot use /dev/tty (it fails with
    EINVAL), so the input is reopened as the terminal's own device (for example /dev/ttys003), found from the
    output, which is the same terminal."""
    try:
        if os.ttyname(0) != "/dev/tty":
            return
    except OSError:
        return
    for fd in (1, 2):
        try:
            name = os.ttyname(fd)
        except OSError:
            continue
        if name and name != "/dev/tty":
            try:
                new = os.open(name, os.O_RDWR | getattr(os, "O_NOCTTY", 0))
            except OSError:
                continue
            os.dup2(new, 0)
            os.close(new)
            return


# ---------------------------------------------------------------------------- doctor

def cmd_doctor(a, ui: UI) -> int:
    st = state.load()
    folder = _workspace_from(a, st)
    problems = 0

    def bad(msg: str, fix: str) -> None:
        nonlocal problems
        problems += 1
        ui.problem(msg)
        ui.say(f"  Fix: {fix}")

    j = detect_saved(a.settings_file or st.get("settings_file"), a.jasp_version, st)
    if not j.found:
        bad("JASP was not found.", f"download and install JASP from {jasp.DOWNLOAD_URL}")
    else:
        ok = j.version_ok()
        if ok is False:
            bad(f"JASP {j.version} is too old.", f"install the newest JASP from {jasp.DOWNLOAD_URL}")
        else:
            ui.ok(f"JASP found (it reports version {j.version or 'unknown'}).")
        for n in j.notes:
            bad(n, "ask whoever manages this computer")
        store = j.write_store()
        if store is None:
            bad("Full Fat could not find JASP's settings.", "open and close JASP once, then run full-fat setup")
        elif link.left_on(store):
            bad("JASP's connection for chats was left switched on.",
                "run full-fat setup, which switches it off (a chat started with the Full Fat icon still works)")
        elif store.enabled():
            ui.ok("JASP's connection for chats is switched on in JASP (it was on before Full Fat, so it stays on).")
        else:
            ui.ok("JASP's connection for chats is off until Full Fat opens JASP for a chat.")
    m = workspace.read_manifest(folder)
    host = jasp.connect_host(m.get("host")) if m.get("host") else j.host_port()[0]
    port = int(m.get("port") or j.host_port()[1])
    if jasp.ping(host, port):
        ui.ok("JASP is open and answers.")
    elif jasp.running():
        ui.say("  JASP is open without its connection for chats. The Full Fat icon asks you to close it and "
               "opens it again.")
    else:
        ui.say("  JASP is not open (that is fine: the Full Fat icon opens it).")
    for k in st.get("apps") or ["claude"]:
        app = apps.APPS[k]
        where = apps.codex_settings_mistake() if k == "codex" else None
        if k == "codex" and codex_distrusts(folder):
            bad(DISTRUST, f"{distrust_fix(folder)}, then run full-fat setup again")
        if k == "codex" and st.get("chatgpt_in") == "app":
            if where:
                ui.say(f"  {settings_hint(where)}")
            if apps.desktop_app_found():
                ui.ok("The ChatGPT app is installed (ChatGPT chats open there).")
            else:
                bad("The ChatGPT app was not found, so ChatGPT chats start in the Terminal.",
                    "install the ChatGPT app, or run full-fat setup and choose the Terminal")
            continue
        exe = apps.find(app)
        if not exe:
            bad(f"{app.product} is not installed.", "run full-fat setup again")
            continue
        ui.ok(f"{app.product} is installed.")
        if apps.signed_in(app, exe):
            ui.ok(f"Signed in to {app.product}.")
        else:
            bad(f"Not signed in to {app.product}.", "run full-fat setup again, or double-click Full Fat")
        if k == "codex" and folder.is_dir():
            if apps.codex_folder_problem(exe, folder) is None:
                pass
            elif where:  # Codex failed, and its own settings file doesn't read: that is the likely cause
                bad(settings_mistake(where), SETTINGS_FIX.replace("Full Fat setup", "full-fat setup"))
            else:
                bad("Codex could not read the chat folder's settings (this Codex is probably too old).",
                    f"update Codex with {keep(codex_update_line())} , then run full-fat setup again")
    missing = workspace.missing_files(folder)
    if missing:
        bad(f"The chat folder {keep(folder)} is missing {', '.join(missing)}.", "run full-fat setup again")
    else:
        ui.ok(f"Chat folder {keep(folder)} is complete.")
    if not shutil.which("uvx") and workspace.find_uvx() == "uvx":
        bad("uv is missing, so the chat app cannot reach JASP.", f"run the Full Fat install line again ({GITHUB})")
    elif not missing:
        import json  # noqa: PLC0415
        server: dict = {}
        try:
            server = json.loads((folder / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["jasp"]
            ok, detail = connector.warm(server, folder)
        except (OSError, ValueError, KeyError) as e:
            ok, detail = False, str(e)
        if ok:
            ui.ok("The link between the chat and JASP starts.")
        elif connector.folder_archive_gone(server):
            # the folder's connector can no longer be downloaded; setup writes one that can
            bad("The link between the chat and JASP does not start.", "run full-fat setup again")
        else:
            bad("The link between the chat and JASP does not start.", connector.explain(detail))
    for x in st.get("launchers", []):
        if not Path(x).exists():
            bad(f"The Full Fat icon {keep(x)} is gone.", "run full-fat setup again")
    ui.say("")
    ui.say("Everything looks fine." if not problems else f"{problems} problem(s) found.")
    return 1 if problems else 0


# ---------------------------------------------------------------------------- uninstall

def remove_chat_folder(folder: Path, ui: UI) -> bool:
    """Delete what Full Fat wrote into the chat folder (the files its manifest lists, unchanged, and its own
    entries in the settings files it merged into), then the folder if nothing else is left. Never a folder
    without Full Fat's manifest. False when you chose to keep Full Fat's files there."""
    if not folder.is_dir():
        return True
    m = workspace.read_manifest(folder)
    if not m:
        ui.say(f"  {keep(folder)} was not made by Full Fat (it has no {workspace.MANIFEST}), so it was left alone.")
        return True
    files = m.get("files") if isinstance(m.get("files"), dict) else {}
    # settings files Full Fat merged into: only its own entries come out, the file goes only when that leaves
    # nothing of yours
    rest, links = workspace.unmerge(folder, m)
    # your own files setup kept under a .old name: put back once Full Fat's file at that name is gone. For a
    # settings file setup could not read, Full Fat's own one goes then, unless you have added to it since.
    aside = sorted(workspace.set_aside(folder, m), key=lambda r: r["file"].count("/"), reverse=True)
    aside = [r for r in aside if os.path.lexists(folder / r["kept_as"])]
    for r in aside:
        u = rest.get(r["file"]) if r.get("unreadable") else None
        if u is not None and not u.data:
            rest[r["file"]] = workspace.Unmerged(u.data, True, u.changed)
    ours, changed = [folder / rel for rel, u in rest.items() if u.delete], []
    write_back = {folder / rel: u.data for rel, u in rest.items() if not u.delete and u.changed}
    for rel, digest in files.items():
        if rel in rest or rel in links:
            continue
        p = folder / rel
        if p.is_file() and not p.is_symlink() and folder.resolve() in p.resolve().parents:
            text = p.read_text(encoding="utf-8", errors="replace")
            (ours if workspace.sha(text) == digest else changed).append(p)
    listed = ({folder / rel for rel in files} | {folder / workspace.MANIFEST} | set(plots.copies(folder))
              | {folder / r["kept_as"] for r in aside})
    # a system file is nobody's only in the chat folder or a folder holding Full Fat's own files
    made_dirs = {str(folder): True, str(plots.Copier([], folder).dest): True}
    for p in [q for q in listed if q != folder]:
        for q in p.parents:
            if q == folder or folder not in q.parents:
                break
            made_dirs[str(q)] = True
    other, system = 0, []
    for root, dirs, names in os.walk(folder):
        for n in names + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
            if Path(root, n) not in listed:
                if n in workspace.SYSTEM_FILES and made_dirs.get(root) and not os.path.islink(os.path.join(root, n)):
                    system.append(Path(root, n))  # Finder's and Explorer's own files, in Full Fat's folders
                else:
                    other += 1
    other += len(changed) + sum(1 for u in rest.values() if not u.delete)
    if other:
        ui.say(f"  The chat folder also has {other} other file(s), folder link(s) or changed file(s). They are kept.")
    if aside:
        ui.say(f"  Full Fat had kept {len(aside)} of your own file(s) under a .old name. They are put back "
               "where Full Fat's file is gone.")
    mine = [p for p, left in write_back.items() if left]
    if mine:
        names = " and ".join(p.relative_to(folder).as_posix() for p in mine)
        ui.say(f"  Your own entries in {names} are kept. Only Full Fat's entries come out.")
    for rel in links:
        ui.say(f"  {keep(folder / rel)} is a link to a file elsewhere, so Full Fat's entry for JASP was left in it.")
    if not ui.yes_no(f"Delete the files Full Fat made in {keep(folder)}?", True, on_eof=False):
        ui.say(f"  Kept {keep(folder)}")
        return False
    plots.clear(folder)  # the plot copies made for the browser
    for p, left in write_back.items():
        try:
            workspace.write_json(p, left)
        except OSError:
            pass
    if other:
        system = []  # they stay with the user's files
    for p in ours + [folder / workspace.MANIFEST] + system:
        try:
            p.unlink()
        except OSError:
            pass
    # then the folders Full Fat made for its files, deepest first, if they are empty now
    made = {q for p in ours + system for q in p.parents if q == folder or folder in q.parents}
    made = {q for q in made if str(q) in made_dirs}
    for d in sorted(made, key=lambda q: len(q.parts), reverse=True):
        try:
            if not d.is_symlink() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass
    for r in aside:  # the deepest first, so nothing is put back through a link put back before it
        back = workspace.put_back(folder, r)
        if back:
            ui.ok(f"Put back your own {keep(folder / r['file'])}")
        elif back is False:
            ui.say(f"  Your own {keep(folder / r['file'])} stays as {keep(folder / r['kept_as'])}, because there "
                   "is a file at its name again.")
        for x in r.get("older", []):
            if os.path.lexists(folder / x):
                ui.say(f"  An older copy of your {r['file']} stays as {keep(folder / x)}")
    if folder.exists():
        ui.ok(f"Removed Full Fat's files. {keep(folder)} still has your own files, so it was kept.")
    else:
        ui.ok(f"Removed {keep(folder)}")
    return True


def trusted_folders(st: dict) -> list[str]:
    """The folders whose Codex trust entry Full Fat added. Full Fat 0.1.0 kept only the last one, as a string."""
    v = st.get("codex_trust_added")
    if isinstance(v, str):
        return [v] if v else []
    return [x for x in v if isinstance(x, str) and x] if isinstance(v, list) else []


def chat_folders(st: dict) -> list[str]:
    """Every chat folder setup made: the state's "dirs" (Full Fat 0.1.0 kept only "dir"), and the folders it
    trusted in Codex (recorded before "dirs" was). Each as chat_path gives it, once: an older Full Fat recorded
    the path as typed, so the same folder may be listed under two names."""
    v = st.get("dirs")
    found = [x for x in v if isinstance(x, str) and x] if isinstance(v, list) else []
    if isinstance(st.get("dir"), str) and st["dir"]:
        found.append(st["dir"])
    out = []
    for x in found + trusted_folders(st):
        try:
            out.append(str(chat_path(x)))
        except (OSError, RuntimeError, ValueError):
            out.append(x)
    return list(dict.fromkeys(out))


def from_0_1_0(st: dict) -> dict:
    """Full Fat 0.1.0 recorded only the last chat folder ("dir") and the last folder it trusted in Codex, and not
    whether it made Codex's settings file. For such a state (no "dirs"), what a newer one would have recorded:
    the default chat folder too when it has Full Fat's manifest, the trust entries in Full Fat's own form for
    the chat folders with a manifest, and Codex's settings file, its backup and folder as Full Fat's, so they
    go once nothing but Full Fat's entries is in them. Empty for a newer state."""
    if "dirs" in st or not isinstance(st.get("dir"), str) or not st["dir"]:
        return {}
    folders = chat_folders(st)
    default = state.default_workspace().expanduser().absolute()  # as 0.1.0 wrote it
    for f in (str(default), str(chat_path(default))):
        if f not in folders and str(chat_path(f)) not in folders and workspace.read_manifest(Path(f)):
            folders.append(str(chat_path(f)))
    trusted = trusted_folders(st)
    for f in folders:
        if not workspace.read_manifest(Path(f)):
            continue
        for form in dict.fromkeys([f, str(Path(f).absolute()), str(chat_path(f))]):
            if form not in trusted and apps.has_trust_block(form):
                trusted.append(form)
    out: dict = {"dirs": folders}
    if trusted:
        out.update(codex_trust_added=trusted, codex_config_made=True, codex_home_made=True,
                   codex_backup_made=True)
    return out


def cmd_uninstall(a, ui: UI) -> int:
    st = state.load()
    st.update(from_0_1_0(st))
    folder = _workspace_from(a, st)
    ui.say("This removes the Full Fat icon and the files Full Fat made in the chat folder, and puts JASP's "
           "setting back as it was.")
    if not ui.yes_no("Go ahead?", True, on_eof=False):
        return 1
    # A launch switches JASP's setting on and keeps records while it opens JASP: don't change those under it
    with link.LaunchLock() as launch:
        try:
            mine = launch.acquire()
        except OSError as e:
            _records_problem(ui, e)
            return 1
        if not mine:
            ui.problem("Full Fat is opening JASP in another window right now, so nothing was removed.")
            ui.say("  Wait until JASP has started (or close that window), then run the uninstall again.")
            return 1
        return _uninstall(a, ui, st, folder)


def _uninstall(a, ui: UI, st: dict, folder: Path) -> int:
    for x in st.get("launchers", []):
        remove_launcher(x, ui)
    kept = [] if remove_chat_folder(folder, ui) else [str(folder)]
    # the other chat folders setup made (setup moved to another folder since): each is offered too
    for other in chat_folders(st):
        p = Path(other)
        if p == folder or not p.is_dir() or not workspace.read_manifest(p):
            continue
        ui.say(f"  Full Fat also made the chat folder {keep(p)} earlier.")
        if not remove_chat_folder(p, ui):
            kept.append(other)
    changes = [c for c in st.get("jasp_changes", []) if isinstance(c, dict) and isinstance(c.get("store"), dict)]
    for c in changes:
        try:
            link.restore(c)
        except OSError as e:
            _setting_problem(ui, jasp.Store.from_json(c["store"]), e, "put JASP's setting back",
                             "then run the uninstall again.")
            return 1
    if changes:
        ui.ok("JASP's connection for chats is back to how it was before Full Fat.")
    trusted = trusted_folders(st)
    left = []
    for folder_added in trusted:
        r = apps.untrust_codex_folder(folder_added)
        if r == "removed":
            ui.ok(f"Removed the Codex trust entry Full Fat had added for {keep(folder_added)}.")
        elif r == "left":
            left.append(folder_added)
            ui.say(f"  Codex's trust entry for {keep(folder_added)} was left in "
                   f"{keep(apps.codex_home() / 'config.toml')}.")
    config_gone = bool(st.get("codex_config_made")) and apps.remove_empty_codex_config(
        trusted, bool(st.get("codex_home_made")), bool(st.get("codex_backup_made")))
    if config_gone:
        ui.ok("Removed Codex's settings file, which Full Fat had made and which is empty now.")
    if trusted:
        backup = apps.codex_home() / "config.toml.before-full-fat"
        if backup.exists():
            ui.say(f"  Codex's settings from before Full Fat are kept in {keep(backup)}")
    folders_left = remove_made_folders(made_folders(st))
    sf = state.state_file()
    if sf.exists():
        sf.unlink()
    if kept or left:
        # Full Fat still has files in a kept folder, or a trust entry it could not take out: remember those
        # (and only those), so a later uninstall, launch or doctor still finds them
        rest = {k: v for k, v in st.items() if k not in ("launchers", "jasp_changes", "dir", "dirs",
                                                          "codex_trust_added", "folders_made")}
        if config_gone or not left:
            for k in ("codex_config_made", "codex_home_made", "codex_backup_made"):
                rest.pop(k, None)
        state.save({**rest, "dir": kept[0] if kept else st.get("dir"), "dirs": kept, "codex_trust_added": left,
                    "folders_made": folders_left})
    for x in kept:
        ui.say(f"  Full Fat's files in {keep(x)} are kept, and Full Fat still knows where they are. To remove "
               f"them later: {keep(launcher.shell_command(['full-fat', 'uninstall', '--dir', x]))}")
    ui.say(f"Backups of JASP's settings are kept in {keep(state.backup_dir())}")
    ui.say("To remove Full Fat itself: uv tool uninstall full-fat")
    return 0


# ---------------------------------------------------------------------------- arguments

def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", help="chat folder (default: '~/Full Fat', or the one used last time)")
    common.add_argument("--yes", "-y", action="store_true",
                        help="don't ask anything: take the defaults, never wait, never install the chat apps "
                             "(for scripts and CI)")
    common.add_argument("--settings-file", help=argparse.SUPPRESS)  # a stand-in JASP settings file (tests, CI)
    common.add_argument("--jasp-version", help="use this JASP version instead of the one found "
                        "(\"auto\" goes back to the one found)")

    p = argparse.ArgumentParser(prog="full-fat", description=__doc__)
    p.add_argument("--version", action="version", version=f"full-fat {__version__}")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("setup", parents=[common], help="set everything up (the default)")
    s.add_argument("--app", choices=["claude", "codex", "both"], help="which chat app to set up")
    s.add_argument("--persona", help="JASP persona: alfred, socrates, evelyn or none (default alfred)")
    s.add_argument("--careful", action=argparse.BooleanOptionalAction, default=None,
                   help="ask before every change to JASP; reading JASP still runs without asking")
    s.add_argument("--no-install-apps", action="store_true", help="don't install Claude Code or Codex")
    s.add_argument("--install-apps", action="store_true",
                   help="install Claude Code or Codex without asking, also with --yes (for CI)")
    s.add_argument("--no-sign-in", action="store_true", help="don't check or start the sign-in")
    s.add_argument("--no-launcher", action="store_true", help="don't make the Full Fat icon")
    s.add_argument("--no-trust", action="store_true", help="don't mark the folder as trusted in Codex")
    s.add_argument("--no-start", action="store_true", help="don't offer to start a chat at the end")
    s.add_argument("--open-in", choices=["app", "browser", "terminal"],
                   help="where chats open (remembered): Claude in the Terminal and the browser (browser, the "
                        "default) or only the Terminal; ChatGPT in the ChatGPT app's Codex side (app) or the "
                        "Terminal. terminal sets both")
    l = sub.add_parser("launch", parents=[common], help="check JASP, then start the chat (the Full Fat icon runs this)")
    l.add_argument("--app", choices=["claude", "codex"], help="which chat app to start")
    l.add_argument("--open-in", choices=["app", "browser", "terminal"],
                   help="where this chat opens: browser or terminal (Claude), app or terminal (ChatGPT)")
    l.add_argument("--install-apps", action="store_true", help=argparse.SUPPRESS)
    l.add_argument("--wait", type=float, help=argparse.SUPPRESS)  # seconds to wait for JASP to answer (CI)
    # the Windows icon's own window: set it up, and keep it open after an error (own_window)
    l.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("doctor", parents=[common], help="check everything and say how to fix problems")
    sub.add_parser("uninstall", parents=[common],
                   help="remove the icon and Full Fat's files in the chat folder, put JASP's setting back")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        argv.insert(0, "setup")
    a = parser().parse_args(argv)
    ui = UI(yes=a.yes)
    window = getattr(a, "window", False)
    if window:
        own_window()
    try:
        code = {"setup": cmd_setup, "launch": cmd_launch, "doctor": cmd_doctor,
                "uninstall": cmd_uninstall}[a.cmd](a, ui)
    except KeyboardInterrupt:
        print("\nStopped. Nothing is broken: run the same thing again to carry on.")
        code = 130
    except Exception:
        if not window:
            raise
        traceback.print_exc()  # before the wait below, so it can be read
        code = 1
    if window and code != 0:  # the window closes when Full Fat ends
        ui.say("")
        try:
            ui.enter("Press Enter to close this window.")
        except KeyboardInterrupt:
            pass
    return code


WINDOWS_UTF8 = 65001


def own_window() -> None:
    """The Windows icon starts Full Fat in a window of its own (launcher.py), with no Command Prompt to set it
    up. So set it up here: the title, and UTF-8 for the chat app's text (Claude Code and Codex inherit the
    window's code page). Elsewhere, and when there is no window, this does nothing."""
    if os.name != "nt":
        return
    try:
        import ctypes  # noqa: PLC0415
        k = ctypes.windll.kernel32
        k.SetConsoleTitleW(launcher.NAME)
        k.SetConsoleCP(WINDOWS_UTF8)
        k.SetConsoleOutputCP(WINDOWS_UTF8)
    except (OSError, AttributeError):
        pass
