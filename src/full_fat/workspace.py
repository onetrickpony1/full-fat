"""Build the folder that Claude Code and Codex open in.

Generated files and what each is for:
- AGENTS.md: the instructions both apps read. templates/environment.md (how this setup differs from the chat
  inside JASP), then JASP's system prompt, then "Persona Prompt:" with the persona indented, as
  Desktop/ai/aiBridge.cpp (v0.98.1 lines 569-590) builds JASP's own request.
- CLAUDE.md: one line, @AGENTS.md, so Claude Code reads AGENTS.md too.
- .mcp.json: tells Claude Code how to start jasp-mcp.
- .claude/settings.json: which JASP tools run without asking and which ask, the "default" permission mode, and
  the tools that are switched off (shell, file edits). Not the model or effort (see apps.launch_command).
- .claude/commands/annotate.md: the /annotate command, with JASP's annotation prompt.
- .codex/config.toml: the same for Codex (used once the folder is trusted).
- jasp/: the downloaded prompts and where they came from (source.txt).
- .full-fat.json: what Full Fat wrote, so a rerun can tell your own changes from its own files.

A rerun never deletes your files. JSON settings are merged. A text file you changed is kept next to the new
one as <name>.old-<date>. Full Fat never writes through a link: the link is kept under that name instead.
Full Fat's own files that a rerun no longer writes (a persona JASP dropped) are
deleted only while they are exactly as Full Fat wrote them.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from . import __version__
from .jasp import rpc_url
from .prompts import Prompts

# jasp-stats/jasp-mcp pull request #2 (2026-11-03, on top of main 72d9d7be): a busy JASP no longer makes the
# connector drop all its tools. The commit is on a fork, but GitHub serves it from jasp-stats' archive link too
# (it is kept as the pull request's ref, refs/pull/2/head). Move to main once #2 is merged.
JASP_MCP_SHA = "6f675f63977073d342a5f1998fe99c3511190924"
# If that commit is ever gone (for example after a force-push to the pull request's branch), setup writes the
# connector from main's commit instead (connector.pick_url): the tools then vanish for a moment while JASP is
# busy again, but the chat works.
JASP_MCP_FALLBACK_SHA = "72d9d7be9c003b9681b40871ee5850795108e5ab"  # jasp-stats/jasp-mcp main, 2026-05-13
# jasp-mcp crashes with the MCP Python SDK 2.x ("'Server' object has no attribute 'list_tools'"),
# so uvx is told to use mcp<2 (pull request #1, not merged yet). It is fetched as a GitHub archive, not
# git+https, because fresh Macs and Windows PCs have no git (on a Mac, calling git opens Apple's "install
# developer tools" dialog instead).


def archive_url(sha: str) -> str:
    return f"https://github.com/jasp-stats/jasp-mcp/archive/{sha}.zip"


JASP_MCP_URL = archive_url(JASP_MCP_SHA)
JASP_MCP_FALLBACK_URL = archive_url(JASP_MCP_FALLBACK_SHA)
# Compiled packages are taken only as ready-made wheels: if the newest version has none for this computer, uv
# picks the newest one that does (for example cryptography 50.0.2 has no wheel for Intel Macs, so they get
# 48.0.1). Building one needs Rust and a compiler, which most computers lack. jasp-mcp itself is still built
# from its source archive (a plain `--no-build` would stop that too).
WHEEL_ONLY = ["cryptography", "cffi", "pydantic-core", "rpds-py"]


def uvx_args(url: str = JASP_MCP_URL) -> list[str]:
    return [a for p in WHEEL_ONLY for a in ("--no-build-package", p)] + [
        "--with", "mcp<2", "--from", f"jasp-mcp @ {url}", "jasp-mcp"]


# jasp-mcp gives up on a JASP call after a fixed 60 s, with no setting to change that. Codex's own limit for a
# tool call (tool_timeout_sec, default 60 s) is set above it, so the connector's answer always gets through.
CODEX_TOOL_TIMEOUT = 120

# JASP RPC methods that only read (from rpc_discover on JASP 0.98.1).
READ_ONLY_TOOLS = [
    "jasp_ping", "jasp_rpc_discover", "jasp_modules_list", "jasp_analyses_list", "jasp_get_analyses_state",
    "jasp_analysis_results", "jasp_analysis_context", "jasp_data_info", "jasp_data_load_status",
]
# The tools JASP's own assistant gets with every shipped persona (enabledCapabilities ["*"]): all methods in
# Resources/JASP_Capabilities.json (v0.98.1 and development), resolved in Desktop/gui/aipersonamodel.cpp
# (v0.98.1 lines 402-433).
JASP_ASSISTANT_TOOLS = [
    "jasp_modules_list", "jasp_analysis_create", "jasp_analysis_run", "jasp_get_analyses_state",
    "jasp_write_report", "jasp_analysis_createAnnotation", "jasp_analyses_list", "jasp_analysis_results",
    "jasp_analysis_context", "jasp_data_info",
]
# Always ask first, in every mode: the tools that put text into JASP's results page (write_report,
# analysis_createAnnotation, analysis_composeResults), and data_load, which opens a data file from any path and
# replaces the data in JASP (Desktop/mainwindow.cpp line 1460).
ASKING_TOOLS = ["jasp_write_report", "jasp_analysis_createAnnotation", "jasp_analysis_composeResults",
                "jasp_data_load"]
ALL_TOOLS = list(dict.fromkeys(JASP_ASSISTANT_TOOLS + READ_ONLY_TOOLS + ASKING_TOOLS))
# What runs without asking by default: JASP's assistant's tools except the asking ones, and the read-only ones.
DEFAULT_TOOLS = [t for t in ALL_TOOLS if t not in ASKING_TOOLS]
# Claude Code tools the JASP assistant has no use for. JASP's own assistant has none of them.
BLOCKED_CLAUDE_TOOLS = ["Bash", "PowerShell", "Edit", "Write", "NotebookEdit"]
MANIFEST = ".full-fat.json"
# How to recognise a folder the old setup.sh made (before .full-fat.json existed): how its files started. Never
# text a newer Full Fat writes: a folder that uninstall kept (you had changed Full Fat's files there) has no
# manifest either, and the files in it are yours.
MARKERS = {
    "AGENTS.md": "# JASP workspace\n",  # setup.sh's heading; Full Fat's AGENTS.md starts "# Full Fat"
    # setup.sh's first line; Full Fat's goes on with " The Codex side of the" on the same line
    ".codex/config.toml": "# Full Fat: Codex settings for this folder (used once you trust the folder).\n",
}
# What setup.sh wrote. Its /annotate command starts as Full Fat's still does, so it counts only in a folder that
# MARKERS recognise.
SETUP_SH_FILES = {**MARKERS, ".claude/commands/annotate.md": "---\ndescription: Annotate a JASP analysis",
                  "CLAUDE.md": None, ".mcp.json": None, ".claude/settings.json": None,
                  "jasp/system-prompt.md": None, "jasp/annotate-prompt.md": None, "jasp/source.txt": None}


def template(name: str) -> str:
    return resources.files("full_fat").joinpath("templates", name).read_text(encoding="utf-8")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Where uv's own installer puts uv and uvx, in its order (astral.sh/uv/install.sh and install.ps1, checked
# 2026-12-08): UV_INSTALL_DIR, CARGO_DIST_FORCE_INSTALL_DIR, UV_UNMANAGED_INSTALL (each the folder itself, or its
# bin folder when it is Cargo's home), then XDG_BIN_HOME, XDG_DATA_HOME/../bin and ~/.local/bin. ~/.cargo/bin is
# where older uv installers put it. The same order as install.sh's find_uv and install.ps1's FindUv.
UV_DIR_VARS = ("UV_INSTALL_DIR", "CARGO_DIST_FORCE_INSTALL_DIR", "UV_UNMANAGED_INSTALL")


def uv_folders() -> list[Path]:
    out: list[Path] = []
    for var in UV_DIR_VARS:
        d = os.environ.get(var)
        if d:
            out += [Path(d), Path(d) / "bin"]
    if os.environ.get("XDG_BIN_HOME"):
        out.append(Path(os.environ["XDG_BIN_HOME"]))
    if os.environ.get("XDG_DATA_HOME"):
        out.append(Path(os.environ["XDG_DATA_HOME"]) / ".." / "bin")
    return out + [Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin"]


def find_uvx() -> str:
    """uvx's absolute path when it can be found, so the chat apps start it even before PATH is updated."""
    exe = shutil.which("uvx")
    if exe:
        return exe
    name = "uvx.exe" if os.name == "nt" else "uvx"
    for d in uv_folders():
        c = d / name
        if c.is_file():  # XDG_DATA_HOME/../bin: resolve the folder's "..", as the system would
            return os.path.join(os.path.realpath(d), name)
    return "uvx"


