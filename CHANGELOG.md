# Changelog

## 0.2.0 - 2026-12-09

### Features
- **`--jasp-version auto` goes back to the JASP version Full Fat finds.** A version you typed with
  `--jasp-version` is remembered, and setup now says so when it uses it again. Run setup with
  `--jasp-version auto` to forget it.
- **Linux computers without `curl` can install Full Fat.** Debian ships `wget` but not `curl`, so the README's line
  ended in "command not found", and setup then failed to install Claude Code or Codex the same way. The README
  now also gives a `wget` line, and setup uses `wget` for the chat app's installer (and in its "install it by
  hand" line) when `curl` is missing.

### Fixes

- **Changing JASP's settings on Windows no longer fails when the file is open for a moment.** Windows refuses to
  replace a file that another program, such as a virus scanner, has open, and the change stopped with "Permission
  denied". Full Fat now tries again for up to two seconds.

- **Setup no longer names subscription plans.** It offered "Claude (Pro or Max)" and "ChatGPT (Plus or Pro)",
  which left out other paid plans. It now says Claude or ChatGPT, and the README asks for a paid subscription.
- **Ctrl+Break on Windows switches JASP's connection off again.** Pressing Ctrl+Break while Full Fat waited for
  JASP ended Full Fat at once, and JASP's connection stayed on for every later JASP start. Full Fat now stops on
  Ctrl+Break the way it does on Ctrl+C, and switches the setting off first. Not tried on Windows.
- **Switch-off and uninstall problems are explained plainly.** When Full Fat could not switch JASP's connection
  off again, get JASP ready at setup, or put JASP's setting back at uninstall, it showed the raw error: on a Mac
  the settings tool's own output, for a settings file Full Fat's temporary file name. It now says what failed,
  where (JASP's settings or Full Fat's own folder) and what to do, as the switch-on already did.
- **Setup now notices a Windows junction on Python 3.11 too.** Only Python 3.12 and later can tell a junction
  from a folder with `Path.is_junction`, so on 3.11 setup wrote through a junction named `.claude` or `.codex` in
  the chat folder. It now reads the reparse tag instead. Not tried on Windows.
- **The first run after installing no longer prints a Python warning.** A docstring in the code had a
  backslash Python called an invalid escape, so `full-fat` showed a SyntaxWarning and a line of source before
  setup's own output (an install does not compile the code ahead of time). CI and the tests now compile the source
  with warnings as errors.
- **Adding ChatGPT after a Claude-only setup now defaults to the ChatGPT app.** A Claude-only setup saved the
  Terminal as ChatGPT's place, so with the app installed, setup later suggested (and with `--yes` used) the
  Terminal. Setup now saves a place for ChatGPT only when one was chosen. A Claude-only setup from Full Fat 0.1.0
  that saved "terminal" the same way is read as unset.
- **Uninstall no longer keeps a chat folder that holds only a system file.** A `.DS_Store`, `desktop.ini` or
  `Thumbs.db` (Finder and Explorer write them when you open a folder) counted as "your own files" and kept the
  folder. Uninstall now ignores them, removes them when nothing else is left, and then removes the folder. Only a
  regular file directly in the chat folder or in a folder Full Fat made counts; a link or a file in your own folder
  is yours.
- **An old saved JASP version no longer turns into one you set.** A version saved by Full Fat 0.1.0 and used
  because the JASP found was too old was then saved as typed, so it stuck after JASP was updated and setup said "as
  you set earlier". Only a version you type, or one saved as typed, is kept as typed now. An old version that is
  still needed stays saved under its old key, so setup, doctor and launch keep working and it drops away once JASP
  passes it.
- **Uninstall removes the empty folders setup made.** A chat folder in a folder that didn't exist yet left
  that folder behind empty, and on Linux the folders setup made for the icon pictures and the apps menu entry
  stayed empty too. Setup now records the folders it makes, and uninstall removes each one that is empty.
