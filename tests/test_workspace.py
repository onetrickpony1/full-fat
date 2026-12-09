import json
import tomllib
from pathlib import Path

import pytest

from conftest import make_fetcher
from full_fat import workspace
from full_fat.prompts import load_prompts


@pytest.fixture
def p(fake_github):
    return load_prompts("0.98.1", make_fetcher(fake_github))


def build(folder, p, careful=False, persona="alfred", home=None):
    return workspace.build(folder, p, persona, careful, "127.0.0.1", 48164,
                           [Path("/home/u/.var/app/org.jaspstats.JASP/data/JASP/JASP/temp")],
                           uvx="/home/u/.local/bin/uvx", home=home or Path("/home/u"), platform="linux")


def test_files(tmp_path, p):
    build(tmp_path, p)
    for f in ["AGENTS.md", "CLAUDE.md", ".mcp.json", ".claude/settings.json", ".claude/commands/annotate.md",
              ".codex/config.toml", "jasp/system-prompt.md", "jasp/annotate-prompt.md",
              "jasp/personas/alfred.md", "jasp/source.txt", ".full-fat.json"]:
        assert (tmp_path / f).is_file(), f
    assert (tmp_path / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert "v0.98.1 (AGPL-3.0)" in (tmp_path / "jasp/source.txt").read_text()


def test_agents_md_layout(tmp_path, p):
    build(tmp_path, p)
    text = (tmp_path / "AGENTS.md").read_text()
    env = workspace.template("environment.md")
    assert text.startswith(env + p.system + "\n")
    assert text.endswith("\n\nPersona Prompt:\n  Your name is: Alfred the Assistant\n\n"
                         "  Your name is Alfred.\n  Line two.\n")
    build(tmp_path, p, persona="none")
    assert "Persona Prompt" not in (tmp_path / "AGENTS.md").read_text()
    with pytest.raises(ValueError):
        build(tmp_path, p, persona="zelda")


def test_mcp_and_codex(tmp_path, p):
    build(tmp_path, p)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["jasp"]
    assert mcp["command"] == "/home/u/.local/bin/uvx"
    wheels = [a for p in ("cryptography", "cffi", "pydantic-core", "rpds-py") for a in ("--no-build-package", p)]
    assert mcp["args"] == wheels + ["--with", "mcp<2", "--from",
                                    "jasp-mcp @ https://github.com/jasp-stats/jasp-mcp/archive/"
                                    "6f675f63977073d342a5f1998fe99c3511190924.zip", "jasp-mcp"]
    assert "--no-build" not in mcp["args"]  # jasp-mcp itself must still be built from its archive
    assert not any("git+" in a for a in mcp["args"])
    assert mcp["env"] == {"JASP_RPC_URL": "http://127.0.0.1:48164/rpc"}
    codex = tomllib.loads((tmp_path / ".codex/config.toml").read_text())
    assert "model" not in codex  # so a model picked with /model lasts
    assert codex["model_reasoning_effort"] == "high"  # the ChatGPT app gets no effort flag, so the folder sets it
    # the ChatGPT app's extra tools are off; node_repl has a command so the file loads where the app is missing
    assert codex["mcp_servers"]["node_repl"] == {"command": "node_repl", "enabled": False}
    assert codex["features"]["apps"] is False
    assert {k: v["enabled"] for k, v in codex["plugins"].items()} == {
        "unified-computer-use@openai-bundled": False, "browser@openai-bundled": False,
        "chrome@openai-bundled": False}
    assert codex["sandbox_mode"] == "read-only" and codex["features"]["shell_tool"] is False
    assert codex["approvals_reviewer"] == "user" and codex["approval_policy"] == "on-request"
    assert codex["web_search"] == "disabled"
    srv = codex["mcp_servers"]["jasp"]
    assert srv["args"] == mcp["args"] and srv["env"] == mcp["env"]
    # longer than jasp-mcp's own fixed 60 s, so its answer reaches Codex (Codex's default is 60 s)
    assert srv["tool_timeout_sec"] == 120 and "timeout" not in mcp
    assert srv["default_tools_approval_mode"] == "prompt"
    assert set(srv["tools"]) == set(workspace.DEFAULT_TOOLS)
    for t in ("jasp_data_load", "jasp_write_report", "jasp_analysis_createAnnotation", "jasp_analysis_composeResults"):
        assert t not in srv["tools"]  # these ask (default_tools_approval_mode)
    assert "jasp_analysis_run" in srv["tools"]


def test_codex_careful(tmp_path, p):
    build(tmp_path, p, careful=True)
    srv = tomllib.loads((tmp_path / ".codex/config.toml").read_text())["mcp_servers"]["jasp"]
    assert tomllib.loads((tmp_path / ".codex/config.toml").read_text())["approvals_reviewer"] == "user"
    assert srv["default_tools_approval_mode"] == "prompt"
    assert set(srv["tools"]) == set(workspace.READ_ONLY_TOOLS)
    assert all(v == {"approval_mode": "approve"} for v in srv["tools"].values())


def test_codex_windows_path_quoting():
    text = workspace.codex_config(r"C:\Users\me\.local\bin\uvx.exe", "127.0.0.1", 48164, False)
    assert tomllib.loads(text)["mcp_servers"]["jasp"]["command"] == r"C:\Users\me\.local\bin\uvx.exe"
    text = workspace.codex_config("/Users/o'neil/.local/bin/uvx", "127.0.0.1", 48164, False)
    assert tomllib.loads(text)["mcp_servers"]["jasp"]["command"] == "/Users/o'neil/.local/bin/uvx"


def test_claude_settings_modes(tmp_path, p):
    build(tmp_path, p)
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    assert "model" not in s and "effortLevel" not in s and s["enabledMcpjsonServers"] == ["jasp"]
    assert s["env"]["MAX_MCP_OUTPUT_TOKENS"] == "100000"
    assert s["permissions"]["defaultMode"] == "default"
    assert "mcp__jasp__jasp_analysis_create" in s["permissions"]["allow"]
    asking = {"mcp__jasp__jasp_" + t for t in ("data_load", "write_report", "analysis_createAnnotation",
                                                 "analysis_composeResults")}
    assert set(s["permissions"]["ask"]) == asking and not asking & set(s["permissions"]["allow"])
    assert "mcp__jasp" not in s["permissions"]["allow"]
    assert "Read(~/.var/app/org.jaspstats.JASP/data/JASP/JASP/temp/**)" in s["permissions"]["allow"]
    assert "Read(~/.local/share/JASP/JASP/temp/**)" in s["permissions"]["allow"]
    assert set(s["permissions"]["deny"]) == {"Bash", "PowerShell", "Edit", "Write", "NotebookEdit"}
    build(tmp_path, p, careful=True)
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    assert "mcp__jasp__jasp_analyses_list" in s["permissions"]["allow"]
    assert "mcp__jasp__jasp_analysis_create" not in s["permissions"]["allow"]
    assert "mcp__jasp__jasp_analysis_create" in s["permissions"]["ask"]
    s["permissions"]["defaultMode"] = "plan"  # the user's own choice of mode stays
    s["permissions"]["ask"].append("Read(/secret/**)")
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    build(tmp_path, p)
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    assert s["permissions"]["defaultMode"] == "plan" and "Read(/secret/**)" in s["permissions"]["ask"]


def test_rerun_keeps_user_files_and_settings(tmp_path, p):
    build(tmp_path, p)
    (tmp_path / "my-notes.txt").write_text("mine")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "study.csv").write_text("a,b\n")
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    s["model"] = "sonnet"
    s["permissions"]["allow"].append("WebSearch")
    s["permissions"]["deny"].append("WebFetch")
    s["hooks"] = {"x": 1}
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    mcp["mcpServers"]["other"] = {"command": "x"}
    (tmp_path / ".mcp.json").write_text(json.dumps(mcp))
    res = build(tmp_path, p)
    assert (tmp_path / "my-notes.txt").read_text() == "mine"
    assert (tmp_path / "data" / "study.csv").exists()
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    assert s["model"] == "sonnet" and s["hooks"] == {"x": 1}
    assert "WebSearch" in s["permissions"]["allow"] and "WebFetch" in s["permissions"]["deny"]
    assert s["permissions"]["allow"].count("mcp__jasp__jasp_analysis_run") == 1
    assert s["permissions"]["deny"].count("Bash") == 1
    assert "other" in json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]
    assert res.kept_old == []