def toml_str(s: str) -> str:
    """A TOML string: literal ('...') when possible, so Windows paths need no escaping."""
    if "'" not in s and "\n" not in s:
        return f"'{s}'"
    return json.dumps(s)


def read_rule(path: Path, home: Path) -> str:
    """A Claude Code Read rule for everything under a folder (~/... or //c/... on Windows)."""
    try:
        rel = path.relative_to(home)
        return f"Read(~/{rel.as_posix()}/**)"
    except ValueError:
        p = path.as_posix()
        if len(p) > 1 and p[1] == ":":
            p = "/" + p[0].lower() + p[2:]
        return f"Read(/{p if p.startswith('/') else '/' + p}/**)"


def plot_rules(plot_dirs: list[Path], home: Path, platform: str | None = None) -> list[str]:
    platform = platform or ("windows" if sys.platform.startswith("win") else
                            "mac" if sys.platform == "darwin" else "linux")
    dirs = list(plot_dirs)
    if platform == "linux":  # both kinds, so switching between Flatpak and a native build keeps working
        dirs += [home / ".var/app/org.jaspstats.JASP/data/JASP/JASP/temp", home / ".local/share/JASP/JASP/temp"]
    rules = []
    for d in dirs:
        r = read_rule(d, home)
        if r not in rules:
            rules.append(r)
    if platform == "windows":
        r = "Read(~/AppData/Local/Packages/*JASP*/LocalCache/Local/JASP-Stats-MSIX/JASPDesktop/temp/**)"
        if r not in rules:
            rules.append(r)
    return rules


