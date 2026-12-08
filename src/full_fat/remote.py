"""Claude chats that also open in the browser (Claude Code's Remote Control).

`claude --remote-control "Full Fat"` starts the usual chat in the Terminal and also lists it as "Full Fat" at
https://claude.ai/code, where the user can read and type in a browser (checked with Claude Code 2.1.330 on a Max
plan). Approval questions show in both places. Closing the Terminal ends the chat, and /exit in the Terminal
archives the browser session. It needs a Pro or Max plan signed in with a Claude account: not an API key, not
a custom ANTHROPIC_BASE_URL or a cloud provider. On Team and Enterprise plans an admin must allow it.

How the browser opens: Full Fat starts Claude Code in the same Terminal window and waits for it (the Terminal
works as usual: Claude Code reads and writes it directly, and Full Fat leaves Ctrl+C to it). Meanwhile a helper
thread of Full Fat waits until Claude Code records the browser session for its process and then opens it.
Claude Code 2.1.330 writes `<config dir>/sessions/<pid>.json` with `bridgeSessionId` ("session_...") once
Remote Control is connected; https://claude.ai/code/<that ID> is the link Claude Code itself prints. When
Claude Code is npm's `claude.cmd` (Windows), the process Full Fat starts is cmd.exe, not Claude Code, so the
helper looks instead for the one record made after the start with the chat folder as its `cwd`. That file
is Claude Code's own and may change, so when it never shows up the helper opens nothing, and the Terminal text
tells the user where to find the chat. Reading Claude Code's printed link instead would need Full Fat to sit
between Claude Code and the Terminal, which breaks the Terminal chat on some systems.

Full Fat waits rather than handing the process over (exec) so that it can tell when Claude Code refuses Remote
Control (an admin can switch it off for a Team, Enterprise or Education plan; only a Max plan was tried): if
Claude Code ends with an error within a few seconds and nothing opened, Full Fat starts the chat again in the
Terminal only (cli.run_chat, refused below).

The same helper copies JASP's plot images into the chat folder while the chat runs (plots.py), because the
browser only opens files inside the folder the chat runs in. It stops when Claude Code ends.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import apps, plots

NAME = "Full Fat"  # the name the chat has at claude.ai/code
CODE_URL = "https://claude.ai/code"
SESSION_ID = re.compile(r"session_[A-Za-z0-9]{8,64}")
# Signs that Claude Code is not using a Claude account (API key, own server or a cloud provider)
NOT_ACCOUNT_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                   "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
WAIT_FOR_SESSION = 15 * 60  # seconds: the first chat starts with welcome screens and the trust question


def claude_config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def unavailable(exe: str) -> str | None:
    """Why this Claude Code can't open the chat in the browser: "account" (no Claude account sign-in, or it
    can't tell), "old" (no Remote Control in this version), or None when it can. Reads only the kind of sign-in
    from `claude auth status`, never names or tokens."""
    if any(os.environ.get(k) for k in NOT_ACCOUNT_ENV):
        return "account"
    try:
        r = subprocess.run([exe, "auth", "status"], capture_output=True, encoding="utf-8", errors="replace",
                           timeout=60)
        info = json.loads(r.stdout) if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        info = {}
    if not isinstance(info, dict) or info.get("authMethod") != "claude.ai" or \
            info.get("apiProvider", "firstParty") != "firstParty":
        return "account"
    try:
        r = subprocess.run([exe, "--help"], capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return "old"
    return None if "--remote-control" in (r.stdout or "") + (r.stderr or "") else "old"


def session_url(pid: int, since: float, config: Path | None = None) -> str | None:
    """The browser link of the Remote Control chat that Claude Code process pid started (after since)."""
    try:
        data = json.loads(((config or claude_config_dir()) / "sessions" / f"{pid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("pid") != pid:
        return None
    started = data.get("startedAt")
    if isinstance(started, (int, float)) and started < (since - 60) * 1000:
        return None  # left over from an earlier program with the same process ID
    sid = data.get("bridgeSessionId")
    if isinstance(sid, str) and SESSION_ID.fullmatch(sid):
        return f"{CODE_URL}/{sid}"
    return None


SAME_START = 1  # seconds of leeway: Full Fat reads the clock just after it starts Claude Code, which is later


def _same_folder(a: str, b: Path) -> bool:
    if os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(str(b))):
        return True
    try:  # the same folder written another way (a short 8.3 name, a link)
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def folder_session_url(folder: Path, since: float, config: Path | None = None) -> str | None:
    """The browser link of the one interactive Claude Code session started in folder after since. Only a
    fallback, for a Claude Code that still runs through a batch file (a .cmd that apps.npm_shim_target doesn't
    know): there the process Full Fat started is cmd.exe, and Claude Code's record is under its own process ID.
    With two such sessions (two chats in the same folder started at once) it can't tell which is this one, so
    it opens neither."""
    found = []
    for f in ((config or claude_config_dir()) / "sessions").glob("*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get("cwd"), str):
            continue
        if data.get("kind", "interactive") != "interactive":  # not a chat in a window (older records have none)
            continue
        started = data.get("startedAt")
        if not isinstance(started, (int, float)) or started < (since - SAME_START) * 1000:
            continue
        if _same_folder(data["cwd"], folder):
            found.append(data.get("bridgeSessionId"))
    if len(found) == 1 and isinstance(found[0], str) and SESSION_ID.fullmatch(found[0]):
        return f"{CODE_URL}/{found[0]}"
    return None


def through_batch_file(args) -> bool:
    """Does this command run through cmd.exe (a .cmd or .bat program, such as npm's claude.cmd)?"""
    program = args[0] if isinstance(args, (list, tuple)) and args else args
    return isinstance(program, (str, os.PathLike)) and str(program).lower().endswith((".cmd", ".bat"))


def alive(pid: int) -> bool:
    if os.name == "nt":
        return True  # os.kill would end the process on Windows; the helper passes still_running there
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch(pid: int, folder: Path, plot_dirs: list[Path], since: float, still_running=None,
          open_link=None, interval: float = 1.0, wait: float = WAIT_FOR_SESSION,
          clock=time.monotonic, sleep=time.sleep, state: dict | None = None, by_folder: bool = False) -> str | None:
    """Open the chat in the browser once Claude Code has it, and copy JASP's plots into the folder, until the
    chat ends. Returns the link it opened, if any. state, when given, is kept up to date while the chat runs:
    "opening" is the link being handed to the system, "answered" is set once the system took or refused it,
    "opened" is the link once the system took it, and "problem" a plain message when the plot copies can't
    be listed. by_folder: pid is cmd.exe's, so find Claude Code's record by folder and start time instead."""
    state = {} if state is None else state
    still_running = still_running or (lambda: alive(pid))
    open_link = open_link or apps.open_link
    copier = plots.Copier(plot_dirs, folder)  # copies from earlier chats stay: they may link to them

    def tick() -> None:
        if "opening" not in state and clock() < end_wait:
            url = session_url(pid, since) or (folder_session_url(folder, since) if by_folder else None)
            if url:
                state["opening"] = url  # tried once: a link the system refused is not tried again
                try:
                    if open_link(url):
                        state["opened"] = url
                finally:
                    state["answered"] = True  # the system took the link or refused it
        try:
            copier.sync()
        finally:
            if copier.problem:
                state["problem"] = copier.problem

    end_wait = clock() + wait
    while still_running():
        try:
            tick()
        except Exception:  # noqa: BLE001  # one bad tick must not stop the link or the plot copies
            pass
        sleep(interval)
    try:
        copier.sync()
    except Exception:  # noqa: BLE001
        pass
    if copier.problem:
        state["problem"] = copier.problem
    return state.get("opened")


QUICK_EXIT = 15  # seconds: a chat that ends with an error this soon was refused, not used
CTRL_C_EXITS = (130, 0xC000013A)  # quitting with Ctrl+C (POSIX shells, Windows)


def refused(code: int, seconds: float, opened: str | None) -> bool:
    """Did Claude Code refuse Remote Control? An admin can switch it off for a Team, Enterprise or Education
    plan; then `claude --remote-control` stops with an error before the student could have chatted. A chat
    that ended normally (0), with Ctrl+C or by a signal, that ran longer, or that opened in the browser was
    not refused."""
    return code > 0 and code not in CTRL_C_EXITS and seconds < QUICK_EXIT and not opened


class Helper(threading.Thread):
    """The helper as a thread of Full Fat, which waits for Claude Code to finish."""

    def __init__(self, proc: subprocess.Popen, folder: Path, plot_dirs: list[Path]):
        super().__init__(daemon=True)
        self.proc, self.folder, self.plot_dirs = proc, folder, plot_dirs
        self.since = time.time()
        self.by_folder = through_batch_file(getattr(proc, "args", None))
        self.stop = threading.Event()
        self.state: dict = {}  # filled by watch while the chat runs

    @property
    def opened(self) -> str | None:
        return self.state.get("opened")

    @property
    def problem(self) -> str | None:
        """A plain message for after the chat when the plot copies could not be listed."""
        return self.state.get("problem")

    def run(self) -> None:
        try:
            watch(self.proc.pid, self.folder, self.plot_dirs, self.since,
                  still_running=lambda: self.proc.poll() is None and not self.stop.is_set(), state=self.state,
                  by_folder=self.by_folder)
        except Exception:  # noqa: BLE001  # the helper must never fail into the chat
            pass

    def finish(self, timeout: float = 5) -> str | None:
        """Stop the helper (after a last copy of the plots) and return the link it opened, if any. A link
        still being handed to the system when the wait runs out counts as opened: the system has it."""
        self.stop.set()
        self.join(timeout)
        if self.opened is None and self.is_alive() and not self.state.get("answered"):
            return self.state.get("opening")
        return self.opened


def start_thread(proc: subprocess.Popen, folder: Path, plot_dirs: list[Path]) -> Helper:
    t = Helper(proc, folder, plot_dirs)
    t.start()
    return t
