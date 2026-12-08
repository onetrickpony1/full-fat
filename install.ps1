# Full Fat installer for Windows. No admin rights needed.
#
#   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/onetrickpony1/full-fat/main/install.ps1 | iex"
#
# What it does:
#   1. installs uv (https://docs.astral.sh/uv/) if missing: it manages Python for Full Fat, and
#      the chat apps use it to start JASP's connector (jasp-mcp)
#   2. installs Full Fat in its own isolated environment, with its own Python if needed
#   3. starts the guided setup (it asks a few plain questions)
# Run it again to update. Uninstall: full-fat uninstall, then uv tool uninstall full-fat

# Everything runs inside "& { }": with "irm ... | iex" the script runs in the user's own PowerShell session,
# and the block keeps its variables, functions and $ErrorActionPreference out of that session.
& {
    # "Continue": Windows PowerShell turns harmless messages from programs into errors under "Stop";
    # every step checks $LASTEXITCODE instead
    $ErrorActionPreference = "Continue"
    $Source = if ($env:FULL_FAT_SOURCE) { $env:FULL_FAT_SOURCE } else { "full-fat @ https://github.com/onetrickpony1/full-fat/archive/refs/heads/main.zip" }
    $Python = if ($env:FULL_FAT_PYTHON) { $env:FULL_FAT_PYTHON } else { "3.12" }

    function Say($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
    # throw, not exit: when run with "irm ... | iex", exit would close the user's PowerShell window
    function Fail($msg) { Write-Host "`nFull Fat installer: $msg" -ForegroundColor Red; throw "Full Fat was not installed" }

    # Where uv's own installer puts uv.exe, in its order: UV_INSTALL_DIR, CARGO_DIST_FORCE_INSTALL_DIR,
    # UV_UNMANAGED_INSTALL (each as given, or its bin folder when it is Cargo's home), then XDG_BIN_HOME,
    # XDG_DATA_HOME\..\bin and %USERPROFILE%\.local\bin
    function UvCandidates {
        foreach ($d in $env:UV_INSTALL_DIR, $env:CARGO_DIST_FORCE_INSTALL_DIR, $env:UV_UNMANAGED_INSTALL) {
            if ($d) { Join-Path $d "uv.exe"; Join-Path $d "bin\uv.exe" }
        }
        if ($env:XDG_BIN_HOME) { Join-Path $env:XDG_BIN_HOME "uv.exe" }
        if ($env:XDG_DATA_HOME) { Join-Path $env:XDG_DATA_HOME "..\bin\uv.exe" }
        Join-Path $env:USERPROFILE ".local\bin\uv.exe"
    }
    function FindUv { UvCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1 }

    Say "Installing Full Fat"

    # 1. uv
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) { $UV = $uv.Source }
    else {
        $UV = FindUv
        if (-not $UV) {
            Say "Installing uv (a Python manager, from astral.sh)"
            # In its own PowerShell, as astral.sh shows: uv's installer ends with "exit 1" when it fails, which
            # would close the user's window here
            $shell = (Get-Process -Id $PID).Path
            & $shell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
            if ($LASTEXITCODE -ne 0) { Fail "could not install uv (see above)" }
            $UV = FindUv
            if (-not $UV) { Fail "uv was installed but can't be found; open a new window and run this again" }
        }
    }

    # 2. Full Fat (+ Python if needed)
    Say "Installing Full Fat (Python $Python is downloaded if needed)"
    & $UV tool install --force --python $Python $Source
    if ($LASTEXITCODE -ne 0) { Fail "installing Full Fat failed (see above)" }
    # Best effort, like install.sh: Full Fat is started by its full path below, and its icon does not need PATH
    try { & $UV tool update-shell 2>&1 | Out-Null } catch { }
    $Bin = & $UV tool dir --bin
    if ($LASTEXITCODE -ne 0 -or -not $Bin) { Fail "uv could not say where it installed Full Fat (see above)" }
    $FF = Join-Path ([string]$Bin).Trim() "full-fat.exe"
    if (-not (Test-Path -LiteralPath $FF)) { Fail "Full Fat was installed but $FF is missing" }
    $version = & $FF --version
    if ($LASTEXITCODE -ne 0) { Fail "Full Fat was installed but does not start (see above)" }
    Say "Installed: $version"

    # 3. guided setup
    Say "Setting up"
    if ($env:FULL_FAT_SETUP_ARGS) {
        & $FF setup @($env:FULL_FAT_SETUP_ARGS -split " " | Where-Object { $_ })
    } else {
        & $FF setup
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "`nSetup stopped before the end. Run the same install line again any time to carry on."
        if ($env:CI) { exit $LASTEXITCODE }
    }
}