def agents_md(prompts: Prompts, persona: str) -> str:
    text = template("environment.md") + prompts.system + "\n"
    if persona != "none":
        _, prompt = prompts.personas[persona]
        name, _ = prompts.personas[persona]
        # as Desktop/ai/aiBridge.cpp (v0.98.1 lines 587-589) builds it
        text += ("\nPersona Prompt:\n" + f"  Your name is: {name}\n\n"
                 + "".join("  " + line + "\n" for line in prompt.strip().split("\n")))
    return text


def mcp_server(uvx: str, host: str, port: int, url: str = JASP_MCP_URL) -> dict:
    return {"command": uvx, "args": uvx_args(url), "env": {"JASP_RPC_URL": rpc_url(host, port)}}


CLAUDE_MODEL = "opus"
CLAUDE_EFFORT = "high"
CODEX_MODEL = "gpt-6.2-astra"
CODEX_EFFORT = "high"


# The ChatGPT app's own plugins that work the computer or a browser (names from chatgpt-bin 26.1111's
# ~/.codex/config.toml). An entry for a plugin that isn't installed is ignored (checked with Codex 0.169).
DESKTOP_PLUGINS_OFF = ["unified-computer-use@openai-bundled", "browser@openai-bundled", "chrome@openai-bundled"]


def run_tools(careful: bool) -> list[str]:
    """The JASP tools that run without asking."""
    return list(READ_ONLY_TOOLS if careful else DEFAULT_TOOLS)


def codex_config(uvx: str, host: str, port: int, careful: bool, url: str = JASP_MCP_URL) -> str:
    args = ", ".join(json.dumps(a) for a in uvx_args(url))
    lines = [
        "# Full Fat: Codex settings for this folder (used once you trust the folder). The Codex side of the",
        "# ChatGPT app uses them too.",
        "# The model is not set here, so a model you pick with /model is kept: the Full Fat icon starts Codex",
        f"# on {CODEX_MODEL} unless your own Codex settings choose another.",
        f"# Each chat starts at {CODEX_EFFORT} effort. /model (or the picker under the message box in the app)",
        "# changes it for that chat.",
        f'model_reasoning_effort = "{CODEX_EFFORT}"',
        "# Codex may read files but not change them or run programs that change things.",
        'sandbox_mode = "read-only"',
        "# Codex asks you before anything outside that.",
        'approval_policy = "on-request"',
        "# No shell: JASP's own assistant has none, and the chat doesn't need one.",
        "features.shell_tool = false",
        "# No web search: the chat works with what is in JASP.",
        'web_search = "disabled"',
        "# You answer approval questions yourself, not Codex's automatic reviewer.",
        'approvals_reviewer = "user"',
        "# No connected apps (the ChatGPT app's connectors).",
        "features.apps = false",
    ]
    lines += [
        "",
        "[mcp_servers.jasp]",
        f"command = {toml_str(uvx)}",
        f"args = [{args}]",
        f'env = {{ JASP_RPC_URL = "{rpc_url(host, port)}" }}',
        "# Wait longer than the connector's own 60 s for JASP, so a slow analysis gets a proper answer.",
        f"tool_timeout_sec = {CODEX_TOOL_TIMEOUT}",
    ]
    if careful:
        lines += ["# Careful mode: ask before anything that changes JASP. Reading runs without asking."]
    else:
        lines += ["# Analyses run without asking. Reports, annotations and loading a data file ask first."]
    lines += ['default_tools_approval_mode = "prompt"']
    for t in run_tools(careful):
        lines += ["", f"[mcp_servers.jasp.tools.{t}]", 'approval_mode = "approve"']
    lines += [
        "",
        "# The ChatGPT app adds tools that can read any file or work the computer and the browser. They are off",
        "# in this folder. node_repl needs a command to be valid where the app is not installed; it never runs.",
        "[mcp_servers.node_repl]",
        'command = "node_repl"',
        "enabled = false",
    ]
    for plugin in DESKTOP_PLUGINS_OFF:
        lines += ["", f'[plugins."{plugin}"]', "enabled = false"]
    return "\n".join(lines) + "\n"