- **Uninstall after an update from Full Fat 0.1.0 cleans up everything 0.1.0 made.** Full Fat 0.1.0 remembered
  only the last chat folder and the last Codex trust entry, and not that it made Codex's settings file. So after
  0.1.0 set up `~/Full Fat` and then a second folder, uninstall left all of `~/Full Fat`, its trust entry and
  the backup of Codex's settings without a word, and after a newer setup on a 0.1.0 folder it left an empty
  Codex settings file and folder. Setup and uninstall now fill in what 0.1.0 didn't record: the default chat
  folder when it has Full Fat's record, and the trust entries of Full Fat's chat folders. An empty Codex
  settings file, a backup holding only Full Fat's entries and an empty Codex folder then go as for newer installs.
- **Uninstall puts back your own files that setup set aside.** In a folder that already had an `AGENTS.md`, a
  linked `CLAUDE.md` or a Codex settings file, setup keeps yours under a `.old-<date>` name, and uninstall left
  them there, so the project lost its instructions. A settings file setup couldn't read (a comment or a trailing
  comma) was left as Full Fat's empty `{}`, and uninstall said your own entries were kept. Setup now records the
  files it sets aside, and uninstall renames each back once Full Fat's file at that name is gone (Full Fat's
  empty settings file goes first). It mentions kept entries only when there are some, and on a first setup the
  message says your own file is kept, not that you changed one of Full Fat's.
- **Setup after an uninstall no longer overwrites files you changed.** Uninstall keeps Full Fat's files that
  you changed, and a later setup took the folder for one made by Full Fat's old setup script: the Codex settings
  file and `/annotate` still carry text that script's files had. So setup used the folder without asking (also
  with `--yes`, next to your own files) and replaced both files without a copy. Only the old script's own text
  counts now, so setup asks first (with `--yes` it stops) and keeps your changed files as `.old-<date>` copies.
  A folder from the old script that has other files in it is asked about too.
- **A Microsoft Store or standalone JASP on Windows is now taken for the version it really is.** JASP's package
  number is not its version (the Store one has a leading 1 and an extra digit on the patch), so Store 0.98.0
  showed as 0.98.10 and could fetch another release's prompts. Full Fat now works the real version out from the
  package number. A real 0.99.10 also no longer fetches 0.99.1's prompts. Not tried on Windows.
- **Clicking the Full Fat icon twice no longer leaves JASP without its connection, or opens it twice.** A second
  launch while JASP was still starting waited 30 seconds, said JASP "was started without its connection", and
  when stopped switched the setting off before the first JASP had read it, so that JASP never answered. Started
  within a few seconds, it opened a second JASP. `full-fat setup` during a launch did the same. Only one launch
  at a time now switches the setting and opens JASP: another one waits for JASP to answer (and takes over only
  if the first one ends without JASP), and setup leaves the setting alone. A JASP that is open with the setting
  on is waited for as long as a JASP start, not 30 seconds. `full-fat uninstall` during a launch now stops
  and says so instead of putting the setting back under it. Two Full Fats saving their records at once could
  fail or lose one's change; each save now waits for the other.
- **Upgrading from the old setup script no longer keeps JASP's connection on.** The old `setup.sh` switched
  the setting on for good and kept no record, so setup took it for yours, said "it stays on", and every launch
  left it on. When there is no record, the setting is on and the chat folder (or the script's own
  `~/JASP-AI`) was made by that script, setup now switches it off and says why.
- **Switching JASP's connection off in JASP is no longer undone by the next launch.** When the setting was on
  before Full Fat, Full Fat kept it on as yours. If you later switched it off in JASP, the next launch switched it
  on and then left it on for good, and `doctor` said it was yours. A launch or setup now notices that you
  switched it off and switches it off again after JASP has started.
- **A running JASP can no longer undo the switch-off.** JASP saves its settings under a lock file
  (`<settings file>.lock`) and rereads the file first, but Full Fat changed the file without that lock. A save by
  JASP that landed between Full Fat's read and write put the old value back, and when that was the switch-off,
  the connection stayed on without a word. Full Fat now takes the same lock (and waits while JASP holds it,
  treating a lock older than 30 seconds, or of a program that has ended, as left over), and reads the setting
  again a second after switching it off and switches it off again if something undid it. When the lock stays
  taken past 40 seconds, switching on stops, and switching off writes anyway.
