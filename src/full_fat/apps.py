"""The AI apps: Claude Code and Codex CLI (finding, installing, sign-in, folder trust) and the ChatGPT desktop app.

Install commands are the providers' official ones (checked 2026-11-22):
- Claude Code, https://code.claude.com/docs/en/setup: `curl -fsSL https://claude.ai/install.sh | bash`
  (macOS, Linux) and `irm https://claude.ai/install.ps1 | iex` (Windows). Installs to ~/.local/bin/claude.
  Git for Windows is optional (without it Claude Code uses PowerShell).
- Codex CLI, https://developers.openai.com/codex/cli: `curl -fsSL https://chatgpt.com/codex/install.sh | sh`
  (macOS, Linux; installs to ~/.local/bin/codex). Windows: https://chatgpt.com/codex/install.ps1 , the
  same installer for PowerShell, installs to %LOCALAPPDATA%\\Programs\\OpenAI\\Codex\\bin. Neither needs
  npm or Homebrew. CODEX_NON_INTERACTIVE=1 skips its "Start Codex now?" question.
Sign-in: `claude auth status` and `codex login status` exit with 0 when signed in.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import tomllib

from . import workspace


@dataclass(frozen=True)
class App:
    key: str
    name: str        # what the user pays for
    product: str     # the app's name
    exe: str
    status: tuple[str, ...]
    login: tuple[str, ...]
    install_posix: str
    install_windows: str

    def candidates(self) -> list[Path]:
        home = Path.home()
        if os.name == "nt":
            local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
            out = [home / ".local" / "bin" / f"{self.exe}.exe"]
            if self.key == "codex":
                out.append(local / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe")
            return out
        return [home / ".local" / "bin" / self.exe, Path("/opt/homebrew/bin") / self.exe,
                Path("/usr/local/bin") / self.exe]


CLAUDE = App("claude", "Claude (Pro or Max)", "Claude Code", "claude", ("auth", "status"),
             ("auth", "login", "--claudeai"),
             "curl -fsSL https://claude.ai/install.sh | bash",
             "irm https://claude.ai/install.ps1 | iex")
CODEX = App("codex", "ChatGPT (Plus or Pro)", "Codex", "codex", ("login", "status"), ("login",),
            "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
            "irm https://chatgpt.com/codex/install.ps1 | iex")
APPS = {"claude": CLAUDE, "codex": CODEX}


def find(app: App) -> str | None:
    env = os.environ.get(f"FULL_FAT_{app.key.upper()}")
    if env:
        return env if Path(env).is_file() else None
    exe = shutil.which(app.exe)
    if exe:
        return exe
    return next((str(c) for c in app.candidates() if c.is_file()), None)


def posix_line(app: App) -> str:
    """The provider's install line for macOS and Linux: with wget when the computer has wget but no curl."""
    line = app.install_posix
    if shutil.which("curl") is None and shutil.which("wget") is not None:
        line = line.replace("curl -fsSL ", "wget -qO- ", 1)
    return line


def install(app: App) -> bool:
    """Run the provider's official installer in this window."""
    env = dict(os.environ, CODEX_NON_INTERACTIVE="1")
    if os.name == "nt":
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", app.install_windows]
    else:
        line = posix_line(app)
        shell = "/bin/bash" if "| bash" in line else "/bin/sh"
        cmd = [shell, "-c", line]
    try:
        r = subprocess.run(cmd, env=env)
    except OSError:
        return False
    return r.returncode == 0 and find(app) is not None