def merge_claude_settings(old: dict, careful: bool, read_rules: list[str], model_was_ours: bool = False,
                          effort_was_ours: bool = False) -> dict:
    """Merge Full Fat's settings into the folder's .claude/settings.json.

    The model and effort are not written: a project setting would override what the user picks with /model
    and /effort. The launcher passes them instead (apps.launch_command). Values an earlier Full Fat wrote
    (model_was_ours, effort_was_ours) are removed; values the user wrote stay."""
    new = json.loads(template("claude-settings.json"))
    out = dict(old)
    if model_was_ours:
        out.pop("model", None)
    if effort_was_ours:
        out.pop("effortLevel", None)
    servers = list(out.get("enabledMcpjsonServers") or [])
    if "jasp" not in servers:
        servers.append("jasp")
    out["enabledMcpjsonServers"] = servers
    env = dict(out.get("env") or {})
    for k, v in new["env"].items():
        env.setdefault(k, v)
    out["env"] = env
    perms = dict(out.get("permissions") or {})

    def ours_allow(rule: str) -> bool:
        return rule.startswith("mcp__jasp") or (rule.startswith("Read(") and "JASP" in rule and "temp" in rule)

    runs = run_tools(careful)
    allow = [r for r in perms.get("allow") or [] if not ours_allow(r)]
    allow += ["mcp__jasp__" + t for t in runs] + read_rules
    ask = [r for r in perms.get("ask") or [] if not r.startswith("mcp__jasp")]
    ask += ["mcp__jasp__" + t for t in ALL_TOOLS if t not in runs]
    deny = [r for r in perms.get("deny") or [] if r not in BLOCKED_CLAUDE_TOOLS]
    deny += BLOCKED_CLAUDE_TOOLS
    # Claude Code may start new folders in "auto" mode, which approves tools by itself. Asking needs "default".
    perms.setdefault("defaultMode", "default")
    perms["allow"] = allow
    perms["ask"] = ask
    perms["deny"] = deny
    out["permissions"] = perms
    return out


# What Full Fat adds to the JSON settings files it merges into, so uninstall can take out only that. The
# manifest's "merged" maps each file to a record:
# - "added": {dotted key: value}. For the list keys the value is the list of items Full Fat added. For every
#   other key it is the whole value, taken out only while it is unchanged.
# - "created": the tables and lists Full Fat made (they go again when they are empty).
# - "existed": whether the file was there before Full Fat (then it is never deleted).
LIST_KEYS = ("enabledMcpjsonServers", "permissions.allow", "permissions.ask", "permissions.deny")
SCALAR_KEYS = ("env.MAX_MCP_OUTPUT_TOKENS", "permissions.defaultMode")
CONTAINERS = {".mcp.json": ["mcpServers"],
              ".claude/settings.json": ["enabledMcpjsonServers", "env", "permissions", "permissions.allow",
                                        "permissions.ask", "permissions.deny"]}
_MISSING = object()


def _get(data, key: str):
    for part in key.split("."):
        if not isinstance(data, dict) or part not in data:
            return _MISSING
        data = data[part]
    return data


def settings_added(before: dict, merged: dict, careful: bool, read_rules: list[str], old_added: dict) -> dict:
    """What this run's merge adds to .claude/settings.json. Something already there counts as Full Fat's only
    when an earlier run recorded it as added (and that record is trusted, see previous_record)."""
    fresh = merge_claude_settings({}, careful, read_rules)
    added: dict = {}
    for key in LIST_KEYS:
        had = _get(before, key)
        had = had if isinstance(had, list) else []
        old = old_added.get(key) if isinstance(old_added.get(key), list) else []
        added[key] = [x for x in _get(fresh, key) if x not in had or x in old]
    for key in SCALAR_KEYS:
        had, now = _get(before, key), _get(merged, key)
        if now == _get(fresh, key) and (had is _MISSING or (key in old_added and old_added[key] == had)):
            added[key] = now
    return added


def guess_added(rel: str, data: dict) -> dict:
    """For a manifest from before Full Fat recorded what it added: the entries in the file that Full Fat
    writes."""
    if rel == ".mcp.json":
        server = _get(data, "mcpServers.jasp")
        return {} if server is _MISSING else {"mcpServers.jasp": server}
    fresh = merge_claude_settings({}, False, [])
    added: dict = {}
    for key in LIST_KEYS:
        items = _get(data, key)
        if isinstance(items, list):
            added[key] = [x for x in items if isinstance(x, str) and (
                x == "jasp" if key == "enabledMcpjsonServers" else
                x in BLOCKED_CLAUDE_TOOLS if key == "permissions.deny" else
                x.startswith("mcp__jasp") or (key == "permissions.allow" and x.startswith("Read(")
                                              and "JASP" in x and "temp" in x))]
    for key in SCALAR_KEYS:
        if _get(data, key) == _get(fresh, key):
            added[key] = _get(fresh, key)
    return added


def _holds(data: dict, added: dict) -> bool:
    """The file still has at least one of the JASP tool rules the record says Full Fat added. Nobody writes
    those by hand (a merge takes them out of your lists), so a file without any was made again by you. A record
    without such rules (.mcp.json) has nothing to check."""
    ours = False
    for key in ("permissions.allow", "permissions.ask"):
        items = added.get(key)
        items = items if isinstance(items, list) else []
        rules = [x for x in items if isinstance(x, str) and x.startswith("mcp__jasp")]
        if rules:
            ours = True
            cur = _get(data, key)
            if isinstance(cur, list) and any(x in cur for x in rules):
                return True
    return not ours


