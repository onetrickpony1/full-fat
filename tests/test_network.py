"""Fetch the real prompts from GitHub. Run locally with: pytest -m network"""
import json
import os
import urllib.error
import urllib.request

import pytest

from full_fat import apps, connector, workspace
from full_fat.prompts import load_prompts


@pytest.mark.network
@pytest.mark.real_connector
def test_archive_gone_against_github():
    assert connector.archive_gone(workspace.JASP_MCP_URL) is False
    assert connector.archive_gone(workspace.JASP_MCP_FALLBACK_URL) is False
    assert connector.archive_gone(workspace.archive_url("0" * 40)) is True


@pytest.mark.network
def test_pinned_connector_archive_downloads():
    # The pin is a pull request's commit (jasp-stats/jasp-mcp #2): GitHub must still serve it by hash from the
    # jasp-stats link, or setup's connector start fails for everyone.
    with urllib.request.urlopen(workspace.JASP_MCP_URL, timeout=60) as r:
        assert r.status == 200
        assert r.read(4) == b"PK\x03\x04"


@pytest.mark.network
@pytest.mark.parametrize("version", ["0.98.0", "0.98.1", "0.98.8", "0.99.0", "1.0.0", None])
def test_real_prompts(version):
    p = load_prompts(version)
    assert p.system.startswith("You are JASP AI")
    assert "\\n" not in p.system and "\\\"" not in p.system
    assert p.annotate and p.annotate.startswith("Annotate only")
    assert {"alfred", "socrates", "evelyn"} <= set(p.personas)
    if version in ("1.0.0", None):
        assert p.ref == "development"
    else:
        assert p.ref == f"v{version}" and not p.notes


def _github(path):
    """One answer from GitHub as JSON. Skips the test when GitHub can't be reached (offline, rate limit)."""
    req = urllib.request.Request(
        "https://api.github.com/" + path, headers={"Accept": "application/vnd.github+json"})
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError:
        raise  # GitHub answered with an error: never a skip
    except (urllib.error.URLError, OSError) as e:
        if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
            raise
        pytest.skip(f"GitHub's API can't be reached: {type(e).__name__}")


@pytest.mark.network
def test_newest_jasp_release_prompts_parse():
    tag = _github("repos/jasp-stats/jasp-desktop/releases/latest")["tag_name"]
    version = tag.lstrip("v")
    p = load_prompts(version)
    assert p.system.startswith("You are JASP AI"), f"JASP {tag}: the system prompt no longer parses"
    assert p.annotate and p.annotate.startswith("Annotate only"), f"JASP {tag}: the annotate prompt changed"
    assert {"alfred", "socrates", "evelyn"} <= set(p.personas), f"JASP {tag}: the personas changed"
    assert not p.notes, f"JASP {tag}: some prompts came from the development branch: {p.notes}"
    assert p.ref == f"v{version}", f"JASP {tag}: no prompts under that tag (got {p.ref}); check how tags are named"


@pytest.mark.network
@pytest.mark.parametrize("number, what", [
    (2, "move the pin (workspace.JASP_MCP_SHA and its fallback) to jasp-mcp's main"),
    (1, "drop `mcp<2` from the jasp-mcp command (see AGENTS.md, jasp-mcp section)"),
])
def test_jasp_mcp_pull_request_still_open(number, what):
    pr = _github(f"repos/jasp-stats/jasp-mcp/pulls/{number}")
    assert not pr.get("merged_at"), f"jasp-mcp pull request #{number} was merged on {pr['merged_at']}: {what}."
    assert pr.get("state") == "open", (
        f"jasp-mcp pull request #{number} was closed without being merged: decide what to do about the pin "
        "(see AGENTS.md, jasp-mcp section).")


def _page(url):
    """A web page's text. Skips the test when the site can't be reached, except in CI."""
    req = urllib.request.Request(url, headers={"User-Agent": "full-fat-tests"})  # Python's own name gets a 403
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError:
        raise  # the site answered with an error: never a skip
    except (urllib.error.URLError, OSError) as e:
        if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
            raise
        pytest.skip(f"{url} can't be reached: {type(e).__name__}")


@pytest.mark.network
def test_claude_aliases_still_start_the_versions_full_fat_knows():
    # apps.ALIAS_VERSIONS decides which saved effort counts for "opus", "sonnet" and so on. When Claude Code
    # moves an alias to a newer model, this fails so the table gets updated.
    import re
    text = _page("https://code.claude.com/docs/en/model-config.md")
    row = re.search(r"^\| Anthropic API \| Opus ([\d.]+) \| Sonnet ([\d.]+) \| Haiku ([\d.]+) \|", text, re.M)
    assert row, "the table of what opus, sonnet and haiku start is gone or changed shape"
    fable = re.search(r"the `fable` alias resolves to .*? Fable ([\d.]+) everywhere else", text)
    assert fable, "the sentence on what fable starts is gone or changed shape"
    found = dict(zip(("opus", "sonnet", "haiku", "fable"), (*row.groups(), fable.group(1))))
    want = {k: ".".join(map(str, v)).removesuffix(".0") for k, v in apps.ALIAS_VERSIONS.items()}
    assert found == want
