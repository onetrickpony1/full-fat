#!/bin/sh
# Full Fat installer for macOS and Linux. No admin rights needed.
#
#   curl -LsSf https://raw.githubusercontent.com/onetrickpony1/full-fat/main/install.sh | sh
#   (no curl, e.g. Debian: wget -qO- https://raw.githubusercontent.com/onetrickpony1/full-fat/main/install.sh | sh)
#
# What it does:
#   1. installs uv (https://docs.astral.sh/uv/) if missing: it manages Python for Full Fat, and
#      the chat apps use it to start JASP's connector (jasp-mcp)
#   2. installs Full Fat in its own isolated environment, with its own Python if needed
#   3. starts the guided setup (it asks a few plain questions)
# Run it again to update. Uninstall: full-fat uninstall, then uv tool uninstall full-fat
set -eu

SOURCE="${FULL_FAT_SOURCE:-full-fat @ https://github.com/onetrickpony1/full-fat/archive/refs/heads/main.zip}"
PYTHON="${FULL_FAT_PYTHON:-3.12}"

say() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nFull Fat installer: %s\n' "$*" >&2; exit 1; }

say "Installing Full Fat"

# 1. uv
# Where uv's own installer puts uv, in its order: UV_INSTALL_DIR, CARGO_DIST_FORCE_INSTALL_DIR,
# UV_UNMANAGED_INSTALL (each as given, or its bin folder when it is Cargo's home), then XDG_BIN_HOME,
# XDG_DATA_HOME/../bin and ~/.local/bin; ~/.cargo/bin for older uv installers
find_uv() {
    for c in "${UV_INSTALL_DIR:-}" "${CARGO_DIST_FORCE_INSTALL_DIR:-}" "${UV_UNMANAGED_INSTALL:-}"; do
        [ -n "$c" ] || continue
        [ -x "$c/uv" ] && printf '%s\n' "$c/uv" && return 0
        [ -x "$c/bin/uv" ] && printf '%s\n' "$c/bin/uv" && return 0
    done
    for c in ${XDG_BIN_HOME:+"$XDG_BIN_HOME/uv"} ${XDG_DATA_HOME:+"$XDG_DATA_HOME/../bin/uv"} \
             "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        [ -x "$c" ] && printf '%s\n' "$c" && return 0
    done
    return 1
}
if command -v uv >/dev/null 2>&1; then
    UV="$(command -v uv)"
elif UV="$(find_uv)"; then
    :
else
    say "Installing uv (a Python manager, from astral.sh)"
    # Download first, then run: in "curl | sh" a failed download goes unnoticed (sh just gets no script)
    if command -v curl >/dev/null 2>&1; then
        uv_script="$(curl -LsSf https://astral.sh/uv/install.sh)" || fail "could not download uv (are you online?)"
    elif command -v wget >/dev/null 2>&1; then
        uv_script="$(wget -qO- https://astral.sh/uv/install.sh)" || fail "could not download uv (are you online?)"
    else
        fail "needs curl or wget to download uv"
    fi
    [ -n "$uv_script" ] || fail "could not download uv (are you online?)"
    printf '%s\n' "$uv_script" | sh || fail "could not install uv (see above)"
    UV="$(find_uv)" || fail "uv was installed but can't be found; open a new terminal and run this again"
fi

# 2. Full Fat (+ Python if needed)
say "Installing Full Fat (Python $PYTHON is downloaded if needed)"
"$UV" tool install --force --python "$PYTHON" "$SOURCE" || fail "installing Full Fat failed (see above)"
"$UV" tool update-shell >/dev/null 2>&1 || true
BIN="$("$UV" tool dir --bin)" || fail "uv could not say where it installed Full Fat (see above)"
FF="$BIN/full-fat"
[ -x "$FF" ] || fail "Full Fat was installed but $FF is missing"
say "Installed: $("$FF" --version)"

# 3. guided setup
say "Setting up"
status=0
if [ -n "${FULL_FAT_SETUP_ARGS:-}" ]; then
    # shellcheck disable=SC2086  # word splitting wanted (CI passes several options)
    "$FF" setup $FULL_FAT_SETUP_ARGS || status=$?
elif ( : < /dev/tty ) 2>/dev/null; then
    "$FF" setup < /dev/tty || status=$?
else
    "$FF" setup --yes || status=$?
fi
if [ "$status" -ne 0 ]; then
    printf '\nSetup stopped before the end. Run the same install line again any time to carry on.\n'
    exit "$status"
fi