def previous_record(rel: str, data: dict, text: str | None, manifest: dict) -> dict | None:
    """The record of what Full Fat added to the file last time, if it can be trusted: the file is exactly as
    Full Fat left it, or it still holds one of the JASP tool rules Full Fat added (_holds).
    A file you deleted and made again is not Full Fat's. A manifest from Full Fat 0.1.0, which has no record:
    the entries Full Fat writes, as if Full Fat had made the file. None: nothing in the file is Full Fat's."""
    merged = manifest.get("merged") if isinstance(manifest.get("merged"), dict) else {}
    files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    rec = merged.get(rel)
    if isinstance(rec, dict) and isinstance(rec.get("added"), dict):
        if (text is not None and files.get(rel) == sha(text)) or _holds(data, rec["added"]):
            return {"added": rec["added"], "existed": rec.get("existed") is not False,
                    "created": [c for c in rec.get("created") or [] if c in CONTAINERS[rel]]}
        return None
    if "merged" not in manifest and rel in files:
        return {"added": guess_added(rel, data), "existed": False,
                "created": [c for c in CONTAINERS[rel] if _get(data, c) is not _MISSING]}
    return None


def undo_merge(data: dict, added: dict, created: list[str]) -> dict:
    """The file's settings without what Full Fat added. Values you changed stay. Tables and lists Full Fat made
    go when they are empty, yours stay."""
    out = json.loads(json.dumps(data))
    for key, value in added.items():
        *parents, last = key.split(".")
        node = _get(out, ".".join(parents)) if parents else out
        if not isinstance(node, dict) or last not in node:
            continue
        if key in LIST_KEYS:
            if isinstance(node[last], list) and isinstance(value, list):
                node[last] = [x for x in node[last] if x not in value]
        elif node[last] == value:
            del node[last]
    for key in sorted(created, key=lambda k: k.count("."), reverse=True):  # the deepest first
        *parents, last = key.split(".")
        node = _get(out, ".".join(parents)) if parents else out
        if isinstance(node, dict) and node.get(last) in ({}, []):
            del node[last]
    return out


@dataclass
class Unmerged:
    data: dict  # what is left
    delete: bool  # nothing of yours is left and Full Fat made the file
    changed: bool  # Full Fat's entries were in it


def unmerge(folder: Path, manifest: dict) -> tuple[dict[str, Unmerged], list[str]]:
    """For each JSON settings file Full Fat merged into: what is left once Full Fat's part is taken out. A file
    that is gone or not readable JSON is left out, and so is a file whose record can't be trusted
    (previous_record) or from Full Fat 0.1.0 that has changed since. Also returns the files that are links
    (to a file elsewhere), which uninstall leaves alone."""
    folder = Path(folder)
    out: dict[str, Unmerged] = {}
    links = []
    for rel in CONTAINERS:
        path = folder / rel
        if path.is_symlink():
            links.append(rel)
            continue
        if not _inside(folder, path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
        if "merged" not in manifest and files.get(rel) != sha(text):
            continue
        rec = previous_record(rel, data, text, manifest)
        if rec is None:
            continue
        left = undo_merge(data, rec["added"], rec["created"])
        out[rel] = Unmerged(left, not left and not rec["existed"], left != data)
    return out, links


def annotate_md(prompts: Prompts) -> str | None:
    return None if prompts.annotate is None else template("annotate-head.md") + prompts.annotate + "\n"


@dataclass
class Result:
    written: list[str] = field(default_factory=list)
    kept_old: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)  # Full Fat's files a rerun no longer writes, deleted
    dropped: list[str] = field(default_factory=list)  # the same but changed by you: kept, no longer Full Fat's
    linked: list[tuple[str, str]] = field(default_factory=list)  # (where a link was, the name it is kept under)
    # your own files (and links) this run kept under a .old name, as recorded in the manifest's "set_aside":
    # {"file": where it was, "kept_as": its .old name, "unreadable": True for a JSON file Full Fat couldn't read}
    set_aside: list[dict] = field(default_factory=list)


def _rel(folder: Path, path: Path) -> str:
    return path.relative_to(folder).as_posix()


def _old_path(path: Path, stamp: str) -> Path:
    """A free <name>.old-<stamp> name next to the file: two runs in the same second never overwrite a copy."""
    old = path.with_name(f"{path.name}.old-{stamp}")
    n = 2
    while os.path.lexists(old):
        old = path.with_name(f"{path.name}.old-{stamp}-{n}")
        n += 1
    return old


def _is_junction(path: Path) -> bool:
    """A Windows directory junction, which works like a link to a folder but is not a symlink. Path.is_junction
    is Python 3.12+, so on 3.11 the reparse tag is read from os.lstat."""
    try:
        is_junction = getattr(path, "is_junction", None)
        if is_junction is not None:
            return bool(is_junction())
        tag = getattr(os.lstat(path), "st_reparse_tag", None)
        mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
        return tag is not None and tag == mount_point
    except OSError:
        return False