- **JASP's settings are read the way JASP reads them, also when edited by hand.** A `rpcServerEnabled=false`
  line above `[General]` made Full Fat add a second line that JASP read as on, while Full Fat still read off, so
  the connection stayed on after every launch. A key listed twice, `[General] ;note`, a `; comment` after the
  value, a value such as `yes`, or a byte order mark (U+FEFF) before a key or value were read differently from
  JASP too, so a launch could fail or your own "on"
  was switched off. Full Fat now reads the file the way Qt does (a value in Qt's binary form, which Full Fat
  doesn't decode, counts as on, so it is switched off), changes or removes every line JASP would read for the
  setting, and reads the file again after writing: when it doesn't say what was meant, Full Fat puts
  back what was there and says so.
- **Uninstall no longer forgets a chat folder you keep, or one from before.** Answering No to deleting the
  chat folder's files still deleted Full Fat's record of it, so a second uninstall (and launch and doctor) looked
  in `~/Full Fat` instead and did nothing, and a Codex trust entry it had to leave could never be taken out. After
  setup in a second folder, uninstall cleaned only that one and left the first without a word. Setup now
  remembers every chat folder it made, uninstall offers each one, and it keeps the record of a folder you kept
  (with the line to remove it later) or a trust entry it left.
- **A CLAUDE.md that links to AGENTS.md no longer leaves the chat without instructions.** Setup wrote through
  links: it read AGENTS.md's new text through the link and then wrote `@AGENTS.md` through it into AGENTS.md, so
  Claude and Codex got no instructions, and a linked `.claude` or `.codex` folder shared with other projects got
  Full Fat's settings. Setup now keeps such a link under a `.old-<date>` name and writes its own file. Two runs
  in the same second also overwrote each other's `.old` copy, losing your original text. Each copy now gets a
  free name.
- **Setup no longer turns your home folder or an existing project into a chat folder unasked.** With `--dir`
  set to the home folder, Full Fat replaced your own Codex settings, added its rules (no programs, no file
  edits) to Claude Code's settings for every folder, and said "Done". In an existing project it did the same to
  that project's settings. Setup now refuses the home folder, the folders above it and the folders that hold
  Codex's or Claude Code's own settings, and asks before it uses a folder that already has other files in it
  (with `--yes` it stops and says why).
- **Setup says plainly when it can't use the chat folder.** A `--dir` that was a file, or a folder Full Fat
  may not write in, ended in a long error listing after JASP's instructions were downloaded. Setup now checks the
  folder first and says what is wrong with it and how to choose another.
- **Codex trusts the chat folder you meant, also when `--dir` has `..` or goes through a link.** Setup recorded
  and trusted the folder as typed (`a/../real/Full Fat`, or a path through a link such as macOS `/tmp`), while
  Codex sees the real folder, so it could ask to trust the folder again. Setup now records and trusts the real
  path. On Windows it only takes out the `..` (a mapped or subst drive keeps its letter).
- **Setup no longer shows a traceback when the download of JASP's instructions goes wrong.** A connection that
  dropped mid-file, a proxy that did not answer properly and a Wi-Fi login page in another encoding each ended
  setup with a wall of error text. Each now gives the usual plain "Could not download JASP's instructions" message.
- **The JASP tools start when uv was installed to its own folder.** If uv's installer put uv in the folder named by
  `UV_INSTALL_DIR`, `CARGO_DIST_FORCE_INSTALL_DIR`, `UV_UNMANAGED_INSTALL`, `XDG_BIN_HOME` or next to
  `XDG_DATA_HOME`, and that folder was not on PATH yet, setup wrote a bare `uvx` and the chat's JASP tools failed
  to start. Setup now looks in the same folders, in the same order, as uv's installer and Full Fat's installers.
- **The installers find uv where you told uv to go, and stop with a clear message when a step fails.** With
  `UV_INSTALL_DIR` set, the installers could not find uv after installing it, and the Windows installer also
  missed `XDG_BIN_HOME`. They now look where uv's own installer puts it. Offline, the macOS and Linux installer
  now says it could not download uv, instead of saying uv can't be found. On Windows a failed uv install, a failed
  `uv tool dir` or a user folder whose name has accented letters ended in a confusing "missing" message, and the
  installer left its settings and helper commands in your PowerShell window. Each step is now checked, the
  folder name is read correctly, and nothing stays behind in your window.
- **Running the Windows install line while a chat is open says to close it first.** Windows can't replace a
  program that is running, so the installer stopped with only uv's "Access is denied" error. It now checks for
  an open Full Fat before installing and asks you to close that window, and the failure message says the same.
- **JASP's version is found on a Flatpak in any language.** With the computer set to Dutch, Spanish, Russian and
  other languages, Flatpak printed "Versie:" instead of "Version:", so the version was never found: setup took
  the prompts from the development branch and an old JASP was not refused. Full Fat now asks Flatpak in English.
- **A Microsoft Store or standalone JASP on Windows is now taken for the version it really is.** JASP's package
  number is not its version (the Store one has a leading 1 and an extra digit on the patch), so Store 0.98.0
  showed as 0.98.10 and could fetch another release's prompts. Full Fat now works the real version out from the
  package number. A real 0.99.10 also no longer fetches 0.99.1's prompts. Not tried on Windows.
- **`doctor` reports the JASP you have now, not the one found at setup.** After a JASP update it kept saying the
  old version until setup was run again. Full Fat now finds the installed version afresh each time and uses a
  saved version only when you typed it with `--jasp-version`. A version saved by Full Fat 0.1.0 still counts
  when it is newer than the one found, until you run setup again.
- **A custom IP address in JASP's preferences no longer leaves the chat without JASP.** With `::1` in JASP's
  preferences, launch said it was connected but the chat got an address it could not use, so JASP's tools were
  missing. IPv6 addresses now go in brackets in every address Full Fat writes, `0.0.0.0` becomes `127.0.0.1` and
  `::` becomes `::1`.
- **Full Fat no longer waits for a JASP that has quit or that you cannot see (Linux).** A JASP that had exited
  but was not yet cleaned up by the program that started it, or one that a testing tool runs on a hidden
  desktop (its processes carry `APPCHECK_SESSION`), counted as your open JASP. So a chat asked you to close a
  JASP you could not see, and `doctor` said JASP was open. Full Fat now leaves both out.
- **Full Fat no longer damages JASP's settings file.** Switching JASP's connection on or off cut a setting such
  as your own AI prompt in two when it held certain rare line-break characters, turned bytes that aren't UTF-8
  into question-mark symbols, and added a second `[General]` section to a file that had a byte order mark (some
  older Windows editors add one) or a hand-written `[general]`, so JASP could start without its connection.
  Only real line breaks split lines now, the mark is kept, the section name is matched the way Qt does, and
  every line keeps its own line ending.
- **On Windows with both a Microsoft Store JASP and a newer installed JASP, the chat connects first time.**
  Full Fat switched the connection on in the Store JASP's settings but opened the other JASP, which then started
  without it, so the first chat waited and failed. Full Fat now switches the setting of the JASP it opens, and
  only that one. When it cannot find the newer JASP's program, it opens the Store JASP and uses its settings.
- **Starting a second chat while JASP is busy no longer asks you to close JASP.** While an analysis ran, JASP
  answered Full Fat's check with "busy", which Full Fat took for a JASP without its connection: it asked you to
  close a working JASP, and `doctor` said the same. JASP's busy answer now counts as connected. A program other than
  JASP on JASP's port no longer makes the check crash.
- **A chat start explains when JASP's settings can't be read or changed.** When Full Fat could not read or write
  JASP's settings (an unreadable, read-only or locked settings file, or macOS refusing the change), the chat
  start ended with a Python error (on a Mac, with the settings tool's own output) and could leave a
  `.full-fat-tmp` file in JASP's folder. It now says in plain words what went wrong and where (JASP's settings
  or Full Fat's own folder), leaves the setting as it was, and stops.
- **Closing the Terminal while Full Fat opens JASP no longer leaves JASP's connection on.** Closing the window,
  logging out or shutting down while Full Fat opened JASP or waited for it to answer left the setting switched
  on, so every later JASP start had its connection on. Full Fat now switches it off first, also when the
  console window is closed on Windows (not tried on a real Windows PC yet). On Windows, logging out or shutting
  down while Full Fat waits for JASP is still not covered. Pressing Ctrl+C again, or the Terminal sending its
  signal twice, no longer interrupts switching it off.
- **Uninstall removes Codex's trust entry also when a section follows it straight after.** If the blank line
  before Full Fat's trust entry in Codex's settings file was gone and another section followed the entry, uninstall
  left the entry in place. It now removes it and keeps the lines around it apart.
- **`--open-in` does what its help says.** `full-fat setup --app claude --open-in terminal` left ChatGPT chats in
  the ChatGPT app, and `--open-in app` was accepted on a computer without the ChatGPT app, so setup skipped Codex
  and only the Full Fat icon found out. `terminal` now moves both, and `app` without the app says so and sets up
  ChatGPT chats in the Terminal.
- **A mistake in your own Codex settings file is named as such.** When Codex's settings file in your home folder
  had a typing mistake, setup and `full-fat doctor` said your Codex was probably too old and told you to update
  it, which never helped. When Codex fails on it, they now say that this file has a mistake, on which line, and
  to correct it.
- **Setup tells you when Codex was told not to trust the chat folder.** If your Codex settings marked the chat
  folder as untrusted, setup said to choose yes when Codex asks, but Codex never asks again and ignored the
  folder's settings, so ChatGPT chats had no JASP tools. Setup and `full-fat doctor` now say what happened and
  which word to change, and setup no longer reports that it is done.
- **Setup and uninstall no longer crash on an unusual Codex settings file.** If the file listed its projects in a
  form Full Fat doesn't expect, held a trust level it doesn't know, wasn't plain UTF-8 text, or couldn't be
  written (read-only, or a folder in its place), setup stopped with a traceback. Full Fat now leaves the file
  untouched, says so in plain words and tells you to answer yes when Codex asks about the folder. A file that
  starts with a byte order mark now works, and removing the trust entry on uninstall restores the file,
  also when it had no final line break.
- **The chat keeps the model and effort you chose.** The Full Fat icon started Claude Code on Opus at high effort
  although you had chosen a model with `ANTHROPIC_MODEL` or `ANTHROPIC_DEFAULT_MODEL` (also in a settings file's
  `env` block, which wins over the same variable in your shell), an effort with `/effort` or
  `CLAUDE_CODE_EFFORT_LEVEL`, or a model in a settings file that starts with a byte order mark, and although
  your administrator's settings chose them. Codex got its model the same way although an older Codex's active
  profile chose one. Full Fat now leaves those choices alone and reads them as Claude Code does. An effort
  `/effort` saved for one model counts only when that model starts, also after an alias such as `opus` has
  moved to a newer model. With `opusplan`, an effort saved for either of the two models it runs counts. A
  top-level effort that Claude Code ignores for the model that starts no longer stops Full Fat from asking for
  high effort.
- **The assistant now links to plots at the right path.** JASP keeps its plots in a numbered session folder, but
  the instructions left it out, so the assistant's picture links pointed at a file that was not there and it
  often only described the plot. The instructions now give the session folder.
- **Odd text in JASP's prompts no longer breaks setup or garbles the prompt.** The reader for JASP's prompt
  source kept a backslash at the end of a line instead of joining the lines, took the first argument of
  `QT_TRANSLATE_NOOP("context", "text")` (the context) instead of the text, and crashed on a lone surrogate
  escape such as `\uD800`. It now joins spliced lines, reads the text, combines surrogate pairs into one
  character and replaces a lone one with a replacement character. JASP's current prompts read the same as before.
- **The JASP tools no longer vanish from the chat just after an analysis runs.** While JASP was busy, its
  connector took a busy answer for a closed JASP and dropped all its tools for a few seconds. Full Fat now uses
  the JASP team's fix for this (jasp-mcp pull request #2). Run setup again (or the install line) to get it.
  If GitHub ever stops serving that version, setup uses the connector's main version instead of failing.
  If the tools still disappear for a moment, the assistant asks you to send "continue" instead of telling you
  to restart. The restart advice is only for a chat that starts without them.
- **The assistant works from what is really in JASP.** It is rarely told when you change something in JASP's
  own window, so it could work from old options and undo your change. It now reads JASP's current state
  before it works on an analysis, and again when you say you changed something.
- **Slow analyses no longer get lost.** The connector gives up on a JASP call after 60 seconds while JASP keeps
  working, and the result was then lost behind an empty error. The assistant now asks for results and data
  loads in steps of at most 45 seconds. After three checks it tells you the analysis is still running and asks
  you to send "continue". After an unclear error it reads the analysis instead of running it again or telling
  you to restart. It also knows that JASP reports a finished analysis as "complete". Codex waits 120 seconds
  for a JASP tool instead of 60.
- **The assistant calls JASP one step at a time.** JASP turns away a second call while one is still running,
  so calls made side by side failed. When JASP is still busy with an earlier call, the assistant now asks you
  to send "continue" in a moment instead of trying again and again.
- **Analyses with variable boxes inside a model now get set up properly.** In a Process model, JASP empties
  boxes such as Independent X and Moderator W without an error when they are filled in the same step as the
  main variable boxes, and the model runs as "incomplete". The assistant now fills the main boxes first, starts
  from the analysis's own option descriptions, and checks the options JASP sends back after every run before
  it reports results.
- **Plot pictures keep reaching the browser chat when their list can't be written.** One failed write of the
  list of copied plots (a full disk, for example) quietly stopped the browser helper: no more plot copies, and
  the browser might not open. Now the copies go on, the list is written again on the next try, and if it keeps
  failing Full Fat tells you after the chat. Two browser chats in the same folder also no longer wipe each
  other's entries in that list, so uninstall finds all the copies. A browser link the system could not open
  no longer counts as opened, so a refused chat still starts again in the Terminal, and a link that opened
  is no longer forgotten when the helper is slow to stop.
- **The Windows icon no longer asks "Terminate batch job (Y/N)?", and its window stays open after Ctrl+C.** The
  icon ran Full Fat through a Command Prompt script. That script asked the question at the end of every chat in
  which you had pressed Ctrl+C (the usual way to stop a reply), closed the window at once on Y, and missed the
  exit code Ctrl+C leaves, so the window could close before you read its last lines. The icon now starts Full
  Fat itself, which sets up its window and waits for Enter after an error or a Ctrl+C. Run setup again (or the
  install line) to get the new icon. An older icon you pinned to the taskbar or Start keeps working. This
  follows from how Command Prompt works and has not been tried on a real Windows PC yet. The icon
  also works for chat folders with % in their name or a backslash at the end: it no longer holds the folder,
  where Command Prompt read `%NAME%` as a variable, and Full Fat opens the one setup made.
- **Ctrl+C at "Press Enter to close this window" no longer says "Stopped".** After the ChatGPT app opened, closing
  the window that way printed a message suggesting something had gone wrong and exited with an error code. It
  now ends with a clean exit.
- **Setup no longer crashes on Windows when an error message names a folder with accented letters.** When the
  Desktop shortcut could not be saved (for example because Windows' folder protection blocked it) and your user
  folder had a letter such as ü in its name, Python could not read PowerShell's error text and setup stopped
  with a traceback before recording the files it had made. Full Fat now only looks at whether the step worked,
  and puts the plain `Full Fat.cmd` on the Desktop instead. The same kind of text from other programs (such as
  Windows' process list) no longer stops Full Fat either.
- **A Claude Code or Codex installed with npm on Windows runs without Command Prompt in between.** npm installs
  them as `claude.cmd` and `codex.cmd`, which Windows runs through Command Prompt, so Full Fat waited for the
  browser link under Command Prompt's process and a Claude chat never opened in the browser. Shims made by npm 6
  and older also asked "Terminate batch job (Y/N)?" after a Ctrl+C (newer ones avoid it). Full Fat now reads
  npm's script and starts what it runs directly: today's npm Claude Code is its own program (`claude.exe`), and
  Codex runs with Node. A script it doesn't recognise, or a Claude Code whose install step did not finish, is
  used as before, and then Full Fat finds the browser chat by its folder and start time. Not tried on a real
  Windows PC yet.
- **Setup no longer writes over your own "Full Fat" icon.** A file you made at the name Full Fat uses for its
  icon (on the Desktop or in the applications menu) was replaced, and uninstall later deleted it. If that name
  was a link, the file it pointed to was overwritten. Full Fat now replaces only an icon it made and recorded,
  leaves anything else alone with a message, and calls its own icon "Full Fat 2" instead. Uninstall
  also leaves a link alone: a recorded icon replaced by a link to a file that looked like Full Fat's was deleted,
  and now only real files are removed.
- **Uninstall removes every carton picture setup put in place (Linux).** When one icon size could not be
  written (for example because another program's `full-fat.png` was already there), the sizes written before
  it were not recorded, so uninstall left them behind. Setup now records each picture as soon as it is written.
- **The Linux icon works for chat folders with unusual names.** With `"`, `$` or a backtick in the folder's
  name, the desktop refused to open the icon. With `%` it opened the wrong folder, and with a backslash the
  chat could not start in the folder. The icon now follows the desktop entry rules for every name, also when
  Full Fat itself is installed in a folder with `%` in its name.
- **Setup names the icon to double-click, and where it is.** It always said to double-click "Full Fat" on your
  Desktop, also when the icon was called "Full Fat 2" or when there was no Desktop folder and the icon was only
  in the apps menu. It now gives the icon's real name and place, and on Linux also points to the apps menu. A
  second Linux icon now shows its own name ("Full Fat 2"), so two icons no longer share a label.
- **Uninstall cleans up every chat folder setup made, and no longer forgets one you keep.** After setup in a
  second chat folder (`--dir`), uninstall cleaned only the last one: it left the first folder's files without
  a word and removed Codex's trust entry only for the last folder, and when you had no Codex settings before,
  it left an empty settings file. Answering No to deleting a chat folder's files still deleted Full Fat's
  record of it, so a second uninstall (and launch and doctor) looked in `~/Full Fat` instead and did nothing,
  and a Codex trust entry it had to leave could never be taken out. Setup now remembers every chat folder it
  makes. Uninstall asks about each one in turn, removes the trust entry for each folder Full Fat trusted, and
  deletes the Codex settings file and folder it made if nothing else is in them. A folder you keep, or a
  trust entry it has to leave, stays on record, and uninstall shows the line to remove it later.
- **Uninstall no longer leaves files behind after setup ran more than once.** Running setup again forgot
  `CLAUDE.md`, and a persona or `/annotate` command that the newer JASP no longer has, so uninstall left them
  and the chat folder. Setup now keeps track of them, and removes its own files that it no longer writes
  (unless you changed them). It tells you which files it removed and which it left to you.
- **Uninstall keeps your own entries in `.mcp.json` and `.claude/settings.json`.** Full Fat adds its entries
  to these files, but uninstall deleted them whole, with your own servers, hooks and rules in them. Uninstall
  now takes out only Full Fat's entries, keeps any of its values you changed, and deletes a file only when
  Full Fat made it and nothing of yours is left in it. Files and sections you made stay, even when empty.

## 0.1.0 - 2026-11-23

### Features
- **Set up a chat with Claude or ChatGPT that works with JASP, on Windows, macOS and Linux.** One install line
  installs Full Fat and starts a guided setup. It asks whether you pay for Claude or ChatGPT, installs Claude
  Code or Codex with the provider's own installer if you say yes, and starts the sign-in. Setup only says it is
  done when a chat app is ready.
- **JASP opens connected when you start a chat, and its connection setting stays off otherwise.** Full Fat
  finds JASP and its settings (also the Flatpak and Microsoft Store versions) and backs them up. The icon
  switches JASP's connection for AI apps on, opens JASP, and switches the setting off again as soon as JASP
  answers, because while it is on other programs on the computer can reach JASP. If you had switched it on
  yourself, it stays on.
- **JASP's own instructions and personas**, downloaded for the JASP version you have (0.98.0 or newer;
  nightlies use the newest ones). `/annotate` in Claude Code writes an annotation into the JASP output.
- **"Full Fat" icon on the Desktop.** It opens JASP connected (or asks you to close a JASP that was opened
  without the connection), then starts the chat with a greeting that says what you can ask.
- **Analyses run without asking; reports, annotations and loading data ask first**, in Claude Code and Codex,
  also where Claude Code would otherwise start in its automatic mode. `--careful` asks before every change to
  JASP. Shell commands and web search are off in the chat folder.
- **Starts on the top model at high effort**: Opus in Claude Code, GPT-6.2 Astra in Codex. A model you save as
  your default with `/model` is kept for the next chats.
- **Works on Intel Macs**: the parts the chat needs to reach JASP are installed as ready-made packages.
- **Clear first-chat steps**: the trust question in Claude Code needs the Down arrow, then Enter, and the
  approval question before loading data or writing a report is answered with the first option.
- **Notices when JASP does not start.** If the JASP that Full Fat opened closes or crashes, it says so and asks
  you to open JASP yourself, instead of waiting.
- **`full-fat doctor` and `full-fat uninstall`.** Doctor checks every part and says how to fix it. Uninstall
  asks first, removes the icon and only the files Full Fat made in the chat folder (the folder too if nothing
  else is in it), puts JASP's setting back and removes Codex's trust entry for the folder. It never deletes a
  folder Full Fat did not make.
- **Leaves your settings files as they are.** Codex's and JASP's settings keep their line endings, their
  permissions and any link to where they really live.
- **The chat lives in a "Full Fat" folder in your home folder.** Use `--dir` to put it somewhere else.
- **Safe to run again.** It updates the chat folder without deleting anything you added, and keeps your own
  version of any file it would replace.
- **ChatGPT chats can open in the ChatGPT app.** Before, a ChatGPT chat always started in a Terminal window.
  Now, if the ChatGPT app is installed, setup suggests it, and the icon opens JASP and then a new chat on the
  app's Codex side in the chat folder, with the first message typed in. If the app is missing or doesn't open,
  the chat starts in the Terminal as before. `--open-in terminal` keeps the Terminal.
- **The "Full Fat" icon is a milk carton.** Before, it showed Terminal's or Command Prompt's icon. Now Linux
  shows the carton on the Desktop and in the applications menu, Windows gets a "Full Fat" shortcut with the
  carton, and on a Mac Full Fat sets it as the Finder icon. Uninstall removes the icon files too.
- **Claude chats also open in your web browser.** Before, a Claude chat was only in the Terminal window. Now
  it also opens at claude.ai/code, called "Full Fat", where you can read and type, with tables as tables
  and approval questions as buttons. The Terminal window keeps it running. If your Claude Code is too old or
  isn't signed in with a Claude account, or your plan's admin has switched this off, the chat stays in
  the Terminal as before (after a refusal Full Fat says so and starts the chat again there). This is the new
  default for everyone, also if you set up Full Fat before and don't run setup again. To keep Claude chats in
  the Terminal, run `full-fat setup --open-in terminal`, or `full-fat launch --open-in terminal` for one chat.
- **Plots show in the browser.** Before, a plot link in a Claude chat on claude.ai/code said "Couldn't load
  this file", because JASP keeps plots outside the chat folder. Now Full Fat copies JASP's plots into the
  chat folder's `plots` folder while the chat runs, and the chat links to the copy, which opens when you
  click it. The copies stay, so plot links in earlier chats keep working, until `full-fat uninstall`.

### Fixes
- **Codex chats in the ChatGPT app start at high effort and without the app's extra tools.** Before, a chat
  in the app ran at the effort saved in your own Codex settings (often medium) and could use the app's tools
  for running code, reading any file, the computer, the browser and connected apps. Now the chat folder's
  settings start every Codex chat at high effort and switch those tools off.
- **Ctrl+C in a chat on Windows stops only what the chat is doing.** Before, Ctrl+C also stopped Full Fat
  while the chat kept running in the same window, and Full Fat's "Press any key" message appeared over the
  chat. Now Full Fat leaves Ctrl+C to the chat app and waits until the chat ends.
- **Setup and `full-fat doctor` notice a Codex too old for the chat folder.** Before, an older Codex could
  refuse the chat folder's settings and the ChatGPT chat failed to start with a message about its settings
  file. Now setup and doctor check that Codex can read them and, if not, tell you to update Codex and give the
  line to do it.
