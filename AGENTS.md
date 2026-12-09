# Full Fat: notes for AI assistants

Project-specific rules. General repo rules are in the owner's conventions file.

## Ground rules (never change these)

- **Never put JASP's prompts in this repository.** They are AGPL-3.0 text from jasp-stats/jasp-desktop. They are
  downloaded at setup time (`src/full_fat/prompts.py`) into the user's chat folder, with `jasp/source.txt`
  saying where they came from. Test fixtures use made-up text shaped like JASP's.
- **JASP's connection setting is on only while Full Fat opens JASP** (`link.py`). While `rpcServerEnabled` is on,
  any program on the computer can reach JASP, so it must never stay on. `full-fat launch` switches it on, starts
  JASP, waits until JASP answers, and switches it off again, also when it fails or is stopped (`cli.connect`'s
  `finally`). Closing the Terminal (SIGHUP), logout or shutdown (SIGTERM) stop it like Ctrl+C so the `finally`
  runs (`cli.StopSignals`, handlers not SIG_IGN so JASP gets the defaults). Only the first signal stops it,
  later ones wait until the switch-off is done (a shell may send SIGHUP twice). Helper programs such as
  `defaults` run in a session of their own (`jasp.run`), so the Terminal's hang-up doesn't kill them, and a
  macOS store is written without reading it first. On Windows, Ctrl+Break (SIGBREAK) stops it like Ctrl+C, and
  closing the console window or Ctrl+Break switches it off in a SetConsoleCtrlHandler handler
  (`cli.console_close_guard`, not tried on a real Windows machine). Windows sends
  logoff and shutdown only to console programs without user32.dll, which Python's ssl loads, so those are not
  covered. The handler and the main thread take `cli.SETTING_LOCK` to change the setting, and once the window
  is closing the main thread no longer switches it on (`cli.WINDOW_CLOSING`). Setup only backs up JASP's
  settings, records the original value and leaves it off. A user who had it on before Full Fat keeps it
  (`link.users_own`), until they switch it off in JASP: launch and setup then record the value it has now
  (`link.refresh`, only on a definite reading, `Store.read`). The old `setup.sh` switched it on for good with no
  record: setup records `previous=None` and switches it off when there is no record, it is on and the chat folder
  or `~/JASP-AI` (the script's default) was made by that script (`workspace.made_by_old_script`: a `MARKERS` file
  and no manifest). Only one launch at a time switches the setting: `link.LaunchLock` (`launch.lock` in Full Fat's
  own folder, the system's file lock, `flock` or `msvcrt.locking`, so it goes when the process ends however it
  ends) is held from switch-on to switch-off. A second launch (the icon clicked twice) only pings until JASP
  answers, and takes over only when the first one ends. It never switches the setting, opens JASP or switches it
  off in its `finally` or console handler while another holds the lock. Setup (`prepare_link`) leaves the setting
  alone and records nothing then, and uninstall stops (exit 1) without changing anything. On a drive without file
  locks (`flock` fails with ENOLCK and the like) a launch carries on without the lock. Only the key
  `rpcServerEnabled` is ever changed. An INI file is changed under Qt's own lock (`jasp.qt_lock`: `<file>.lock`
  next to the path as given, made with `O_EXCL` in QLockFile's format: pid, program name and host name, with empty
  host and boot ids; Full Fat waits while it exists, up to `QT_LOCK_WAIT` (40 s), after which a switch-on stops and
  a switch-off (`link.restore`) writes anyway, and treats it as stale like QLockFile: older than 30 s, or from this
  computer with its program gone. On Linux and macOS it also holds `flock` and removes a stale lock only when
  nobody holds that), because QSettings rereads and merges under that lock. `link.switch_off` reads an INI store
  again `RECHECK_AFTER` (1 s) later and switches it off again if it was undone (not in the Windows console handler,
  which has 5 s). Checked on Linux against Qt 6.12's QSettings and QLockFile. The Windows lock code (`CreateFile`
  share modes, `GetModuleFileNameW`, `OpenProcess`, `msvcrt.locking`) is not tried on Windows. Changing it while
  JASP runs is safe: JASP reads it once at start-up and writes back only keys it changed itself (see the end of
  `jasp.py`'s docstring for the source lines). On macOS go through `defaults` (cfprefsd caches plists). Never
  describe what an open connection could be used for in any public file, commit or log; the README and
  LEGAL say only that other programs on the computer can reach JASP while it is on.
- **Full Fat never handles logins or tokens.** Sign-in is the apps' own (`claude auth login`, `codex login`);
  Full Fat reads their exit codes (`claude auth status`, `codex login status`), and from Claude's status only
  the kind of sign-in (`authMethod`, `apiProvider`), never names, emails or tokens.
- **Full Fat's own records** (`state.save`): every save takes `state.json.lock` (the system's file lock, up to
  10 s, carrying on without it on a drive without locks) around its read-modify-write and writes through a temp
  file of its own, so a launch and a setup at once keep both changes.