def _no_links(folder: Path, rel: str, stamp: str, result: Result) -> None:
    """Full Fat never writes through a link (a CLAUDE.md linked to AGENTS.md, a .claude folder shared with other
    projects): a link on the way to the file, or at the file itself, is kept under a .old name, so Full Fat
    writes its own file there and whatever the link points to stays as it is."""
    path = folder
    for part in Path(rel).parts:
        path = path / part
        if path.is_symlink() or _is_junction(path):
            old = _old_path(path, stamp)
            os.rename(path, old)
            result.linked.append((str(path), str(old)))
            result.set_aside.append({"file": _rel(folder, path), "kept_as": _rel(folder, old)})
        elif not os.path.lexists(path):
            return


def _load_json(folder: Path, rel: str, result: Result, stamp: str) -> dict:
    """The settings in the file. One that can't be read as JSON (a comment, a trailing comma) is kept under a
    .old name, and Full Fat starts from nothing: uninstall puts yours back."""
    path = folder / rel
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    old = _old_path(path, stamp)
    shutil.copy2(path, old)
    result.kept_old.append(str(old))
    result.set_aside.append({"file": rel, "kept_as": _rel(folder, old), "unreadable": True})
    return {}


def build(folder: Path, prompts: Prompts, persona: str, careful: bool, host: str, port: int,
          plot_dirs: list[Path], uvx: str | None = None, home: Path | None = None,
          platform: str | None = None, connector_url: str = JASP_MCP_URL) -> Result:
    folder = Path(folder)
    home = home or Path.home()
    uvx = uvx or find_uvx()
    if persona != "none" and persona not in prompts.personas:
        raise ValueError(f"No persona '{persona}'. Choose: {', '.join(list(prompts.personas) + ['none'])}")
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    result = Result()
    manifest_path = folder / MANIFEST
    _no_links(folder, MANIFEST, stamp, result)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    if not isinstance(manifest, dict):
        manifest = {}
    old_hashes = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    new_hashes: dict[str, str] = {}
    setup_sh = not manifest and made_by_setup_sh(folder)  # before anything is written
    earlier = {r["file"] for r in set_aside(folder, manifest)}

    def write_text(rel: str, content: str) -> None:
        path = folder / rel
        _no_links(folder, rel, stamp, result)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            cur = path.read_text(encoding="utf-8", errors="replace")
            if cur == content:
                new_hashes[rel] = sha(content)
                return
            ours = (old_hashes.get(rel) == sha(cur)) or (setup_sh and (
                # setup.sh's files: those that start as it wrote them, and the prompts it downloaded
                (isinstance(SETUP_SH_FILES.get(rel), str) and cur.startswith(SETUP_SH_FILES[rel]))
                or (rel.startswith("jasp/") and _setup_sh_file(rel))))
            if not ours:
                old = _old_path(path, stamp)
                shutil.copy2(path, old)
                result.kept_old.append(str(old))
                # your own file, or Full Fat's that you replaced with your own text after your first one was
                # set aside: uninstall puts back the newest
                if rel not in old_hashes or rel in earlier:
                    result.set_aside.append({"file": rel, "kept_as": _rel(folder, old)})
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        new_hashes[rel] = sha(content)
        result.written.append(rel)

    # jasp/: the downloaded prompts
    write_text("jasp/system-prompt.md", prompts.system + "\n")
    if prompts.annotate is not None:
        write_text("jasp/annotate-prompt.md", prompts.annotate + "\n")
    for slug, (name, prompt) in prompts.personas.items():
        write_text(f"jasp/personas/{slug}.md", f"Persona: {name}\n\n{prompt.strip()}\n")
    src = [f"Downloaded from jasp-stats/jasp-desktop at {prompts.ref} (AGPL-3.0).",
           "Files: Desktop/utilities/settings.cpp, Resources/defaultPersonas.json"]
    src += [f"Note: {n}" for n in prompts.notes]
    write_text("jasp/source.txt", "\n".join(src) + "\n")

    write_text("AGENTS.md", agents_md(prompts, persona))
    claude_md = folder / "CLAUDE.md"
    _no_links(folder, "CLAUDE.md", stamp, result)  # a CLAUDE.md linked to AGENTS.md would read Full Fat's text
    cur_claude = claude_md.read_text(encoding="utf-8", errors="replace") if claude_md.is_file() else None
    if cur_claude is not None and "@AGENTS.md" in cur_claude:
        # yours or ours: either way it already pulls in AGENTS.md. Ours stays in the manifest.
        # A copy that is exactly the template counts too, but only in a folder from Full Fat 0.1.0 (which did not
        # list it after a rerun), never in a folder Full Fat sets up for the first time.
        old_folder = bool(manifest) and "merged" not in manifest and "CLAUDE.md" not in old_hashes
        old_copy = old_folder and cur_claude == template("claude-md.txt")
        if old_hashes.get("CLAUDE.md") == sha(cur_claude) or old_copy:
            new_hashes["CLAUDE.md"] = sha(cur_claude)
    else:
        write_text("CLAUDE.md", template("claude-md.txt"))
    ann = annotate_md(prompts)
    if ann is not None:
        write_text(".claude/commands/annotate.md", ann)
    write_text(".codex/config.toml", codex_config(uvx, host, port, careful, connector_url))

    # JSON settings: merged, so anything else in them stays
    mcp_path = folder / ".mcp.json"
    _no_links(folder, ".mcp.json", stamp, result)
    mcp_rec = _before_merge(folder, ".mcp.json", manifest)
    mcp = _load_json(folder, ".mcp.json", result, stamp)
    servers = mcp.get("mcpServers") if isinstance(mcp.get("mcpServers"), dict) else {}
    servers = dict(servers)
    servers["jasp"] = mcp_server(uvx, host, port, connector_url)
    mcp["mcpServers"] = servers
    write_json(mcp_path, mcp)
    result.written.append(".mcp.json")

    settings_path = folder / ".claude" / "settings.json"
    _no_links(folder, ".claude/settings.json", stamp, result)
    settings_rec = _before_merge(folder, ".claude/settings.json", manifest)
    settings = _load_json(folder, ".claude/settings.json", result, stamp)
    rules = plot_rules(plot_dirs, home, platform)
    if isinstance(manifest, dict) and manifest:
        # an earlier Full Fat wrote the model ("claude_model") and, with setdefault, effortLevel "high"
        model_ours = "model" in settings and settings.get("model") == manifest.get("claude_model")
        effort_ours = settings.get("effortLevel") == "high" and "claude_model" in manifest
    else:  # no manifest: the old setup.sh always wrote "opus"
        model_ours = settings.get("model") == "opus"
        effort_ours = False
    merged = merge_claude_settings(settings, careful, rules, model_ours, effort_ours)
    added = {".mcp.json": dict(mcp_rec, added={"mcpServers.jasp": servers["jasp"]}),
             ".claude/settings.json": dict(settings_rec, added=settings_added(
                 settings, merged, careful, rules, settings_rec.pop("old_added")))}
    mcp_rec.pop("old_added")
    write_json(settings_path, merged)
    result.written.append(".claude/settings.json")
    new_hashes[".claude/settings.json"] = sha(_json_text(merged))
    new_hashes[".mcp.json"] = sha(_json_text(mcp))

    # Full Fat's files from an earlier run that this run no longer writes (a persona JASP dropped, the /annotate
    # command): deleted while they are exactly as Full Fat wrote them. A changed one is yours now and stays.
    for rel, digest in old_hashes.items():
        if rel in new_hashes or not isinstance(digest, str):
            continue
        path = folder / rel
        if not _inside(folder, path):
            continue
        try:
            if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                path.unlink()
                result.removed.append(rel)
                _remove_empty_parents(folder, path)
                continue
        except OSError:
            pass
        result.dropped.append(rel)

    # your own files set aside, by earlier runs and this one, while the copy is still there. For a place with
    # two, the newest is put back at uninstall and the older copies are listed so it can say they stay.
    aside: dict[str, dict] = {}
    for r in set_aside(folder, manifest) + result.set_aside:
        if not os.path.lexists(folder / r["kept_as"]):
            continue
        prev = aside.get(r["file"])
        if prev is not None:
            older = [x for x in prev.get("older", []) + [prev["kept_as"]] if os.path.lexists(folder / x)]
            r = dict(r, older=older) if older else r
        aside[r["file"]] = r
    write_json(manifest_path, {"full_fat": __version__, "jasp_ref": prompts.ref, "persona": persona,
                                "careful": careful, "host": host, "port": port, "files": new_hashes,
                                "merged": added, "set_aside": list(aside.values())})
    return result