def signed_in(app: App, exe: str) -> bool | None:
    try:
        r = subprocess.run([exe, *app.status], capture_output=True, text=True, errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.returncode == 0


def sign_in(app: App, exe: str) -> bool:
    try:
        subprocess.run([exe, *app.login])
    except OSError:
        return False
    return bool(signed_in(app, exe))


# Words in Codex's error when it can't load a settings file (an older Codex refuses keys it doesn't know)
CODEX_CONFIG_ERROR = ("config", "toml", "parse", "invalid", "unknown field", "unknown variant", "transport")


def codex_folder_problem(exe: str, folder: Path, timeout: float = 30) -> str | None:
    """Does this Codex CLI load the chat folder's settings? The folder's .codex/config.toml uses keys that only
    newer Codex versions know (features.apps, plugins, node_repl switched off; checked with Codex 0.169), and
    Codex refuses the whole file when it can't read it. `codex mcp list` in the folder loads the settings
    without starting anything. Returns Codex's error when it refused them, None when they load or when the
    answer is unclear (no Codex, a timeout, another error)."""
    try:
        r = subprocess.run([exe, "mcp", "list"], cwd=folder, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0:
        return None
    text = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()
    return text[-500:] if any(w in text.lower() for w in CODEX_CONFIG_ERROR) else None


# ---------------------------------------------------------------------------- Codex folder trust

def codex_home() -> Path:
    v = os.environ.get("CODEX_HOME")
    return Path(v) if v else Path.home() / ".codex"


BOM = "\ufeff"


def codex_settings_mistake() -> str | None:
    """Why Codex can't read the user's own settings file (~/.codex/config.toml): "line N" for a TOML mistake, or
    that it isn't UTF-8 text. None when it reads, or when there is none. Codex then fails before it reads
    anything else, so an update doesn't help."""
    import re  # noqa: PLC0415
    cfg = codex_home() / "config.toml"
    try:
        text = cfg.read_bytes().decode("utf-8")
    except OSError:
        return None
    except UnicodeDecodeError:
        return "it is not plain text (UTF-8)"
    try:
        tomllib.loads(text.removeprefix(BOM))
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+)", str(e))
        return f"line {m.group(1)}" if m else "it is not in the right form"
    return None


def read_keep(path: Path) -> str:
    """A text file exactly as it is, line endings included."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write_keep(path: Path, text: str) -> None:
    """Replace a settings file safely: through a symlink to the real file, keeping its permissions."""
    real = Path(os.path.realpath(path))
    real.parent.mkdir(parents=True, exist_ok=True)
    tmp = real.with_name(real.name + ".full-fat-tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        if real.exists():
            shutil.copymode(real, tmp)
        os.replace(tmp, real)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _toml_key(path: str) -> str:
    if "'" not in path:
        return f"'{path}'"
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def codex_trust_state(config_text: str, folder: str) -> str | None:
    """'trusted', 'untrusted', None (no entry), or 'unreadable' (the file doesn't parse, or its `projects`
    entry has a shape Full Fat won't add to)."""
    try:
        data = tomllib.loads(config_text.removeprefix(BOM))  # Codex accepts a leading byte order mark
    except tomllib.TOMLDecodeError:
        return "unreadable"
    projects = data.get("projects")
    if projects is None:
        return None
    if not isinstance(projects, dict):  # [[projects]], projects = "x": Full Fat can't tell where an entry goes
        return "unreadable"
    want = os.path.normcase(os.path.normpath(folder))
    for k, v in projects.items():
        if os.path.normcase(os.path.normpath(k)) == want:
            if not isinstance(v, dict):
                return "unreadable"
            level = v.get("trust_level")
            return level if level in ("trusted", "untrusted") else "unreadable"
    return None


def codex_trust_text(config_text: str, folder: str) -> str | None:
    """The config with a trust entry for folder appended, or None when nothing should change.

    Only appends a new [projects."<folder>"] table: other projects' entries and everything else stay
    byte for byte. Codex's own documented setting: projects.<path>.trust_level = "trusted".
    """
    state = codex_trust_state(config_text, folder)
    if state is not None:
        return None
    nl = _newline(config_text)
    if not config_text or config_text.endswith(nl + nl):
        sep = ""
    elif config_text.endswith(nl):
        sep = nl
    else:  # no final line break: add just one, so removing the block can tell and restore the file exactly
        sep = nl
    return config_text + sep + trust_block(folder, nl)


def trust_codex_folder(folder: Path) -> str:
    """Mark the folder as trusted for Codex. Returns 'added', 'already', 'untrusted' or 'skipped'.

    'skipped' means the file is left untouched: it can't be read, or can't safely take a new entry."""
    cfg = codex_home() / "config.toml"
    try:
        text = read_keep(cfg) if cfg.is_file() else ""
    except (OSError, UnicodeDecodeError):
        return "skipped"
    state = codex_trust_state(text, str(folder))
    if state == "trusted":
        return "already"
    if state == "untrusted":
        return "untrusted"
    if state == "unreadable":
        return "skipped"
    new = codex_trust_text(text, str(folder))
    if new is None:
        return "already"
    try:  # never write a file Codex can't read
        if codex_trust_state(new, str(folder)) != "trusted":
            return "skipped"
    except Exception:  # noqa: BLE001
        return "skipped"
    backup = cfg.with_name("config.toml.before-full-fat")
    made_backup = False
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        if cfg.is_file() and not backup.exists():
            shutil.copy2(cfg, backup)
            made_backup = True
        write_keep(cfg, new)
    except OSError:  # read-only file or folder, a folder where the file should be: leave it alone
        if made_backup:
            backup.unlink(missing_ok=True)
        return "skipped"
    return "added"


def trust_block(folder: str, nl: str = "\n") -> str:
    return f"[projects.{_toml_key(folder)}]{nl}trust_level = \"trusted\"{nl}"


def has_trust_block(folder: str) -> bool:
    """Codex's settings file holds the trust entry for the folder exactly as Full Fat writes it."""
    try:
        text = read_keep(codex_home() / "config.toml")
    except (OSError, UnicodeDecodeError):
        return False
    return trust_block(folder, _newline(text)) in text


def untrust_codex_folder(folder: str) -> str:
    """Remove the trust entry Full Fat added, and nothing else. Returns 'removed', 'absent' or 'left'."""
    cfg = codex_home() / "config.toml"
    if not cfg.is_file():
        return "absent"
    try:
        text = read_keep(cfg)
    except (OSError, UnicodeDecodeError):
        return "left"
    nl = _newline(text)
    block = trust_block(folder, nl)
    if block not in text:
        return "absent" if codex_trust_state(text, folder) is None else "left"
    i = text.rindex(block)
    before, after = text[:i], text[i + len(block):]
    # Keys written below the block belong to its table. Removing the header would move them into the table
    # above, so the block is only removed when a new table or the end of the file follows it.
    rest = [ln.strip() for ln in after.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if rest and not rest[0].startswith("["):
        return "left"
    if (before.strip() and before.endswith(nl) and not before.endswith(nl + nl)
            and (not after or after.startswith(nl))):
        # the file had no final line break before Full Fat added the block. Not when a table follows straight
        # after: the user changed the lines around the block, and taking the line break would glue two lines
        new = before[:-len(nl)] + after
    else:
        new = before.rstrip("\r\n") + (nl if before.strip() else "") + after
    try:
        if codex_trust_state(new, folder) is not None or (
                tomllib.loads(new.removeprefix(BOM)) != _without(tomllib.loads(text.removeprefix(BOM)), folder)):
            return "left"
    except tomllib.TOMLDecodeError:
        return "left"
    try:
        write_keep(cfg, new)
    except OSError:
        return "left"
    return "removed"


def _only_trust_blocks(path: Path, folders: list[str]) -> bool:
    """The file holds nothing but Full Fat's trust blocks for these folders (or nothing at all)."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        text = read_keep(path)
    except (OSError, UnicodeDecodeError):
        return False
    for f in folders:
        text = text.replace(trust_block(f, _newline(text)), "")
    return not text.strip()


def remove_empty_codex_config(folders: list[str] = (), home_too: bool = False, backup_too: bool = False) -> bool:
    """Delete ~/.codex/config.toml if it holds nothing (only for a file Full Fat made: the caller checks). With
    backup_too (setup made the backup, from its own file, when a second chat folder was trusted) also the backup
    if it holds only Full Fat's trust blocks for these folders. With home_too the Codex folder as well if that
    is empty then (Full Fat made it too)."""
    cfg = codex_home() / "config.toml"
    if not _only_trust_blocks(cfg, []):
        return False
    try:
        cfg.unlink()
    except OSError:
        return False
    backup = cfg.with_name("config.toml.before-full-fat")
    if backup_too and _only_trust_blocks(backup, list(folders)):
        try:
            backup.unlink()
        except OSError:
            pass
    if home_too:
        try:
            home = codex_home()
            if not home.is_symlink() and not any(home.iterdir()):
                home.rmdir()
        except OSError:
            pass
    return True


def _without(data: dict, folder: str) -> dict:
    out = dict(data)
    projects = {k: v for k, v in (out.get("projects") or {}).items() if k != folder}
    if projects:
        out["projects"] = projects
    else:
        out.pop("projects", None)
    return out


# ---------------------------------------------------------------------------- starting the chat

def claude_settings_files(folder: Path) -> list[Path]:
    """Claude Code's settings that can choose the model, lowest precedence first: the user's own, the chat
    folder's shared and local files, then the administrator's (managed) file and its drop-in folder."""
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    managed = claude_managed_dir()
    try:
        drop_ins = sorted(p for p in (managed / "managed-settings.d").glob("*.json") if not p.name.startswith("."))
    except OSError:
        drop_ins = []
    # managed-settings.json is merged first, then the drop-ins in alphabetical order (later wins)
    return [user / "settings.json", folder / ".claude" / "settings.json", folder / ".claude" / "settings.local.json",
            managed / "managed-settings.json", *drop_ins]


def claude_managed_dir(platform: str | None = None) -> Path:
    """Where an administrator puts Claude Code's managed settings (code.claude.com/docs/en/managed-settings,
    checked 2026-12-08). MDM profiles and the Windows registry are not read."""
    platform = platform or sys.platform
    if platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if platform.startswith("win"):
        return Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "ClaudeCode"
    return Path("/etc/claude-code")


def _json_files(paths: list[Path]) -> list[tuple[Path, dict]]:
    """The settings files that read as JSON objects, in the given order. A leading byte order mark is skipped."""
    out = []
    for p in paths:
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append((p, data))
    return out


FAMILIES = ("opus", "sonnet", "haiku", "fable")
# In the user's settings file Claude Code ignores a top-level effortLevel for these models and newer ones
# (settings-reference, effortLevel)
EFFORT_KEY_IGNORED_FROM = {"opus": (5, 5), "sonnet": (5, 5), "haiku": (5, 5), "fable": (5, 2)}


# The version each alias ("opus", "sonnet", ...) starts now on Anthropic's own service (model-config, checked
# 2026-12-08; tests/test_network.py checks it). Move these with Claude Code's newest models.
ALIAS_VERSIONS = {"opus": (5, 5), "sonnet": (5, 5), "haiku": (5, 5), "fable": (5, 2)}
# Aliases that run more than one family: opusplan plans with opus and works with sonnet
ALIAS_FAMILIES = {"opusplan": ("opus", "sonnet")}


def _alias(name: str) -> str:
    """The alias a model name is ("opus", "opusplan", ...), without a "[1m]" suffix, or ""."""
    import re  # noqa: PLC0415
    low = re.sub(r"\[[^\]]*\]$", "", name.strip().lower())  # "[1m]": the same model with a longer context
    return low if low in ALIAS_VERSIONS or low in ALIAS_FAMILIES else ""


def _model_family(name: str) -> tuple[str | None, tuple[int, int] | None]:
    """A model name's family (opus, sonnet, haiku, fable) and version: "claude-opus-4-7" and a provider's
    "us.anthropic.claude-opus-4-7-v1:0" are ("opus", (4, 7)), the alias "opus" (also "opus[1m]") is the version
    it starts now, "opusplan" is Opus's, and a name without a readable version (an old dated one) is (family,
    None)."""
    import re  # noqa: PLC0415
    alias = _alias(name)
    if alias:
        fam = ALIAS_FAMILIES.get(alias, (alias,))[0]
        return fam, ALIAS_VERSIONS[fam]
    low = name.strip().lower()
    fam = next((f for f in FAMILIES if f in low), None)
    if fam is None:
        return None, None
    m = re.search(fam + r"-(\d{1,2})(?:[-.](\d{1,2}))?(?!\d)", low)
    return fam, ((int(m.group(1)), int(m.group(2) or 0)) if m else None)


def _same_model(a: str, b: str) -> bool:
    """Is a `modelSettings` key (b) the model that runs (a)? Same family and version; only when neither name has
    a readable version, the same family. An alias also takes any newer version of its family, so a level /effort
    saves after the alias moved on still counts before ALIAS_VERSIONS is updated."""
    (fa, va), (fb, vb) = _model_family(a), _model_family(b)
    if fa is None or fb is None:
        return a.strip().lower() == b.strip().lower()
    for x, y in ((a, b), (b, a)):
        alias = _alias(x)
        if alias:
            fams = ALIAS_FAMILIES.get(alias, (alias,))
            fy, vy = _model_family(y)
            return fy in fams and vy is not None and vy >= ALIAS_VERSIONS[fy]
    if va is not None and vb is not None:
        return fa == fb and va == vb
    return fa == fb and va is None and vb is None


def _user_effort_key_ignored(model: str) -> bool:
    fam, version = _model_family(model)
    return fam is not None and version is not None and version >= EFFORT_KEY_IGNORED_FROM[fam]


def claude_choices(folder: Path) -> tuple[bool, bool]:
    """Has the user (or their administrator) chosen Claude Code's model, and its effort for the model that will
    run? Read from the environment, the settings files' `env` blocks, `model`, `effortLevel` and the per-model
    `modelSettings` (where /effort saves a level)."""
    paths = claude_settings_files(folder)
    files = _json_files(paths)
    # an `env` block replaces the shell's value, and later (higher) files win (env-vars, Precedence)
    env = dict(os.environ)
    for _, data in files:
        if isinstance(data.get("env"), dict):
            env.update({k: v for k, v in data["env"].items() if isinstance(v, str)})

    def var(name: str) -> str:
        return (env.get(name) or "").strip()

    default = var("ANTHROPIC_DEFAULT_MODEL")
    if default.lower() in IGNORED_DEFAULT_MODELS:
        default = ""
    file_model = next((d["model"] for _, d in reversed(files) if isinstance(d.get("model"), str) and d["model"]), "")
    model = var("ANTHROPIC_MODEL") or file_model or default
    chose_model = bool(model)
    running = model or workspace.CLAUDE_MODEL
    if var("CLAUDE_CODE_EFFORT_LEVEL"):
        return chose_model, True
    chose_effort = False
    for path, data in files:
        per_model = data.get("modelSettings")
        if isinstance(per_model, dict) and any(isinstance(v, dict) and "effortLevel" in v and _same_model(k, running)
                                               for k, v in per_model.items()):
            chose_effort = True
        if "effortLevel" in data:
            ignored = path == paths[0] and _user_effort_key_ignored(running)
            chose_effort = chose_effort or not ignored
    return chose_model, chose_effort


def _toml_keys(paths: list[Path], user: Path | None = None) -> set[str]:
    """The top-level keys of Codex's settings files, a leading byte order mark skipped. In the user's file
    (user), the keys of the profile its `profile` key selects count too: Codex before 0.134 reads them."""
    keys: set[str] = set()
    for p in paths:
        try:
            data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
            continue
        keys |= set(data)
        profiles = data.get("profiles")
        if p == user and isinstance(data.get("profile"), str) and isinstance(profiles, dict):
            active = profiles.get(data["profile"])
            if isinstance(active, dict):
                keys |= set(active)
    return keys


# Values of ANTHROPIC_DEFAULT_MODEL that Claude Code ignores (code.claude.com/docs/en/model-config)
IGNORED_DEFAULT_MODELS = ("default", "inherit", "opusplan", "haiku")


WINDOWS = os.name == "nt"

# The last line of an npm command shim (github.com/npm/cmd-shim, lib/index.js) that runs a script with Node:
#   newer cmd-shim:       ... & "%_prog%"  "%dp0%\node_modules\...\cli.js" %*
#   older:                "%~dp0\node.exe"  "%~dp0\node_modules\...\cli.js" %*   (and node  "%~dp0\..." %*)
# and one that runs a program directly: "%dp0%\node_modules\...\x.exe"   %*
# Anything else in between (options for Node from the script's first line) doesn't match, and the shim is kept.
NPM_SHIM_NODE = re.compile(r'(?:"%_prog%"|"%~dp0\\node\.exe"|\bnode)\s+"(?:%dp0%|%~dp0)\\(?P<target>[^"%*]+)"\s+%\*$')
# cmd-shim sets the program it runs with SET "_prog=...": Node next to the shim, or node on PATH
NPM_SHIM_PROG = re.compile(r'^\s*SET\s+"_prog=(?P<prog>[^"]*)"\s*$', re.IGNORECASE)
NODE_PROGS = {"%dp0%\\node.exe", "node"}
NPM_SHIM_EXE = re.compile(r'(?:^|&\s*)"(?:%dp0%|%~dp0)\\(?P<target>[^"%*]+\.exe)"\s+%\*$', re.IGNORECASE)


def npm_shim_target(shim: str | Path) -> list[str] | None:
    """What an npm .cmd shim (npm's claude.cmd or codex.cmd on Windows) runs: Node and the script, or the
    program, so Full Fat can start that itself. A .cmd runs through cmd.exe, which is then the process Full Fat
    waits for (and in shims from npm 6 and older asks "Terminate batch job (Y/N)?" after a Ctrl+C). None when
    the file is not a shim of a form Full Fat knows, %_prog% is not Node, or what it runs isn't there or isn't
    a real program yet: then the .cmd is used as it is."""
    shim = Path(shim)
    if shim.suffix.lower() != ".cmd":
        return None
    try:
        lines = shim.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    progs = {m["prog"].lower() for m in map(NPM_SHIM_PROG.search, lines) if m}
    for line in reversed(lines):
        line = line.strip()
        m = NPM_SHIM_NODE.search(line)
        if m and '"%_prog%"' in line and not (progs and progs <= NODE_PROGS):
            return None  # %_prog% is some other program (a script with another interpreter)
        if m:
            script = shim.parent.joinpath(*m["target"].split("\\"))
            node = shim.parent / "node.exe"
            node_path = str(node) if node.is_file() else shutil.which("node")
            if script.is_file() and node_path and node_path.lower().endswith(".exe"):
                return [node_path, str(script)]
            return None
        m = NPM_SHIM_EXE.search(line)
        if m:
            program = shim.parent.joinpath(*m["target"].split("\\"))
            try:  # a real program starts with "MZ"; Claude Code's npm package has a small placeholder there
                with open(program, "rb") as f:  # until its install step has run
                    return [str(program)] if f.read(2) == b"MZ" else None
            except OSError:
                return None
    return None


def chat_program(exe: str) -> list[str]:
    """How to start the chat app: on Windows an npm shim is unwrapped (npm_shim_target), so no cmd.exe sits
    between the window and the chat, and the process Full Fat waits for is the chat app itself."""
    return (npm_shim_target(exe) if WINDOWS else None) or [exe]


def launch_command(app: App, exe: str, intro: str, folder: Path | None = None,
                   remote_name: str | None = None) -> list[str]:
    """The chat app's command. It starts on the top model at high effort, unless the user already chose the
    model or effort another way (for example after /model or /effort saved a default): then that one wins.
    Claude Code (code.claude.com/docs/en/model-config, settings, settings-reference and managed-settings,
    checked 2026-12-08): --model wins over ANTHROPIC_MODEL, both over a settings file's `model` (a managed
    one too), all of them over ANTHROPIC_DEFAULT_MODEL. CLAUDE_CODE_EFFORT_LEVEL wins over --effort, which wins
    over `effortLevel` and `modelSettings`. See claude_choices. Codex
    (learn.chatgpt.com/docs/config-file/config-basic): command-line options win over every settings file.
    remote_name (Claude Code only): also open the chat on claude.ai/code under that name (Remote Control)."""
    folder = Path(folder) if folder else Path.cwd()
    cmd = chat_program(exe)
    if app.key == "claude":
        chose_model, chose_effort = claude_choices(folder)
        if not chose_model:
            cmd += ["--model", workspace.CLAUDE_MODEL]
        if not chose_effort:
            cmd += ["--effort", workspace.CLAUDE_EFFORT]
        if remote_name:
            cmd += ["--remote-control", remote_name]
    else:
        user = codex_home() / "config.toml"
        have = _toml_keys([user, folder / ".codex" / "config.toml"], user)
        if "model" not in have:
            cmd += ["-m", workspace.CODEX_MODEL]
        if "model_reasoning_effort" not in have:
            cmd += ["-c", f'model_reasoning_effort="{workspace.CODEX_EFFORT}"']
    return cmd + [intro]


# ---------------------------------------------------------------------------- the ChatGPT desktop app
#
# The ChatGPT desktop app (macOS, Windows, Linux) has a ChatGPT side and a Codex side. Only the Codex side uses the
# chat folder's .codex/config.toml and AGENTS.md (checked with chatgpt-bin 26.1111 and its bundled Codex 0.169 on
# Linux). The app keeps Codex's codex:// link for compatibility; codex://threads/new opens a new chat, `path` (an
# absolute folder) is the folder it works in and `prompt` the first message
# (https://learn.chatgpt.com/docs/reference/commands). `mode=codex` opens it on the Codex side.

MAC_APP_DIRS = ("/Applications", "~/Applications")
MAC_APP_NAMES = ("ChatGPT.app", "Codex.app")


def deep_link(folder: Path, prompt: str) -> str:
    """The link that opens a new chat on the app's Codex side in folder, with prompt as its first message.
    Everything is percent-encoded, so a space ("Full Fat") becomes %20 and never a +."""
    from urllib.parse import quote  # noqa: PLC0415
    params = {"path": str(folder), "mode": "codex", "prompt": prompt}
    return "codex://threads/new?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in params.items())


def _mac_bundle_has_codex_link(bundle: Path) -> bool:
    import plistlib  # noqa: PLC0415
    try:
        with open(bundle / "Contents" / "Info.plist", "rb") as f:
            info = plistlib.load(f)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False
    for t in info.get("CFBundleURLTypes") or []:
        if isinstance(t, dict) and "codex" in [str(s).lower() for s in t.get("CFBundleURLSchemes") or []]:
            return True
    return False


def _mac_handler() -> bool:
    """Ask macOS which app opens codex:// links (the app may live somewhere other than /Applications)."""
    script = ('ObjC.import("AppKit"); var u = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL('
              '$.NSURL.URLWithString("codex://threads/new")); u.isNil() ? "" : u.path.js')
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", script], capture_output=True, text=True,
                           errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip().endswith(".app")


def _linux_handler() -> bool:
    try:
        r = subprocess.run(["xdg-mime", "query", "default", "x-scheme-handler/codex"], capture_output=True,
                           text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def _windows_handler() -> bool:
    try:
        import winreg  # noqa: PLC0415
    except ImportError:
        return False
    for root, key in ((winreg.HKEY_CURRENT_USER, r"Software\Classes\codex"), (winreg.HKEY_CLASSES_ROOT, "codex")):
        try:
            with winreg.OpenKey(root, key) as k:
                winreg.QueryValueEx(k, "URL Protocol")
                return True
        except OSError:
            continue
    return False


def desktop_app_found(platform: str | None = None) -> bool:
    """Is a ChatGPT desktop app installed that opens codex:// links? FULL_FAT_CHATGPT_APP=none says no (tests,
    CI, or to keep the chat in the Terminal), any other value yes."""
    env = os.environ.get("FULL_FAT_CHATGPT_APP")
    if env:
        return env.lower() not in ("none", "0", "no")
    platform = platform or sys.platform
    if platform == "darwin":
        bundles = [Path(d).expanduser() / n for d in MAC_APP_DIRS for n in MAC_APP_NAMES]
        return any(_mac_bundle_has_codex_link(b) for b in bundles if b.is_dir()) or _mac_handler()
    if platform.startswith("win"):
        return _windows_handler()
    return _linux_handler()


def open_desktop_app(url: str, platform: str | None = None, wait: float = 20) -> bool:
    """Hand the codex:// link to the system, which opens the app. False when that fails (no app takes it)."""
    return open_link(url, platform, wait)


def open_link(url: str, platform: str | None = None, wait: float = 20) -> bool:
    """Hand a link to the system, which opens it in the app for it (the browser for https). False when that
    fails (no app takes the link)."""
    platform = platform or sys.platform
    try:
        if platform.startswith("win"):
            os.startfile(url)  # type: ignore[attr-defined]  # raises OSError when no app takes the link
            return True
        cmd = ["open", url] if platform == "darwin" else ["xdg-open", url]
        # its own session, so closing the Terminal window afterwards can't stop the app
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except (OSError, AttributeError):
        return False
    try:
        return p.wait(timeout=wait) == 0
    except subprocess.TimeoutExpired:
        return True  # still handing the link over (some systems wait for the app): it was accepted