def test_rerun_keeps_edited_text_file(tmp_path, p):
    build(tmp_path, p)
    (tmp_path / "AGENTS.md").write_text("my own rules\n")
    res = build(tmp_path, p)
    assert len(res.kept_old) == 1 and Path(res.kept_old[0]).read_text() == "my own rules\n"
    assert (tmp_path / "AGENTS.md").read_text().startswith("# Full Fat\n")


def test_old_setup_sh_workspace_is_updated_without_backups(tmp_path, p):
    # a folder from the old setup.sh: no .full-fat.json, files with the old content
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".claude" / "commands").mkdir(parents=True)
    (tmp_path / "AGENTS.md").write_text("# JASP workspace\n\nold\n")
    (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n")
    (tmp_path / ".codex/config.toml").write_text(
        "# Full Fat: Codex settings for this folder (used once you trust the folder).\nmodel = \"x\"\n")
    (tmp_path / ".claude/commands/annotate.md").write_text("---\ndescription: Annotate a JASP analysis in x\n---\n")
    (tmp_path / ".claude/settings.json").write_text(json.dumps({"model": "opus", "permissions": {"allow": [
        "mcp__jasp__jasp_ping", "Read(~/.local/share/JASP/JASP/temp/**)"]}}))
    (tmp_path / "jasp" / "personas").mkdir(parents=True)  # the prompts setup.sh downloaded, from an older JASP
    for rel in ("jasp/system-prompt.md", "jasp/annotate-prompt.md", "jasp/source.txt", "jasp/personas/alfred.md"):
        (tmp_path / rel).write_text("older text\n")
    res = build(tmp_path, p)
    assert res.kept_old == [] and res.set_aside == []
    assert not list(tmp_path.rglob("*.old-*"))
    allow = json.loads((tmp_path / ".claude/settings.json").read_text())["permissions"]["allow"]
    assert allow.count("mcp__jasp__jasp_ping") == 1 and allow.count("Read(~/.local/share/JASP/JASP/temp/**)") == 1


@pytest.mark.parametrize("rel,text", [("AGENTS.md", "# JASP workspace\r\n\r\nold\r\n"), (
    ".codex/config.toml", "# Full Fat: Codex settings for this folder (used once you trust the folder).\r\n")])
def test_an_old_setup_sh_file_with_windows_line_endings_still_counts(tmp_path, rel, text):
    # what Python's write_text writes on Windows, or Git with autocrlf
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_bytes(text.encode())
    assert workspace.made_by_setup_sh(tmp_path)


def test_files_full_fat_writes_now_never_look_like_the_old_setups(tmp_path, p):
    # a folder uninstall kept has no manifest: Full Fat's own text in it must not make it an old setup.sh folder
    build(tmp_path, p)
    build(tmp_path, p, careful=True)
    (tmp_path / ".full-fat.json").unlink()
    assert not workspace.made_by_setup_sh(tmp_path)
    assert workspace.has_other_files(tmp_path)
    for rel in (".codex/config.toml", ".claude/commands/annotate.md"):
        (tmp_path / rel).write_text((tmp_path / rel).read_text() + "mine\n")
    res = build(tmp_path, p)
    assert sorted(Path(x).name.split(".old-")[0] for x in res.kept_old) == ["annotate.md", "config.toml"]


def test_annotate_from_the_old_setup_counts_only_in_its_folder(tmp_path, p):
    (tmp_path / ".claude" / "commands").mkdir(parents=True)
    (tmp_path / ".claude/commands/annotate.md").write_text("---\ndescription: Annotate a JASP analysis in x\n---\n")
    res = build(tmp_path, p)  # no AGENTS.md or Codex file of setup.sh's: the file is yours
    assert [Path(x).name.split(".old-")[0] for x in res.kept_old] == ["annotate.md"]


@pytest.mark.skipif(__import__("os").name == "nt", reason="symlinks need extra rights on Windows")
def test_a_claude_md_linked_to_agents_md_still_pulls_in_the_instructions(tmp_path, p):
    (tmp_path / "AGENTS.md").write_text("# My own project notes\n")
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    for _ in range(2):
        res = build(tmp_path, p)
        agents = (tmp_path / "AGENTS.md").read_text()
        assert agents == workspace.agents_md(p, "alfred") and "@AGENTS.md" not in agents
        assert not (tmp_path / "CLAUDE.md").is_symlink()
        assert (tmp_path / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert len(res.kept_old) == 0
    olds = sorted(x for x in tmp_path.iterdir() if ".old-" in x.name)
    assert [x.name.split(".old-")[0] for x in olds] == ["AGENTS.md", "CLAUDE.md"]
    assert olds[0].read_text() == "# My own project notes\n" and olds[1].is_symlink()


@pytest.mark.skipif(__import__("os").name == "nt", reason="symlinks need extra rights on Windows")
def test_linked_folders_are_not_written_through(tmp_path, p):
    shared = tmp_path / "shared"
    (shared / "claude").mkdir(parents=True)
    (shared / "codex").mkdir()
    (shared / "claude" / "settings.json").write_text('{"model": "mine"}')
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".claude").symlink_to(shared / "claude", target_is_directory=True)
    (ws / ".codex").symlink_to(shared / "codex", target_is_directory=True)
    res = build(ws, p)
    assert sorted(x.name for x in (shared / "claude").iterdir()) == ["settings.json"]
    assert (shared / "claude" / "settings.json").read_text() == '{"model": "mine"}'
    assert list((shared / "codex").iterdir()) == []
    assert not (ws / ".claude").is_symlink() and (ws / ".claude" / "settings.json").is_file()
    assert not (ws / ".codex").is_symlink() and (ws / ".codex" / "config.toml").is_file()
    assert sorted(Path(old).name.split(".old-")[0] for _, old in res.linked) == [".claude", ".codex"]


def test_copies_made_in_the_same_second_never_overwrite_each_other(tmp_path, p, monkeypatch):
    class Frozen(workspace._dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 8, 12, 0, 0)
    monkeypatch.setattr(workspace._dt, "datetime", Frozen)
    (tmp_path / "AGENTS.md").write_text("first\n")
    build(tmp_path, p)
    (tmp_path / "AGENTS.md").write_text("second\n")
    build(tmp_path, p)
    olds = sorted(x.read_text() for x in tmp_path.iterdir() if x.name.startswith("AGENTS.md.old-"))
    assert olds == ["first\n", "second\n"]


def test_broken_json_is_kept(tmp_path, p):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text("{not json")
    res = build(tmp_path, p)
    assert any(x.endswith(tuple("0123456789")) for x in res.kept_old)
    assert json.loads((tmp_path / ".claude/settings.json").read_text())["permissions"]["defaultMode"] == "default"


def test_read_rules():
    home = Path("/Users/me")
    assert workspace.read_rule(Path("/Users/me/Library/Application Support/JASP/JASP/temp"), home) == \
        "Read(~/Library/Application Support/JASP/JASP/temp/**)"
    assert workspace.read_rule(Path("/opt/jasp/temp"), home) == "Read(//opt/jasp/temp/**)"
    rules = workspace.plot_rules([Path("/Users/me/Library/Application Support/JASP/JASP/temp")], home, "mac")
    assert rules == ["Read(~/Library/Application Support/JASP/JASP/temp/**)"]
    rules = workspace.plot_rules([], home, "windows")
    assert any("JASP-Stats-MSIX" in r for r in rules)


def test_no_annotation_prompt(tmp_path, p):
    p.annotate = None
    build(tmp_path, p)
    assert not (tmp_path / ".claude/commands/annotate.md").exists()


def test_model_and_effort_left_to_the_user(tmp_path, p):
    # an earlier Full Fat wrote model "opus" and effortLevel "high": both are taken back out
    build(tmp_path, p)
    sp, mp = tmp_path / ".claude/settings.json", tmp_path / ".full-fat.json"
    s = json.loads(sp.read_text())
    s.update(model="opus", effortLevel="high")
    sp.write_text(json.dumps(s))
    m = json.loads(mp.read_text())
    m["claude_model"] = "opus"
    mp.write_text(json.dumps(m))
    build(tmp_path, p)
    s = json.loads(sp.read_text())
    assert "model" not in s and "effortLevel" not in s
    s.update(model="sonnet", effortLevel="low")  # the user's own choices are never touched
    sp.write_text(json.dumps(s))
    build(tmp_path, p)
    s = json.loads(sp.read_text())
    assert s["model"] == "sonnet" and s["effortLevel"] == "low"


def test_manifest_lists_the_json_files(tmp_path, p):
    build(tmp_path, p)
    files = json.loads((tmp_path / ".full-fat.json").read_text())["files"]
    for rel in (".mcp.json", ".claude/settings.json", "AGENTS.md"):
        assert files[rel] == workspace.sha((tmp_path / rel).read_text())


def test_jasp_assistant_tools_match_capabilities():
    # Resources/JASP_Capabilities.json (v0.98.1, development): every method of every capability
    caps = ["modules_list", "analysis_create", "analysis_run", "get_analyses_state", "write_report",
            "analysis_createAnnotation", "analyses_list", "get_analyses_state", "analysis_results",
            "analysis_context", "data_info"]
    assert set(workspace.JASP_ASSISTANT_TOOLS) == {"jasp_" + c for c in caps}


def test_guidance_names_real_tools_that_run_without_asking():
    # The assistant is told to read option descriptions and check options it got back: those tools must exist
    # and run without asking, or the advice costs the user an approval every time.
    import re
    env = workspace.template("environment.md")
    named = set(re.findall(r"`(jasp_[A-Za-z_]+)`", env))
    assert {"jasp_analysis_create", "jasp_get_analyses_state", "jasp_analysis_run"} <= named
    assert named <= set(workspace.ALL_TOOLS)
    assert {"jasp_analysis_create", "jasp_get_analyses_state", "jasp_analysis_run"} <= set(workspace.DEFAULT_TOOLS)
    # get_analyses_state's parameter in JASP's Resources/JASP_RPC.json (v0.99.0)
    assert "`include_descriptions`" in env


def test_guidance_on_tools_that_vanish_mid_chat():
    # jasp-mcp drops every tool for about 2 s when its ping meets JASP busy with another call; the restart
    # advice is only for a chat that starts without tools.
    env = workspace.template("environment.md")
    assert "available at the start of the chat" in env
    assert "disappear in the middle of a chat" in env and "come back on their own" in env
    assert "compare the options it returns with what you sent" in env


def test_guidance_on_one_call_at_a_time_state_and_slow_calls():
    # The pinned jasp-mcp sends parallel calls straight to JASP (which refuses all but one), its 2 s ping uses
    # up JASP's notes about the user's own edits, and it gives up on a call after a fixed 60 s.
    env = " ".join(workspace.template("environment.md").split())
    assert "one at a time, never in parallel" in env
    # get_analyses_state needs analysisIds (Resources/JASP_RPC.json v0.99.0), so the IDs come first
    assert "get its ID from `jasp_analyses_list`" in env and "(it needs `analysisIds`)" in env
    assert "If the user says they changed something, read it again before you act." in env
    assert "Keep `timeoutMs` at 45000 or lower, even for slow analyses and data loading" in env
    # status names from Desktop/analysis/analysis.cpp statusToString; finished = analysis.h isFinished (v0.99.0)
    assert 'finished when the status is "complete", "validationError" or "fatalError"' in env
    for status in ("running", "empty", "runningImg", "aborted"):
        assert f'"{status}"' in env
    assert 'JASP says "complete" (not "success"' in env
    assert 'after three checks, tell the user it is still working and ask them to send "continue"' in env
    assert 'If the status is "aborted", read it once more with `jasp_get_analyses_state`' in env
    assert "check again with `jasp_analysis_results`" in env
    assert "read it with `jasp_get_analyses_state`, giving its ID and `include_results` true" in env
    assert "Don't run it again blindly, and don't tell the user to restart." in env
    assert {"jasp_get_analyses_state", "jasp_analysis_results", "jasp_analyses_list"} <= set(workspace.READ_ONLY_TOOLS)


def test_guidance_on_a_busy_jasp():
    env = " ".join(workspace.template("environment.md").split())
    assert 'If a JASP tool answers "Procedure call already in flight"' in env
    assert "Don't call it again in a loop." in env
    assert "Try again" not in env  # vanished tools: ask for "continue" instead of retrying blindly
    assert 'Tell the user that JASP was busy and ask them to send "continue".' in env


def test_rerun_keeps_claude_md_in_the_manifest(tmp_path, p):
    build(tmp_path, p)
    build(tmp_path, p)
    files = json.loads((tmp_path / ".full-fat.json").read_text())["files"]
    assert files["CLAUDE.md"] == workspace.sha("@AGENTS.md\n")


def test_rerun_removes_full_fats_files_it_no_longer_writes(tmp_path, p):
    build(tmp_path, p)
    (tmp_path / "jasp/personas/socrates.md").write_text("my own Socrates\n")
    del p.personas["evelyn"], p.personas["socrates"]
    p.annotate = None
    res = build(tmp_path, p)
    assert not (tmp_path / "jasp/personas/evelyn.md").exists()
    assert not (tmp_path / ".claude/commands/annotate.md").exists()
    assert not (tmp_path / "jasp/annotate-prompt.md").exists()
    assert not (tmp_path / ".claude/commands").exists()
    # changed by the user: kept, and no longer Full Fat's
    assert (tmp_path / "jasp/personas/socrates.md").read_text() == "my own Socrates\n"
    files = json.loads((tmp_path / ".full-fat.json").read_text())["files"]
    assert "jasp/personas/socrates.md" not in files and "jasp/personas/evelyn.md" not in files
    assert "jasp/personas/evelyn.md" in res.removed


def left(folder, manifest=None):
    """What uninstall leaves of each JSON settings file (None: the file goes)."""
    rest, _ = workspace.unmerge(folder, manifest if manifest is not None else workspace.read_manifest(folder))
    return {rel: None if u.delete else u.data for rel, u in rest.items()}


def test_unmerge_takes_out_only_full_fats_entries(tmp_path, p):
    # the folder had the user's own settings before setup
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"mine": {"command": "x"}}}))
    (tmp_path / ".claude/settings.json").write_text(json.dumps({
        "hooks": {"Stop": []}, "env": {"MAX_MCP_OUTPUT_TOKENS": "100000"},
        "permissions": {"allow": ["WebSearch"], "deny": ["Bash"]}}))
    build(tmp_path, p)
    # added after the first run, then setup runs again (careful mode this time)
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    s["permissions"]["ask"].append("WebFetch")
    s["model"] = "sonnet"
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    build(tmp_path, p, careful=True)
    rest = left(tmp_path)
    assert rest[".mcp.json"] == {"mcpServers": {"mine": {"command": "x"}}}
    assert rest[".claude/settings.json"] == {
        "hooks": {"Stop": []}, "env": {"MAX_MCP_OUTPUT_TOKENS": "100000"}, "model": "sonnet",
        "permissions": {"allow": ["WebSearch"], "ask": ["WebFetch"], "deny": ["Bash"]}}