def _safe_rel(rel) -> bool:
    if not isinstance(rel, str) or not rel or "\\" in rel:
        return False
    parts = Path(rel).parts
    return not Path(rel).is_absolute() and ".." not in parts and "." not in parts and ":" not in rel


def _is_old_name(rel: str, old) -> bool:
    """old is a .old name _old_path gives rel: <name>.old-<date>-<time>, maybe with -2, -3 ..."""
    return _safe_rel(old) and re.fullmatch(re.escape(rel) + r"\.old-\d{8}-\d{6}(-\d+)?", old) is not None


def set_aside(folder: Path, manifest: dict) -> list[dict]:
    """The manifest's records of your own files that setup kept under a .old name. Only well-formed ones: a
    name inside the folder, and a .old name of that same file (anything else is not a copy Full Fat made)."""
    v = manifest.get("set_aside")
    out = []
    for r in v if isinstance(v, list) else []:
        if isinstance(r, dict) and _safe_rel(r.get("file")) and _is_old_name(r["file"], r.get("kept_as")):
            rec = {"file": r["file"], "kept_as": r["kept_as"]}
            older = r.get("older")
            older = [x for x in older if _is_old_name(r["file"], x)] if isinstance(older, list) else []
            if older:
                rec["older"] = older
            if r.get("unreadable") is True:
                rec["unreadable"] = True
            out.append(rec)
    return out


