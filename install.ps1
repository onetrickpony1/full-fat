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

    # A path from a folder in a variable. Not Join-Path: it fails on a drive that isn't there (an unmapped
    # network drive), and a bad folder here should only mean "not found"
    function PathIn($dir, $name) {
        if (-not $dir) { return }
        try { [IO.Path]::Combine($dir, $name) } catch { }
    }
    # Where uv's own installer puts uv.exe, in its order: UV_INSTALL_DIR, CARGO_DIST_FORCE_INSTALL_DIR,
    # UV_UNMANAGED_INSTALL (each as given, or its bin folder when it is Cargo's home), then XDG_BIN_HOME,
    # XDG_DATA_HOME\..\bin and %USERPROFILE%\.local\bin
    function UvCandidates {
        foreach ($d in $env:UV_INSTALL_DIR, $env:CARGO_DIST_FORCE_INSTALL_DIR, $env:UV_UNMANAGED_INSTALL) {
            PathIn $d "uv.exe"; PathIn $d "bin\uv.exe"
        }
        PathIn $env:XDG_BIN_HOME "uv.exe"
        PathIn $env:XDG_DATA_HOME "..\bin\uv.exe"
        PathIn $env:USERPROFILE ".local\bin\uv.exe"
    }
    function FindUv {
        UvCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf -ErrorAction SilentlyContinue) } |
            Select-Object -First 1
    }

    # uv writes UTF-8; PowerShell reads a program's output in the console's code page, which garbles a folder
    # whose name has accented letters. So read it as UTF-8 (the ISE has no console to set, hence the try)
    function UvText {
        $oldEncoding = $null
        try { $oldEncoding = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
        try { & $UV @args }
        finally { if ($oldEncoding) { try { [Console]::OutputEncoding = $oldEncoding } catch { } } }
    }
    # Is Full Fat open in a window (a chat running there)? Then its full-fat.exe and its Python are in use, and
    # Windows can't replace a program while it runs, so uv would stop with "Access is denied"
    function FullFatRunning {
        $tools = UvText tool dir
        if ($LASTEXITCODE -ne 0 -or -not $tools) { return $false }
        $bins = UvText tool dir --bin
        if ($LASTEXITCODE -ne 0 -or -not $bins) { return $false }
        $exe = PathIn ([string]$bins).Trim() "full-fat.exe"
        $toolEnv = PathIn ([string]$tools).Trim() "full-fat\"
        $open = Get-Process -ErrorAction SilentlyContinue | Where-Object {
            $path = $null
            try { $path = $_.Path } catch { }
            $path -and (($exe -and $path -eq $exe) -or
                ($toolEnv -and $path.StartsWith($toolEnv, [StringComparison]::OrdinalIgnoreCase)))
        }
        [bool]$open
    }

    Say "Installing Full Fat"

    # 1. uv
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) { $UV = $uv.Source }
    else {
        $UV = FindUv
        if (-not $UV) {
            Say "Installing uv (a Python manager, from astral.sh)"
            # In its own PowerShell, as astral.sh shows: uv's installer ends with "exit 1" when it fails, which
            # would close the user's window here. The same PowerShell as this one, from its own folder (the
            # running program can be the ISE, which takes no -Command)
            $exe = if ($PSVersionTable.PSEdition -eq "Core") { "pwsh.exe" } else { "powershell.exe" }
            $shell = [IO.Path]::Combine($PSHOME, $exe)
            & $shell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
            if ($LASTEXITCODE -ne 0) { Fail "could not install uv (see above)" }
            $UV = FindUv
            if (-not $UV) { Fail "uv was installed but can't be found; open a new window and run this again" }
        }
    }

    # 2. Full Fat (+ Python if needed)
    if (FullFatRunning) {
        Fail "Full Fat is still open in another window (perhaps a chat). Close that window, then run this again."
    }
    Say "Installing Full Fat (Python $Python is downloaded if needed)"
    & $UV tool install --force --python $Python $Source
    if ($LASTEXITCODE -ne 0) {
        Fail "installing Full Fat failed (see above). If Full Fat is open in another window, close it and run this again."
    }
    # Best effort, like install.sh: Full Fat is started by its full path below, and its icon does not need PATH
    try { & $UV tool update-shell 2>&1 | Out-Null } catch { }
    $Bin = UvText tool dir --bin
    if ($LASTEXITCODE -ne 0 -or -not $Bin) { Fail "uv could not say where it installed Full Fat (see above)" }
    $FF = [IO.Path]::Combine(([string]$Bin).Trim(), "full-fat.exe")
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
        # throw, not exit, for the same reason as Fail (CI may be set on a user's computer too)
        if ($env:CI) { throw "Full Fat setup exited with $LASTEXITCODE" }
    }
}
