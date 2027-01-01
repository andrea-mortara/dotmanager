#!/bin/sh
# install dotmanager on this machine: deps, build, PATH symlink, completions.
# Idempotent — safe to run again after pulling new versions.
set -e

HERE=$(cd "$(dirname "$0")" && pwd)

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

# 1. dependencies
command -v git >/dev/null 2>&1 || die "git missing: sudo pacman -S git"
if command -v blood >/dev/null 2>&1; then
    say "ok: blood found ($(blood --version 2>/dev/null | head -n1))"
else
    die "blood missing: install it from the AUR (paru -S blood-lang or yay -S blood-lang)"
fi

# 2. build
[ -f "$HERE/package.blood" ] || die "no package.blood in $HERE: run this from the dotmanager checkout"
say "building…"
( cd "$HERE" && blood build ) || die "blood build failed"
[ -x "$HERE/dotmanager" ] || die "build produced no binary"

# 3. PATH symlink — the symlink follows every rebuild, never copy the binary
mkdir -p "$HOME/.local/bin"
ln -sf "$HERE/dotmanager" "$HOME/.local/bin/dotmanager"
say "ok: symlinked ~/.local/bin/dotmanager -> $HERE/dotmanager"
case ":$PATH:" in
    *":$HOME/.local/bin:"*) say "ok: ~/.local/bin is already on PATH" ;;
    *) say "note: ~/.local/bin is not on PATH — add to ~/.zshrc or ~/.bashrc:"
       say "      export PATH=\"$HOME/.local/bin:\$PATH\"" ;;
esac

# 4. shell completions (bash and zsh), once each, marked so we never duplicate
MARK="# dotmanager completions"
for shell in bash zsh; do
    rc="$HOME/.${shell}rc"
    if command -v "$shell" >/dev/null 2>&1; then
        touch "$rc"
        if grep -qF "$MARK" "$rc" 2>/dev/null; then
            say "ok: $shell completions already installed"
        else
            printf '\n%s\n' "$MARK" >> "$rc"
            printf 'eval "$(dotmanager completion %s)"\n' "$shell" >> "$rc"
            say "ok: $shell completions added to $rc"
        fi
    fi
done

say "done — run: dotmanager"