- **Never wipe user files.** A rerun merges `.mcp.json` and `.claude/settings.json`, and keeps an edited text file
  as `<name>.old-<date>` (a free name: `-2`, `-3` within one second). Setup never writes through a link: a linked
  file or folder on the way to a file it writes is renamed to such a name (`workspace._no_links`), so a
  `CLAUDE.md` linked to `AGENTS.md` or a shared `.claude` stays as it is (a Windows junction counts as a link).
  A JSON settings file that isn't valid JSON is kept the same way and Full Fat starts from `{}`. Each of the
  user's own files set aside like this (not a changed Full Fat file, unless the name already has a record: then
  the user wrote their own text over Full Fat's) is recorded in the manifest's `set_aside` (`file`, `kept_as`,
  `unreadable`, `older`). A newer copy for the same name becomes `kept_as` and the earlier ones move to `older`.
  A record counts only when `kept_as` (and each `older`) is a `.old-<date>-<time>[-n]` name of that same file
  inside the folder (`workspace.set_aside`); anything else is ignored and counts as the user's file. Uninstall
  renames the newest back (`workspace.put_back`, deepest first, never through a link) once nothing is at its
  name: after Full Fat's file there was deleted, or for an unreadable JSON file after Full Fat's own file there
  is deleted because nothing of the user's is left in it. Otherwise the copy stays with a line saying so, and
  older copies stay with a line each.
  `.full-fat.json` holds the hashes of what Full Fat wrote. A rerun keeps listing
  `CLAUDE.md` while its hash matches (a copy equal to the template only in a 0.1.0 folder: manifest without
  `merged` and without `CLAUDE.md`; never on a first setup, where an `@AGENTS.md` file is the user's). It
  deletes listed files it no longer writes (a dropped persona, `/annotate`) only while their bytes still
  match, and says so; a changed one drops out of the manifest with a line saying it is the user's now.
  Folders made by the old
  `setup.sh` (no manifest) are recognised by `workspace.MARKERS`: how setup.sh's `AGENTS.md` or Codex file
  started, never text a newer Full Fat writes (a folder uninstall kept has no manifest either, and its files are
  the user's). Only in such a folder does a file that starts as setup.sh's (`SETUP_SH_FILES`), or one of the
  prompts setup.sh downloaded into `jasp/`, count as Full Fat's and get replaced without a copy. Uninstall touches only a folder with a
  manifest, deletes only listed files whose hash still matches, then the folders it made if they are empty.
  A `.DS_Store`, `desktop.ini` or `Thumbs.db` counts as nobody's only when it is a regular file (not a link)
  directly in the chat folder, in its `plots` folder or in a folder holding Full Fat's own files: there it is
  not counted as the user's, and it is removed when nothing else is left. Anywhere else it is the user's.
  The two JSON files are never deleted whole. The manifest's `merged` records per file what Full Fat added
  (`added`; list keys: the items; other keys: the value, taken out only while unchanged), the tables and
  lists it made (`created`, pruned only when empty) and whether the file was there before (`existed`: then it
  is never deleted). Something already there counts as Full Fat's only when an earlier run recorded it and
  that record is trusted (`previous_record`): the file's hash matches, or it still holds at least one
  `mcp__jasp*` allow or ask rule Full Fat added (nobody writes those by hand, and a merge takes them out of the
  user's lists; a file the user deleted and made again is theirs). An untrusted record still gives `existed`. Uninstall takes that out (`workspace.unmerge`)
  and deletes the file only when it is empty and Full Fat made it. A linked (symlinked) JSON file is left
  alone with a line saying so. A manifest without `merged` (Full Fat 0.1.0): a file whose hash matches loses
  the entries Full Fat writes (`guess_added`) as if Full Fat had made it, a changed one is kept whole, and a
  rerun writes the record.
  Setup refuses a chat folder that is the home folder or above it, or is, holds or lies inside the folder of
  Codex's or Claude Code's own settings (`cli.settings_folder_problem`: their settings there would apply
  everywhere). An existing folder with other files and no manifest
  (`workspace.has_other_files`; `.DS_Store`, `desktop.ini` and `Thumbs.db` don't count, and in a setup.sh
  folder neither do the files setup.sh wrote) is used only after a yes, never with `--yes`. The chat folder's
  path is `cli.chat_path`: resolved (links followed, as Codex's working folder is) on Linux and macOS; on
  Windows only `abspath` + `normpath`, because `resolve()` turns a mapped drive into a UNC path and a subst
  drive into its real folder (what Codex uses there is not checked).
  Questions that delete or install take closed input as No (`ui.yes_no(on_eof=False)`).
- **Nothing is installed without a yes.** `--yes` and the installer's no-terminal fallback never install Claude
  Code or Codex; `--install-apps` is the explicit switch. Setup exits 1 (not "Done") when no chat app is ready.
- **Settings files keep their form.** Writes to `~/.codex/config.toml` and JASP's INI go through symlinks to the
  real file, keep its permissions and its line endings (`apps.write_keep`, `jasp._atomic_write`). Removing the
  trust block is refused when keys follow it in its table. JASP's INI is read the way Qt's QSettings reads it
  (`jasp._ini_parse`, a port of qsettings.cpp's readIniLine/readIniFile/readIniSection): keys above any section
  are General, the last of a repeated key wins, `;` outside quotes starts a comment, keys ignore case on Windows
  only, a U+FEFF at the start of a key, section name or value is dropped (QString::fromUtf8), and on/off is
  `QVariant::toBool` (`jasp.qt_bool`: off only for empty, `0` or `false`, and a list is off). A value in Qt's
  binary form (`@Variant(...)`, `@DateTime(...)`), which Full Fat doesn't decode, counts as on
  (`jasp.ini_enabled`), so it is switched off after a launch and is never the user's own.
  A change rewrites the last line Qt reads for the key and takes out the others, and is refused
  (`jasp.SettingsNotUnderstood`) unless the new text reads back with the key as meant and every other key as
  before. After writing, the file is read again and put back when it doesn't. Checked against Qt 6.12 on random
  hand-edited files; Qt never writes these shapes itself.
- **Codex trust**: only append a `[projects."<chat folder>"]` table to `~/.codex/config.toml` when there is no
  entry for that folder, the file is UTF-8 (a leading BOM is kept) and parses, `projects` is a table of tables and
  the new text parses too. Any other shape, a trust level that is not "trusted" or "untrusted", or a file that
  can't be written is left untouched (`skipped`, with a plain message), never a crash. Never touch other entries.
  An existing `"untrusted"` entry is the user's and is never changed either: Codex then skips the folder's
  settings without asking again, so setup ends "Almost done" (exit 1, also with `--no-trust`) and setup and
  `doctor` say how to change it (`cli.codex_distrusts`). Uninstall removes exactly the blocks Full Fat appended
  and restores the file (a blank last line may be lost): state key `codex_trust_added` lists every folder it
  trusted (Full Fat 0.1.0 stored one string, read as a list of one). When setup made `config.toml` itself
  (`codex_config_made`), uninstall deletes it if nothing is left in it, and the `config.toml.before-full-fat`
  backup setup made of it if that holds only Full Fat's own trust blocks and setup made it (`codex_backup_made`);
  when setup made `~/.codex` too (`codex_home_made`), that goes if it is empty then. Setup records every chat
  folder it made in state `dirs` (`cli.chat_folders` also reads `dir` and the trust list, for older states).
  A state from Full Fat 0.1.0 (`dir` but no `dirs`) is filled in by `cli.from_0_1_0` at the start of setup
  (saved) and uninstall: the default chat folder joins `dirs` when it has a manifest, a trust block in Full
  Fat's exact form for a chat folder with a manifest joins `codex_trust_added`, and when that list is not
  empty the three `codex_*_made` keys are set, so an empty `config.toml`, a backup holding only Full Fat's
  blocks and an empty `~/.codex` go as for newer installs.
  Uninstall offers the folder in `dir` (or `--dir`), then each other one that still has a manifest, one question
  each (paths compared resolved, so an old record of the same folder is not asked twice). When a folder is kept
  (No) or a trust block is left, `state.json` is written again with those (`dir`, `dirs`, `codex_trust_added`)
  and the `uninstall --dir` line is shown. It keeps its other keys too (apps, persona, JASP settings file and so
  on); `launchers` and `jasp_changes`, which are undone, are dropped, and so are the `codex_*_made` keys once
  there is no trust entry left (or the Codex settings file is gone). Claude
  Code has no supported trust setting, so don't edit `~/.claude.json`.
- **The chat folder's name has a space** (`Full Fat`). Quote it in every script and command, and wrap paths in
  `ui.keep()` in messages, or the line wrapping splits them.
- **Launchers are only removed or replaced if the state key `launchers` records them** and they still hold
  Full Fat's mark (`launcher.MARKS`; a Windows `.lnk` holds it in its UTF-16 description). Icon pictures
  Full Fat installs (Linux hicolor PNGs, the Windows `.ico`) are recorded there too and removed only while they
  are byte for byte Full Fat's. Never look for launchers by name. Setup follows the same rule when it writes:
  anything else at a launcher's name (the user's own file, an unrecorded one, a link) is left alone with a plain
  message and the launcher takes the next free name (`Full Fat 2`, `full-fat-2.desktop`, `launcher._free_path`).
  Every file goes through a temporary file and `os.replace` (`launcher._write_file`), never through a link.
  Uninstall never deletes a link at a recorded path (`launcher.remove` checks with `lstat`).
- **Folders setup made are recorded too** (state `folders_made`, `cli.missing_folders`): the ones above the
  chat folder that were not there, and those `launcher.folders` lists (Linux hicolor `<size>/apps` and
  `applications`, the Windows Desktop) with any missing parents. Uninstall removes each one that is empty then,
  the deepest first, never a link, the home folder or above (`cli.remove_made_folders`); the ones still there
  stay recorded when the state is kept.
- Plain English in every message a user sees. No "MCP", "RPC" or "config" in setup messages (README Notes and
  code comments may use them).

## jasp-mcp

Pinned to `6f675f63977073d342a5f1998fe99c3511190924` (`workspace.JASP_MCP_SHA`) and run as
`uvx --with "mcp<2" --from "jasp-mcp @ https://github.com/jasp-stats/jasp-mcp/archive/<sha>.zip" jasp-mcp`.
- That commit is upstream pull request #2 (FBartos, open, one commit on top of main `72d9d7be`; main has not
  moved since). It lives on the fork `FBartos/jasp-mcp`, but GitHub keeps it in jasp-stats/jasp-mcp as
  `refs/pull/2/head`, so the jasp-stats archive link above serves it by hash (checked 2026-11-23: HTTP 200,
  same bytes as the fork's link, uvx builds it with a clean cache). A merge commit keeps it on main; a squash or
  rebase merge leaves it on the pull request's ref, which GitHub does not delete. The one risk is a force-push
  to the PR branch before it merges: the old commit is then on no ref. `tests/test_network.py` checks the link
  (`pytest -m network`). When #2 merges, move the pin to main. `mcp<2` stays until #1 (the same cap) merges.
- **Fallback:** setup asks GitHub for the pinned archive first (`connector.pick_url`, a HEAD request). Only a
  404 or 410 for it (and not for the fallback) makes setup write main's commit
  (`workspace.JASP_MCP_FALLBACK_SHA`, `72d9d7be`) into `.mcp.json` and `.codex/config.toml`; offline or any
  other error keeps the pin, and the connector start explains the failure. `doctor` says to run setup again
  only when the connector does not start and GitHub says the folder's own archive is gone
  (`connector.folder_archive_gone`); otherwise it gives `connector.explain`. Tests stub
  `archive_gone` (conftest) unless marked `real_connector`. Don't push a tag or a fork copy of the commit
  without the owner.
- **Never use `git+https`**: it needs git, which new Macs and Windows PCs lack (on a Mac it opens Apple's
  "install developer tools" dialog). The archive builds with hatchling and no git. CI's installer job hides git
  to keep this true.
- jasp-mcp crashes with the MCP Python SDK 2.x (`'Server' object has no attribute 'list_tools'`), hence `mcp<2`.
- Setup starts the connector once (`connector.warm`: MCP `initialize`, then stop) so the first chat doesn't time
  out while uvx downloads about 30 packages. Setup fails (exit 1) if that fails, with a message from
  `connector.explain`.
- **Compiled packages come only as wheels** (`workspace.WHEEL_ONLY`, `--no-build-package` for each): cryptography
  50.0.2 has no Intel Mac wheel, and building it needs Rust. uvx has no `--only-binary`, and `--no-build` would
  also refuse to build jasp-mcp's own source archive. CI's `connector-intel-mac` job checks it.
- **Tools vanished for about 2 s after a long call** with `72d9d7be` (reproduced 2026-11-23, JASP 0.99.0
  Flatpak, jaspProcess 0.95.5). `server._poll_jasp` pings every 2 s and cleared all tools on one failed ping.
  JASP's dispatcher (`Desktop/rpc/jasprpcdispatcher.cpp` v0.99.0 line 552) answers every call that arrives
  while `analysis_run`, `analysis_results`, `data_load` or `data_load_status` wait in a nested event loop with
  -32000 "Procedure call already in flight", so a ping during a 1.6 s run cleared the tools. Not a stall:
  pings took at most 0.11 s.
  Pull request #2 treats any JSON-RPC error answer as alive, so only a transport failure clears the tools
  (checked against a stand-in JASP with the same one-call guard: no `tools/list_changed` during a 7 s run).
  `templates/environment.md` still tells the assistant to wait, for folders made with the old pin and for real
  drop-outs.
- **What the pin does not fix** (review of 2026-11-23, source unless marked). Full Fat does not wrap or patch
  jasp-mcp; `environment.md` covers each one:
  - the 2 s ping is a read call to JASP, and an idle JASP marks its pending state update as seen on it
    (`jasprpcdispatcher.cpp` 624-632). So the assistant almost never hears about edits made by hand in JASP's
    window, and the -32001 "state changed" check rarely fires. The assistant re-reads `jasp_get_analyses_state`.
  - a fixed 60 s HTTP timeout (`jasp_client.py` line 29), no environment variable or argument (only `--url` /
    `JASP_RPC_URL`). A longer call fails with an empty message while JASP keeps running (verified against the
    stand-in). The assistant keeps `timeoutMs` at 45000 or lower and polls `jasp_analysis_results`. Codex's
    own limit (`tool_timeout_sec`, default 60) is set to 120 (`workspace.CODEX_TOOL_TIMEOUT`, accepted by Codex
    0.169) so jasp-mcp's answer arrives first. Claude Code's limit (`MCP_TOOL_TIMEOUT`) defaults to 1e8 ms in
    2.1.330, so `.mcp.json` sets none.
  - parallel calls collide: JASP answers the second with -32000 (verified). The assistant calls one at a time.
  - errors come back as normal results (`isError` false) without `error.data`; a timeout's message is empty.
  - started before JASP, jasp-mcp has no tools until the client acts on `tools/list_changed`. `full-fat launch`
    pings JASP (`jasp.ping`, which takes an answer with its `id` and a `result`, or JASP's busy
    error -32000, as connected) before it starts the chat, and the first `tools/list`
    discovers the tools.
- **Inner variable boxes are dropped silently** when set in the same `analysis_run` as the main boxes they take
  their variables from (Process `processModels[].modelNumberIndependent`/`modelNumberModeratorW` with
  `covariates`/`factors`); a second run keeps them. JASP's option descriptions (`optionMeta`) leave out TabView
  options such as `processModels` (`QMLComponents/analysisform.cpp` `_controlOptionMeta` has no TabView case).
  `environment.md` covers both.
- Before moving the pin, run `tests/e2e_check_jasp.py` against a running JASP. The uvx path is written as an
  absolute path when found (`workspace.find_uvx`: PATH, then uv's installer folders in its own order, the same as
  `install.sh`'s `find_uv`), so the apps work even before the shell's PATH is updated.

## What JASP's source says (checked 2026-11-22 at v0.98.0, v0.98.1, v0.98.8, v0.99.0, development)

Use `git show <tag>:<path>` in a jasp-desktop clone. `jasp.py` and `prompts.py` cite these at the top.
- First version with the MCP server and AI prompts: **0.98.0** (v0.97.1 has neither). `jasp.MIN_VERSION`.
- Settings: `Desktop/main.cpp` (v0.98.1 424-440, v0.99.0 284-300) sets the Qt organisation/application
  (`JASP`/`JASP`, Windows MSIX `JASP-Stats-MSIX`/`JASPDesktop`, domain `jasp-stats.org`) and `IniFormat` on Windows.
  `Desktop/utilities/settings.cpp` v0.98.1 156-158 has the keys and defaults; 176-200 the Windows policy and
  legacy-registry order. Development adds `forced.json` and macOS managed preferences above the user's value.
- Plot folder: `Common/dirs.cpp` (tempDir, v0.98.1 52-104) is `AppLocalDataLocation/temp`.
- Prompts: `settings.cpp` entries `aiCommonSystemPrompt` and `aiAnnotationPrompt`; personas in
  `Resources/defaultPersonas.json`; JASP builds its system message in `Desktop/ai/aiBridge.cpp` (v0.98.1 569-590)
  and opens the chat with the hidden message "Give a short introduction." (line 312).
- The server starts at the end of the main window's constructor (`Desktop/mainwindow.cpp` v0.99.0 line 216), after
  `checkForUpdates()` (224-244), which on first start shows a blocking "Check for updates" dialog
  (`checkUpdatesAskUser`, default true). Until the user answers, JASP does not answer on its port. Full Fat tells the
  user; it does not change that setting. CI pre-answers it (found by `e2e-macos` on 2026-11-22).
- Windows program `JASPDesktop.exe` (`Desktop/CMakeLists.txt` v0.99.0 line 103); MSIX package names in
  `Tools/windows/msix/AppxManifest-*.xml.in`. MSIX package versions are not JASP's version (Store: a literal 1
  before the patch; v0.98.8 postfix 5 on the patch; v0.99.0 folds it in as patch*10+postfix).
  `jasp.msix_jasp_version` undoes that by rule, because `JASPDesktop.exe` carries no version resource (`icon.rc`
  holds only the icon, no tag up to development generates one). Known limit: from 0.99 on, if JASP sets a postfix
  again, the Store or standalone number cannot be told apart from a larger patch. No MSI since v0.97.0
  (`6455eb92f` deleted `Tools/windows/msi`;
  only MSIX and ZIP remain), so an installed (MSI) JASP is 0.96 or older, below `MIN_VERSION`. `detect_windows`
  still handles one next to a Store JASP: the settings Full Fat switches are always those of the JASP it opens.
  macOS `Tools/macOS/Info.plist.in` (CFBundleVersion is the full version, CFBundleShortVersionString only
  major.minor).

Researched from source but **not tried on a real machine**: everything Windows and macOS (paths, MSIX redirection
under `%LOCALAPPDATA%\Packages\<family>\LocalCache`, the `org.jasp-stats.JASP` defaults domain, version detection).
What CI proves, and only this:
- `test`: the unit tests on three systems.
- `installer`: `install.sh` / `install.ps1` from the checked-out code (`FULL_FAT_SOURCE`, not the published
  link), git hidden, stand-in JASP settings, stand-in chat apps (`tests/make_stand_in_apps.py`), `--yes`. The
  icon starts a stand-in chat in the folder (a fake JASP answers the ping; on Windows through the shortcut's
  target), `doctor` must exit 0, setup runs a second time, and uninstall must leave nothing: not the folder,
  not any path the state's `launchers` recorded, not the Linux menu entry or any hicolor `full-fat.png`, not
  the Windows `.ico`, and no `~/.codex/config.toml` or `~/.codex` when there was none before. `install.cmd` is
  not run. On Windows `install.ps1` also goes through `iex`, as the install line does, with a source that fails
  at once: it must stop with an error and leave no functions, variables or `$ErrorActionPreference` in the
  session.
- `connector-intel-mac`: setup's connector start on an Intel Mac.
- `e2e-macos` (Apple Silicon) and `e2e-windows`: the real JASP 0.99.0, first-start dialog pre-answered.
  `full-fat launch` switches the setting on and JASP starts with its connection (macOS: Full Fat opens it;
  Windows ZIP: CI opens it while Full Fat waits). Then `tests/e2e_check_link.py`: the setting is off on disk while
  JASP answers; after JASP quits it is still off; JASP started again without Full Fat never answers. jasp-mcp talks
  to JASP, the double-clicked icon starts the stand-in chat, `doctor` must exit 0. No real Claude or Codex.
- `upstream.yml` (weekly, Mondays 06:00 UTC, and by hand): `pytest -m network` on Ubuntu only. It checks that
  the pinned connector archive still downloads, that the prompts parse for the newest jasp-desktop release, and
  that jasp-mcp pull requests #1 and #2 are still open. A red run means upstream moved: when #2 is merged, move
  the pin; when #1 is merged, drop `mcp<2` (see the jasp-mcp section); a pull request closed unmerged is red
  too. The network tests skip only on a local network failure (not an HTTP error); with `CI` or
  `GITHUB_ACTIONS` set, any failure is red. GitHub switches scheduled workflows off after 60 days without
  repository activity, so a quiet weekly check does not by itself mean all is fine.
- Flatpak JASP can report an older version than it is (its appdata file lags), so the version is never treated as
  certain; `--jasp-version` overrides it. It is saved as `jasp_version_set`, reused by setup and cleared by
  `--jasp-version auto`. The version found is never saved. A 0.1.0 `jasp_version` counts for `doctor` and `launch`
  when newer than the one found, and for setup only when the version found is below the minimum.

## Generated files (the user's chat folder, default "~/Full Fat")

- `AGENTS.md`: `templates/environment.md` + JASP's system prompt + "Persona Prompt:", "  Your name is: <name>" and
  the persona indented two spaces, exactly as `aiBridge.cpp` (v0.98.1 569-590) builds it.
- `CLAUDE.md`: `@AGENTS.md`, from `templates/claude-md.txt` (the repo itself must not have a CLAUDE.md).
- `.mcp.json`: starts jasp-mcp for Claude Code.
- `.claude/settings.json`: `enabledMcpjsonServers: [jasp]`, `MAX_MCP_OUTPUT_TOKENS` 100000,
  `permissions.defaultMode` "default" (fresh Claude Code 2.1.330 otherwise starts the folder in auto mode, which
  approves tools itself), allow `workspace.run_tools()` (`DEFAULT_TOOLS`, careful: `READ_ONLY_TOOLS`) and Read on
  JASP's plot folders, ask for every other JASP tool, deny Bash/PowerShell/Edit/Write/NotebookEdit. **No model or
  effortLevel**: project settings override what `/model` saves to the user's settings. `apps.launch_command`
  passes `--model opus --effort high` (Codex: `-m gpt-6.2-astra -c model_reasoning_effort="high"`) only when no
  user, folder or managed settings file sets them (a leading BOM is skipped; the user's legacy Codex `profile`
  selector counts, which Codex before 0.134 reads) and, for Claude, no `ANTHROPIC_MODEL`,
  `ANTHROPIC_DEFAULT_MODEL` or `CLAUDE_CODE_EFFORT_LEVEL` does, in the environment or a settings file's `env`
  block (`apps.claude_choices`). Claude's effort counts only for the model that will run: a `modelSettings`
  entry of the same family and version (an alias such as `opus` stands for `apps.ALIAS_VERSIONS` or newer,
  `opusplan` for Opus and Sonnet; `pytest -m network` checks that table against Claude Code's model page), or
  an `effortLevel` that Claude applies to it (in the user's file Claude ignores it for Opus, Sonnet and Haiku
  5.5, Fable 5.2 and newer). Managed settings are read from the system folder
  (`apps.claude_managed_dir`, file and `managed-settings.d`), not from MDM profiles or the registry. The order
  of precedence is in the docstrings, with the pages it was checked against. Values an earlier Full Fat wrote
  are removed on rerun.
- Tools that ask in every mode: `workspace.ASKING_TOOLS` (`write_report`, `analysis_createAnnotation`,
  `analysis_composeResults`, `data_load`). They put text into JASP's results page or replace JASP's data
  (`data_load` opens any file path, `Desktop/mainwindow.cpp` 1460). `JASP_ASSISTANT_TOOLS` is every method in JASP's
  `Resources/JASP_Capabilities.json` (`Desktop/gui/aipersonamodel.cpp` v0.98.1 402-433); everything there except the
  asking tools runs without asking.
- `.claude/commands/annotate.md`: `/annotate` with JASP's annotation prompt.
- `.codex/config.toml`: no model (see above) but `model_reasoning_effort = "high"`, because the ChatGPT app gets
  no command-line options (this wins over an effort in the user's own config; the in-chat picker still changes
  it per chat). Read-only sandbox, `approval_policy = "on-request"`,
  `features.shell_tool = false`, `web_search = "disabled"` (removes `web__run` from code mode, checked with Codex
  0.169), `approvals_reviewer = "user"` (a user-level `guardian_subagent` reviewer would otherwise approve for them).
  `view_image` stays: `features.view_image` can only switch it off, not limit its folders, and Codex needs it to
  see plots. Then
  `mcp_servers.jasp` with `default_tools_approval_mode = "prompt"` and `tools.<tool>.approval_mode = "approve"` for
  `run_tools()`. Keys from https://developers.openai.com/codex/config-reference
  (now served at learn.chatgpt.com/docs/config-file/config-reference), checked with Codex 0.169: "prompt" blocks
  in `codex exec`, "approve" runs, and the project file's `approvals_reviewer` is honoured.
  At the end, the ChatGPT app's extra tools are off: `features.apps = false`, `[mcp_servers.node_repl]` with
  `enabled = false` **and a placeholder `command`** (without one, Codex 0.169 refuses the whole file with
  "invalid transport" where the app isn't installed), and `[plugins."<name>"] enabled = false` for
  `workspace.DESKTOP_PLUGINS_OFF`. Checked with Codex 0.169 (bundled with chatgpt-bin 26.1111): `codex mcp list`
  and app-server `config/read` load the file with an empty CODEX_HOME and with the app's own config, and a chat
  opened in the app had none of those tools and ran at high effort.
  An older Codex CLI may refuse those keys, so setup and `doctor` run `codex mcp list` in the folder
  (`apps.codex_folder_problem`, 30 s): a non-zero exit whose text mentions the settings file is a problem, and
  the message gives Codex's install line as the update. When Codex failed and the user's own `~/.codex/config.toml`
  doesn't parse either (`apps.codex_settings_mistake`), the message names that file and the line instead.
  Python's `tomllib` reads TOML 1.0 only and Codex may accept newer forms, so that check alone never fails
  setup: without a failed `codex mcp list` (the app route) it is only a hint. No Codex CLI (app route), a
  timeout or another error passes. The CI stand-ins answer `mcp` with 0.
- `jasp/`: the downloaded prompts and `source.txt`. `.full-fat.json`: the manifest.
- `plots/` (only while or after a browser chat): copies of JASP's plot PNGs, made by `plots.Copier` in the
  Remote Control helper (`remote.watch`), at their path below JASP's temp folder (`.../temp/4/resources/1/x.png`
  becomes `plots/4/resources/1/x.png`). `plots/.full-fat-plots.json` lists them with hashes. Never a symlink,
  never over a file Full Fat didn't copy, never through a linked subfolder or temp file. A chat start never deletes copies (an earlier or running chat may link to them); uninstall deletes the unchanged ones. A copy that is gone is made again (the copier checks the copy, not only what it saw).
  Two chats may copy at once: each sync re-reads the index, and each save takes `plots/.full-fat-plots.json.lock`
  (a new file, `O_EXCL`, holding a pid + random token), re-reads the index and writes back only that copier's
  changes, so neither chat drops the other's entries. A pending change is dropped when the index has another
  hash for that path and the copy on disk matches it (another chat copied it since). The lock is removed only
  by the copier whose token it holds. A lock older than 30 s (a chat stopped while writing) is renamed to a
  name of its own before it is deleted. If its file number, time or content differs from what was checked,
  it is a live lock and is put back (`os.link`, or a rename where the drive has no hard links), so two chats
  can't both clear it. The content matters: a new lock often gets the stale one's file number on ext4 and
  tmpfs, but its token differs. One `_lock` call clears at most
  `LOCK_CLEARS` (2) stale locks and then gives up like for a held lock: on drives where a rename makes a new
  file, a lock put back can look stale again. A narrow window stays with three chats: if a third takes the
  lock between the put-back check and the put-back, the live lock is lost and two chats may write at once:
  the later write wins, and entries only the earlier one wrote drop out of the index (their copies are then
  left by uninstall as other files). Orphan `<lock>.<random>.stale` files
  count as leftovers too. A failed index write keeps the changes for the next sync; after three in a row `Copier.problem`
  holds a plain message that `cli.run_chat` shows after the chat. On Windows a read of the index can meet
  another chat's `os.replace` and fail: sync then keeps the last index it read and a save waits, so it heals
  on the next sync. Uninstall goes on when another chat holds the lock (the index stays as it is), and it
  deletes a lock or `.json.tmp` older than 30 s; `plots.copies` counts those as Full Fat's, not yours. Checked
  in claude.ai/code on 2026-11-23: a link to a real file in the folder opens (relative or absolute path); JASP's
  own path shows "Couldn't load this file"; a symlink in the folder does nothing, and Read asks for it as
  outside the folder. So copy, don't link, and don't widen Claude's write access. `templates/environment.md`
  tells the assistant to read the copy and link to it, with the session folder in the path (a plot's `data` is
  relative to the folder holding `resources/` in `jaspResultsRds`; JASP v0.99.0 `tempfiles.cpp`).

## The ChatGPT app route

The ChatGPT desktop app has a ChatGPT side and a Codex side. Only the Codex side uses the folder's
`.codex/config.toml` and `AGENTS.md` (the ChatGPT side asks before every JASP tool and searches the web). With
state `chatgpt_in = "app"` (setup's default when `apps.desktop_app_found()`), `full-fat launch` does the usual
`connect` (link on, JASP, ping, link off) and only then opens `apps.deep_link()` with `apps.open_desktop_app()`.
Not found or not opened: the Terminal chat, as before. The app route doesn't need the Codex CLI or its sign-in.
- The `prompt` parameter only fills the message box: the user presses Enter (checked on Linux). Say so.
- "Approve for me" in the app uses an automatic reviewer that overrides `approvals_reviewer = "user"`. The
  owner accepted this for the app route; the Terminal route still asks the user.
- JASP is started in its own session and the app by the system, so closing the Terminal afterwards stops
  nothing. Launch waits for Enter so a Linux or Windows window doesn't vanish before it can be read.
- Tried on Linux only (chatgpt-bin 26.1111). macOS and Windows detection is from documentation and the
  platforms' usual link registration, not from a real machine. Tests set `FULL_FAT_CHATGPT_APP=none` so the
  real app is never opened.

## Claude in the browser (Remote Control)

State `claude_in` ("browser", the default, or "terminal"; `--open-in browser|terminal`, and `--open-in
terminal` also sets `chatgpt_in`). `full-fat launch` adds `--remote-control "Full Fat"` before the greeting
when `remote.unavailable()` says yes: no API-key or provider variables, `claude auth status` JSON with
`authMethod` "claude.ai" and `apiProvider` "firstParty" (only those two fields are read), and `--remote-control`
in `claude --help`. Otherwise the chat stays in the Terminal with a plain message. Checked with Claude Code
2.1.330 (Max): the session is listed as "Full Fat" at claude.ai/code, approvals are buttons there, `/exit`
archives it, closing the Terminal ends it, and the flag left `remoteEnabled` (Claude's "all sessions" setting)
false.
- Opening the browser: Full Fat starts Claude Code as a child in the same Terminal and waits for it
  (`cli.run_chat`); only the Terminal-only chat on Linux and macOS is still exec'd. A helper thread
  (`remote.Helper`) polls `<CLAUDE_CONFIG_DIR or ~/.claude>/sessions/<child pid>.json` for `bridgeSessionId` and
  opens `https://claude.ai/code/<id>` with the system's opener, until Claude Code ends. On Windows an npm shim
  (`claude.cmd`, `codex.cmd`) is started without cmd.exe (`apps.npm_shim_target`): it reads the shim's lines
  from the end, notes its `SET "_prog=..."` lines (`%_prog%` must be Node), and runs Node plus the script, or
  the `.exe` the shim names directly when that file really is a program. For anything else it keeps the
  `.cmd`. So the child is Claude Code itself and no cmd.exe can ask "Terminate batch job". Only when a `.cmd`/`.bat` is still run is the child cmd.exe; then the
  helper takes the one session record whose `cwd` is the chat folder (string, then `os.path.samefile`), whose
  `kind` is "interactive" when it has one, and whose `startedAt` is at most 1 s before the start
  (`remote.folder_session_url`; two such records open nothing). That file is Claude
  Code's internal record: if it changes, nothing opens and the Terminal text says where to look. Reading
  Claude's printed link instead would need a pty proxy between Claude Code and the Terminal.
- The helper shares its progress in `Helper.state`: "opened" is set as soon as the system takes the link
  (`apps.open_link` True; a False is not retried and does not count), so `finish()` knows it even when the
  thread is still busy. A link still being handed over when `finish()` stops waiting counts as opened. An
  error in one tick is caught and the helper keeps going.
- Full Fat waits instead of exec'ing so it can catch a refused Remote Control (Team, Enterprise and Education
  admins can switch it off; only Max was tried): a non-zero exit within `remote.QUICK_EXIT` seconds, not a
  Ctrl+C code, with nothing opened (`remote.refused`), stops the helper and starts the chat again without
  `--remote-control`, with a plain message. A quick `/exit` (code 0) starts nothing.
- While Full Fat waits for a chat app (`cli.chat_owns_ctrl_c`, also the Windows Terminal chats), Ctrl+C runs a
  do-nothing handler, so only the chat app reacts and Full Fat returns its exit code. A handler, not
  `SIG_IGN`, because an ignored signal is inherited by the child.
- A session record only exists for a top-level Claude Code: started from inside another Claude Code session
  (CLAUDECODE and friends set), none is written. Unset those variables for a live test.
- The browser opens in the default browser. If that browser isn't signed in to claude.ai it shows a sign-in
  page, so the Terminal text always says to sign in and where to find the chat.

## Code

- `cli.py`: the commands (setup, launch, doctor, uninstall) and every message. `ui.py`: questions, `--yes`.
  `link.py`: JASP's connection setting (on only while Full Fat opens JASP). `apps.py` also finds and opens the
  ChatGPT desktop app.
- `jasp.py`: detection per OS, the INI editor and the `Store` (INI file or macOS defaults domain), running and ping.
  `running()` (Linux) skips a JASP whose `/proc/<pid>/environ` has `APPCHECK_SESSION=`: a
  JASP testing tool (app-check) runs its own JASP on a hidden desktop with that variable, and the user cannot see
  or close it. A zombie (state Z or X in `/proc/<pid>/stat`) is not open and is skipped (only with one
  thread: a Z main thread with others running is alive).
  An unreadable environ of a live process counts as the user's JASP (the old behaviour: at worst Full Fat waits for
  JASP to close; it never opens a second JASP over the user's). Every caller (`_connect`'s "close JASP" wait and
  its "JASP closed again" check, `doctor`) goes through `running()`.
- The icon: `assets/icon/` has the SVG sources, their generators and Inter's licence (the "FF" outlines are
  Inter Black, OFL 1.1). `python3 -I assets/icon/build.py` (rsvg-convert, magick) writes `src/full_fat/icons/`
  (PNGs, `.ico`, `.icns`), which ships as package data. Linux: hicolor PNGs, `Icon=` is the absolute path of
  the 256 one. `Exec=`, `Path=` and `Icon=` follow the Desktop Entry Specification's quoting and string escapes
  (`launcher.desktop_exec`); the tests start entries for odd folder names with `gio launch` and run
  `desktop-file-validate` (CI installs it on Linux). Don't parse `Exec=` with `shlex` (shell rules differ).
  Windows: `Full Fat.lnk` on the Desktop (PowerShell WScript.Shell, paths passed as environment variables, the
  arguments quoted with `subprocess.list2cmdline`) that starts `full-fat.exe launch --window` itself, with the
  `.ico` in `state.config_dir()`. **No cmd.exe between the icon and the chat**: cmd.exe asks "Terminate batch
  job (Y/N)?" when a program it runs ends after any Ctrl+C. `--window` makes Full Fat set the window's title
  and UTF-8 code page (`cli.own_window`) and ask for Enter after a non-zero exit or a crash. If the shortcut
  can't be made, `Full Fat.cmd` on the Desktop runs `start "Full Fat" ... launch --window` and ends, so Full Fat
  gets a window without cmd.exe in it (`%` doubled). Neither holds the chat folder: `launch` takes the one in
  the state (`dir`), so no folder name meets cmd.exe's or the shell's `%` expansion. Older versions' shortcut
  opened `Full Fat.cmd` in `state.config_dir()`; setup still writes that script (the same `start` one, recorded)
  so an old icon pinned to the taskbar or Start keeps working, but only at that exact path, never another name.
  The script runs `chcp 65001` before `start`: cmd.exe reads each batch line in the window's code page as it
  gets to it, and the file is UTF-8 (a program path with ü). A shortcut's target with `%NAME%` in it is
  expanded by Windows (WScript.Shell saves it that way); the program path was in the old script too. macOS: NSWorkspace
  `setIcon` through `osascript -l JavaScript`, which nobody has seen work on a real Mac yet (CI only prints the
  file's extended attributes).
- `prompts.py`: download and C++ string literal parsing. `workspace.py`: the chat folder. `apps.py`: Claude Code
  and Codex. `launcher.py`: the Full Fat icon. `state.py`: Full Fat's own folder (answers, backups).

## Tests

`pip install -e ".[test]"`, then `pytest -q` (offline). `pytest -m network` fetches the real prompts for every
0.98.x tag, 0.99.0 and development. `python tests/e2e_check_jasp.py "$HOME/Full Fat"` checks a running JASP read-only.
Default arguments must not capture `jasp.running` or `jasp.ping` at import time: tests monkeypatch them.

## Choices that look like mistakes

- **No `install.command`** for Macs, although the conventions prefer a double-click installer: a browser
  download loses the executable bit (and gets quarantined), so a downloaded `.command` won't run. The Terminal
  line works on every Mac.
- **The chat app gets a real terminal as its input** (`cli.real_terminal_input`): the install line runs setup
  with `< /dev/tty`, and on macOS programs that watch input with kqueue fail on the `/dev/tty` alias.