def link_on_the_way(folder: Path, rel: str) -> bool:
    """A link (or Windows junction) in a folder between the chat folder and rel."""
    path = Path(folder)
    for part in Path(rel).parts[:-1]:
        path = path / part
        if path.is_symlink() or _is_junction(path):
            return True
    return False


def put_back(folder: Path, record: dict) -> bool | None:
    """Rename your file set aside under a .old name back to its own name, once that is free. True: put back;
    False: something is at the name again (it stays under the .old name); None: the copy is gone."""
    folder = Path(folder)
    path, old = folder / record["file"], folder / record["kept_as"]
    if not os.path.lexists(old) or link_on_the_way(folder, record["kept_as"]):
        return None
    if os.path.lexists(path) or link_on_the_way(folder, record["file"]) or not path.parent.is_dir():
        return False
    try:
        os.rename(old, path)
    except OSError:
        return False
    return True


def _before_merge(folder: Path, rel: str, manifest: dict) -> dict:
    """What is known about a JSON settings file before this run merges into it: whether it was there before
    Full Fat, the tables and lists Full Fat made, and what an earlier run added (old_added)."""
    path = folder / rel
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else None
        data = json.loads(text) if text is not None else {}
    except (OSError, ValueError):
        text, data = None, {}
    data = data if isinstance(data, dict) else {}
    rec = previous_record(rel, data, text, manifest) if text is not None else None
    if rec is None:
        # an earlier record that can't be trusted still says whether the file was there before Full Fat
        old = manifest.get("merged", {}).get(rel) if isinstance(manifest.get("merged"), dict) else None
        existed = old.get("existed") is not False if isinstance(old, dict) else os.path.lexists(path)
        rec = {"added": {}, "existed": existed, "created": []}
    created = [c for c in CONTAINERS[rel] if c in rec["created"] or _get(data, c) is _MISSING]
    return {"existed": rec["existed"], "created": created, "old_added": rec["added"]}


def _inside(folder: Path, path: Path) -> bool:
    """A real file (not a link) below the folder."""
    try:
        return path.is_file() and not path.is_symlink() and folder.resolve() in path.resolve().parents
    except OSError:
        return False


def _remove_empty_parents(folder: Path, path: Path) -> None:
    """Remove the folders between the file and the chat folder that are empty now, deepest first."""
    for d in path.parents:
        if d == folder or folder not in d.parents:
            return
        try:
            if d.is_symlink() or any(d.iterdir()):
                return
            d.rmdir()
        except OSError:
            return


def _json_text(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(_json_text(data))


def read_manifest(folder: Path) -> dict:
    try:
        data = json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


OLD_SCRIPT_DIR = "JASP-AI"  # the old setup.sh's default chat folder, in the home folder


def made_by_old_script(folder: Path) -> bool:
    """The folder was made by the old setup.sh: a file it wrote (MARKERS) and no manifest."""
    return not os.path.lexists(Path(folder) / MANIFEST) and made_by_setup_sh(folder)


def made_by_setup_sh(folder: Path) -> bool:
    """A file in the folder starts as the old setup.sh wrote it (MARKERS)."""
    for rel, mark in MARKERS.items():
        try:
            with open(Path(folder) / rel, encoding="utf-8", errors="replace") as f:  # \r\n reads as \n
                if f.read(len(mark)) == mark:
                    return True
        except OSError:
            pass
    return False


# Files the system puts into any folder you open (Finder, Explorer): they don't make a folder someone else's.
SYSTEM_FILES = {".DS_Store", "desktop.ini", "Thumbs.db"}


def _setup_sh_file(rel: str) -> bool:
    return rel in SETUP_SH_FILES or (rel.startswith("jasp/personas/") and rel.endswith(".md")
                                     and rel.count("/") == 2)


def has_other_files(folder: Path) -> bool:
    """An existing folder with something in it that Full Fat did not make: a folder without Full Fat's manifest
    has anything else in it, and a folder from the old setup.sh has anything setup.sh did not write."""
    folder = Path(folder)
    try:
        if not folder.is_dir() or os.path.lexists(folder / MANIFEST):
            return False
        if not made_by_setup_sh(folder):
            return any(p.name not in SYSTEM_FILES for p in folder.iterdir())
        for root, dirs, names in os.walk(folder):
            for n in names + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
                rel = Path(root, n).relative_to(folder).as_posix()
                if n not in SYSTEM_FILES and not _setup_sh_file(rel):
                    return True
        return False
    except OSError:
        return False


def missing_files(folder: Path) -> list[str]:
    need = ["AGENTS.md", "CLAUDE.md", ".mcp.json", ".claude/settings.json", ".codex/config.toml"]
    return [n for n in need if not (Path(folder) / n).is_file()]