def test_unmerge_of_a_new_folder_leaves_nothing_but_keeps_changed_values(tmp_path, p):
    build(tmp_path, p)
    build(tmp_path, p)
    assert left(tmp_path) == {".mcp.json": None, ".claude/settings.json": None}
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    s["env"]["MAX_MCP_OUTPUT_TOKENS"] = "50000"  # the user changed Full Fat's value: it stays
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    rest = left(tmp_path)
    assert rest[".claude/settings.json"] == {"env": {"MAX_MCP_OUTPUT_TOKENS": "50000"}}


def test_unmerge_with_a_manifest_from_before_the_record(tmp_path, p):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"mine": {"command": "x"}}}))
    build(tmp_path, p)
    m = workspace.read_manifest(tmp_path)
    del m["merged"]
    (tmp_path / ".full-fat.json").write_text(json.dumps(m))
    rest = left(tmp_path, m)
    assert rest == {".mcp.json": {"mcpServers": {"mine": {"command": "x"}}}, ".claude/settings.json": None}
    # changed since, so what is Full Fat's cannot be told apart: kept whole, as before
    (tmp_path / ".claude/settings.json").write_text(json.dumps({"hooks": {}, "env": {}}))
    assert ".claude/settings.json" not in left(tmp_path, m)
    # a rerun records what Full Fat added, so the next uninstall can take it out
    build(tmp_path, p)
    rest = left(tmp_path)
    assert rest[".claude/settings.json"] == {"hooks": {}} and rest[".mcp.json"] == {
        "mcpServers": {"mine": {"command": "x"}}}


