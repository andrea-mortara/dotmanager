# dotmanager

Two-way dotfiles sync for Arch Linux, written in [Blood](https://github.com/blood-lang) — push your
selected config folders to a **private** GitHub repository and restore them on a fresh machine in one
flow. No daemon, no database: a folder, a git repo and a manifest.

![first-run wizard](docs/screenshots/wizard.png)

![status table](docs/screenshots/status.png)

## What it does

- **First run** opens a full-screen checklist in a fixed truecolor palette (pvetop's visual language):
  detected default sources, Space to toggle, Enter for an "add more sources" loop, then the config is
  saved and — if the repo already has content — a "restore all now" offer lets a fresh machine rebuild
  itself immediately. Non-TTY runs degrade to numbered prompts.
- **Sync** copies each enabled folder into `<repo>/<name>/` (content replace, so local deletions
  propagate), applies the deny list, writes `manifest.json` (per-source sha256 fingerprints), commits
  and pushes with a braille spinner. On a terminal the copy runs behind a live progress bar
  (`[####░░] 512/2050 files · qwen-code`) so a long push never feels stuck; `--quiet` hides it.
- **Restore** moves the current local folder to a timestamped backup, copies the repo version back,
  prunes old backups. Local data is never destroyed without a backup.
- **Status** on every run shows `source | local | pushed | state` with direction awareness:
  `up-to-date`, `local newer (push)`, `remote newer (pull)`, `both changed`, `new (push)`.
- **Push offer**: a plain run ends by asking `push updates now? [y/N]` whenever something is
  waiting — `--sync` stays for scripted use, `--yes` answers for you, `--non-interactive` and
  `--status` skip the question.
- **Delete** removes a source from the repo (`git rm -r` + manifest update + commit + push), never
  touches the local folder.

![sync run](docs/screenshots/sync.png)

## Quickstart on a fresh Arch PC

```sh
sudo pacman -S git
# blood-lang from the AUR (or your preferred install method)
paru -S blood-lang        # or: yay -S blood-lang
git clone https://github.com/andrea-mortara/dotmanager.git
cd dotmanager
blood build               # produces ./dotmanager
./dotmanager              # first run: the wizard
```

## Put it on your PATH

To run `dotmanager` from any terminal, symlink the built binary into `~/.local/bin`:

```sh
mkdir -p ~/.local/bin
ln -s "$PWD/dotmanager" ~/.local/bin/dotmanager
```

`~/.local/bin` is already on `PATH` on a standard Arch setup; if yours is not, add this to your
shell rc (`~/.zshrc` / `~/.bashrc`):

```sh
export PATH="$HOME/.local/bin:$PATH"
```

The symlink follows every `blood build`, so rebuilds are picked up automatically — do not copy the
binary into `~/.local/bin`, the copy would go stale.

Rebuilding from your own repo afterwards: point `dotmanager` at it (the wizard's "restore all now"
offer does it in one flow), or run `dotmanager --restore --yes`.

## Updating dotmanager itself

`dotmanager update` fast-forwards the checkout the running binary lives in (resolved through
`/proc/self/exe`, so the `~/.local/bin` symlink needs no special handling) from its public repo,
then runs `blood build` there. It refuses a dirty working tree (your changes are never stashed or
overwritten), reports a diverged history instead of rewriting it, and tells you when it is already
up to date. Since the symlink follows the rebuilt binary, no reinstall is needed.

## Usage

```
dotmanager [--status|--sync|--restore|--delete] [options]

  --status            show the status table only
  --sync              push local folders to the repo
  --restore           pull the repo back over the local folders (with backups)
  --delete            remove sources from the repo (asks before each)
  --setup             re-run the first-run wizard with the saved config
  update              update this checkout from its public repo and rebuild
  --dry-run           plan only; change nothing
  --yes, -y           confirm every prompt
  --quiet, -q         no spinner animation
  --verbose, -v       list every denied path instead of a one-line summary
  --non-interactive   never prompt (prompts become errors unless --yes)
  --source NAME=PATH  add a source (repeatable; wins over the config)
  --origin URL_OR_PATH push to this origin instead of creating one
                      (a local bare repo works — that is how the tests run
                      without GitHub)
```

## Configuration

`~/.config/dotmanager/config.yml` (mode 600), flat `key: value` (`key = value` also accepted),
hand-editable:

```yaml
# repo name created by `gh repo create` in gh mode (default: dotmanager-dotfiles)
repo: "dotmanager-dotfiles"
# auth backend: "gh" (default, uses gh's credentials) or "https" (token)
auth_mode: "gh"
# push destination when you do not want gh to own it
origin: "https://github.com/you/dotmanager-dotfiles.git"
user: "you"              # used to build the origin URL in https mode
# enabled sources, repeated, name=path; ~ and relative paths expand to $HOME
source: "kitty=~/.config/kitty"
source: "neovim=~/.config/nvim"
# extra deny patterns on top of the built-in list
exclude: "*.bak"
# allow-list overrides: a denied pattern may be re-allowed by path
allow: "notes/token-notes.md"
# how many restore backups to keep (default 5)
keep_backups: 5
# https token; read from DOTMANAGER_TOKEN first
token: ""
```

Default deny list (never synced): `.env`, `*.pem`, `*.key`, `*token*`, `*secret*`, `credentials*`,
`id_*`, `.netrc`, `.git`. Skipped files are listed **by path**, never by content.

Files of 100 MB and above never travel: GitHub rejects such pushes (GH001), so dotmanager keeps
them local and names them in the run output (`skipped (over the remote's 100 MB limit, kept local):
path (106 MB)`) instead of dying mid-push.

Detected default catalog: mangowm, noctalia, neovim, zathura, btop, cava, qwen-code, fastfetch,
kb-pywal, keyb, kitty, pvetop, second-brain, yazi — only existing folders are offered.

## Auth

- `auth_mode: gh` (default): uses `gh auth login` credentials; the repo is created private on first
  push when absent.
- `auth_mode: https`: the token comes from `DOTMANAGER_TOKEN` or the config key and is handed to git
  through an askpass helper in `~/.local/share/dotmanager` (mode 700, token file mode 600). The token
  is never printed, logged, written into the repo or passed on a command line.

## Safety rules

- A rejected push is reported, never retried with force; diverged histories are reported, never
  rewritten.
- Commits are authored by your git identity (local or global config); where there is none, gh mode
  borrows your GitHub identity and everything else falls back to a neutral `dotmanager` author —
  a machine without a global identity still pushes.
- Copy or restore failures abort before any commit, so repo and local stay intact.
- Symlinks inside a source folder never travel as links: a link to a regular
  file is followed (its content syncs as an ordinary file), links to
  directories and broken links are skipped — they carry no content of their
  own and the walk never enters links.
- Restore always backs up first (`~/.local/share/dotmanager/backups/<name>-<timestamp>/`), keeping
  `keep_backups` newest.
- No writes outside `$HOME` and `~/.local/share/dotmanager`.

## External tools

Only `git` and `gh`, checked at startup with an install hint (`sudo pacman -S git gh`).

## Development

```sh
blood check                        # lint + typecheck
blood test                        # 42 unit tests
python3 tools/smoke.py             # 12-phase integration test, no GitHub needed
python3 tools/https_smoke.py       # https auth chain test (local 401 server)
python3 tools/render_screenshots.py  # re-render docs/screenshots/*.png
python3 tools/update_smoke.py        # `dotmanager update` self-test, no GitHub needed
```

The smoke tests drive the real binary against `git init --bare` origins in temporary HOMEs — your
GitHub account is never touched.