def test_users_own_claude_md_is_never_claimed(tmp_path, p):
    (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n")  # the user's, though it reads like Full Fat's
    build(tmp_path, p)
    build(tmp_path, p)
    assert "CLAUDE.md" not in workspace.read_manifest(tmp_path)["files"]


def test_claude_md_of_a_0_1_0_folder_is_claimed_on_a_rerun(tmp_path, p):
    build(tmp_path, p)
    m = workspace.read_manifest(tmp_path)
    del m["merged"], m["files"]["CLAUDE.md"]  # how Full Fat 0.1.0 left it after a rerun
    (tmp_path / ".full-fat.json").write_text(json.dumps(m))
    build(tmp_path, p)
    assert "CLAUDE.md" in workspace.read_manifest(tmp_path)["files"]


@pytest.mark.parametrize("rel, text", [
    (".mcp.json", {"mcpServers": {}}),
    (".claude/settings.json", {"env": {}, "permissions": {"allow": []}}),
    (".claude/settings.json", {}),
])
def test_files_and_tables_the_user_made_stay_even_when_empty(tmp_path, p, rel, text):
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(json.dumps(text))
    build(tmp_path, p)
    build(tmp_path, p)
    assert left(tmp_path)[rel] == text


def test_a_file_made_again_by_the_user_is_not_full_fats(tmp_path, p):
    build(tmp_path, p)
    (tmp_path / ".claude/settings.json").write_text(json.dumps({"permissions": {"deny": ["Bash"]}}))
    build(tmp_path, p)
    assert left(tmp_path)[".claude/settings.json"] == {"permissions": {"deny": ["Bash"]}}


def test_a_changed_value_does_not_make_full_fats_entries_yours(tmp_path, p):
    build(tmp_path, p)
    s = json.loads((tmp_path / ".claude/settings.json").read_text())
    s["permissions"]["defaultMode"] = "plan"
    s["hooks"] = {}
    (tmp_path / ".claude/settings.json").write_text(json.dumps(s))
    build(tmp_path, p)
    assert left(tmp_path)[".claude/settings.json"] == {"permissions": {"defaultMode": "plan"}, "hooks": {}}


def test_rerun_reports_what_it_removed_and_what_it_left(tmp_path, p):
    build(tmp_path, p)
    (tmp_path / "jasp/personas/socrates.md").write_text("mine\n")
    del p.personas["evelyn"], p.personas["socrates"]
    res = build(tmp_path, p)
    assert res.removed == ["jasp/personas/evelyn.md"] and res.dropped == ["jasp/personas/socrates.md"]


def test_odd_manifest_files_are_ignored(tmp_path, p):
    build(tmp_path, p)
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("hi\n")
    m = workspace.read_manifest(tmp_path)
    m["files"].update({f"../{outside.name}": workspace.sha("hi\n"), str(outside): workspace.sha("hi\n")})
    (tmp_path / ".full-fat.json").write_text(json.dumps(m))
    build(tmp_path, p)
    assert outside.exists()
    m["files"] = ["x"]
    (tmp_path / ".full-fat.json").write_text(json.dumps(m))
    build(tmp_path, p)


def test_one_removed_rule_keeps_the_record_trusted(tmp_path, p):
    build(tmp_path, p)
    sp = tmp_path / ".claude" / "settings.json"
    s = json.loads(sp.read_text())
    s["permissions"]["allow"] = s["permissions"]["allow"][1:]  # the user took one rule out
    sp.write_text(json.dumps(s))
    assert left(tmp_path)[".claude/settings.json"] is None
    build(tmp_path, p)  # a rerun still knows what is Full Fat's
    assert left(tmp_path)[".claude/settings.json"] is None


def test_an_untrusted_record_still_says_whether_the_file_was_there(tmp_path, p):
    build(tmp_path, p)  # Full Fat made the file
    sp = tmp_path / ".claude" / "settings.json"
    sp.write_text(json.dumps({"permissions": {"deny": ["Bash"]}}))  # made again by the user
    build(tmp_path, p)
    rec = workspace.read_manifest(tmp_path)["merged"][".claude/settings.json"]
    assert rec["existed"] is False and "Bash" not in rec["added"]["permissions.deny"]


def test_an_unreadable_old_file_is_left_to_the_user(tmp_path, p, monkeypatch):
    build(tmp_path, p)
    del p.personas["evelyn"]
    real = Path.read_bytes

    def read_bytes(self):
        if self.name == "evelyn.md":
            raise PermissionError("no")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    res = build(tmp_path, p)
    assert res.dropped == ["jasp/personas/evelyn.md"] and (tmp_path / "jasp/personas/evelyn.md").exists()


def test_listen_all_and_ipv6_addresses_make_working_urls(tmp_path):
    from full_fat import jasp
    assert jasp.connect_host("0.0.0.0") == "127.0.0.1" and jasp.connect_host("::") == "::1"
    assert jasp.connect_host("[::1]") == "::1" and jasp.connect_host("192.168.1.5") == "192.168.1.5"
    assert jasp.rpc_url("::1", 5) == "http://[::1]:5/rpc"
    assert jasp.rpc_url("0.0.0.0", 5) == "http://127.0.0.1:5/rpc"
    assert workspace.mcp_server("uvx", "::1", 5)["env"] == {"JASP_RPC_URL": "http://[::1]:5/rpc"}
    assert 'JASP_RPC_URL = "http://[::1]:5/rpc"' in workspace.codex_config("uvx", "::1", 5, False)
    ini = tmp_path / "JASP.conf"
    ini.write_text("[General]\nrpcServerIp=0.0.0.0\nrpcServerPort=7\n")
    j = jasp.Jasp(found=True, stores=[jasp.Store("ini", "JASP", path=ini)])
    assert j.host_port() == ("127.0.0.1", 7)
    ini.write_text("[General]\nrpcServerIp=::\n")
    assert j.host_port()[0] == "::1"


def test_any_spelling_of_the_unspecified_address_maps():
    from full_fat import jasp
    assert jasp.connect_host("::0") == "::1" and jasp.connect_host("0:0::0") == "::1"
    assert jasp.connect_host("0.0.0.0") == "127.0.0.1" and jasp.connect_host("localhost") == "localhost"


def test_zero_is_the_unspecified_address_too():
    from full_fat import jasp
    assert jasp.connect_host("0") == "127.0.0.1"


@pytest.mark.parametrize("var,sub", [
    ("UV_INSTALL_DIR", ""), ("UV_INSTALL_DIR", "bin"), ("CARGO_DIST_FORCE_INSTALL_DIR", ""),
    ("CARGO_DIST_FORCE_INSTALL_DIR", "bin"), ("UV_UNMANAGED_INSTALL", ""), ("UV_UNMANAGED_INSTALL", "bin"),
    ("XDG_BIN_HOME", ""), ("XDG_DATA_HOME", "../bin"),
])
def test_find_uvx_where_uvs_installer_put_it(tmp_path, monkeypatch, var, sub):
    import os
    for v in (*workspace.UV_DIR_VARS, "XDG_BIN_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(workspace.shutil, "which", lambda name: None)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    name = "uvx.exe" if os.name == "nt" else "uvx"
    assert workspace.find_uvx() == "uvx"
    base = tmp_path / "custom" / "data"
    base.mkdir(parents=True)
    folder = (base / sub).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("")
    monkeypatch.setenv(var, str(base))
    assert workspace.find_uvx() == str(folder / name)


def test_find_uvx_follows_uvs_order(tmp_path, monkeypatch):
    import os
    for v in (*workspace.UV_DIR_VARS, "XDG_BIN_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(workspace.shutil, "which", lambda name: None)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    name = "uvx.exe" if os.name == "nt" else "uvx"
    tmp_path = tmp_path.resolve()
    for d in (tmp_path / "home" / ".local" / "bin", tmp_path / "xdg", tmp_path / "uv"):
        d.mkdir(parents=True)
        (d / name).write_text("")
    assert workspace.find_uvx() == str(tmp_path / "home" / ".local" / "bin" / name)
    monkeypatch.setenv("XDG_BIN_HOME", str(tmp_path / "xdg"))
    assert workspace.find_uvx() == str(tmp_path / "xdg" / name)
    monkeypatch.setenv("UV_INSTALL_DIR", str(tmp_path / "uv"))
    assert workspace.find_uvx() == str(tmp_path / "uv" / name)


def test_a_junction_is_noticed_without_path_is_junction(monkeypatch):
    import os
    import stat
    from types import SimpleNamespace

    monkeypatch.setattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003, raising=False)
    tags = {"junction": 0xA0000003, "other": 0xA000000C, "plain": None}
    monkeypatch.setattr(os, "lstat", lambda path: SimpleNamespace(st_reparse_tag=tags[path]))
    assert workspace._is_junction("junction") is True  # a str has no is_junction, as a 3.11 Path: the tag decides
    assert workspace._is_junction("other") is False and workspace._is_junction("plain") is False


def test_a_plain_folder_is_not_a_junction_on_any_python(tmp_path, monkeypatch):
    class OldPath(type(tmp_path)):
        is_junction = None  # as Python 3.11
    assert workspace._is_junction(tmp_path) is False
    d = tmp_path / "d"
    d.mkdir()
    assert workspace._is_junction(OldPath(d)) is False
