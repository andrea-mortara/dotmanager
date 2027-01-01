# dotmanager

Two-way dotfiles sync for Arch Linux, written in [Blood](https://github.com/blood-lang)
(requires blood-lang 0.0.30) — push your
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
  `--status` skip the question. **Pull offer**: its mirror image when the remote moved ahead —
  `pull updates now? [y/N]`; `dotmanager pull` is the explicit alias of `--restore`.
- **Diff preview** (`--diff`): every file a sync would change, per source — added (`+`), modified
  (`~`), removed (`-`) — before anything is touched. Colored on a terminal, plain when piped.
- **Doctor** (`dotmanager doctor`): one honest line per dependency and piece of the setup — git, gh,
  blood, config, each source folder, the clone, origin reachability, sync state, the PATH symlink.
  Warnings never fail the run; exit code 1 only for hard failures.
- **Audit** (`dotmanager audit`): what stays local and what looks risky — every deny-hidden path by
  name, plus files whose content matches a known secret shape (private keys, OpenAI-style, GitHub,
  AWS, Slack, Google tokens). Matched content is never printed, only the file and the label.
- **Time travel** (`dotmanager log SOURCE`): the repo's commits for a source, newest first by date;
  pick one and restore any single file from it — the current copy is backed up first.
- **Completions** (`dotmanager completion bash|zsh`): tab-complete actions, flags and source names.
- **Failure notices**: a rejected push or a failed web job rings the desktop via `notify-send`
  when available, and your phone via ntfy when `notify_ntfy` is configured — best-effort, it
  never changes the outcome of the operation.
- **Web UI** (`dotmanager ui`, also `--ui-serve`): a server-rendered dashboard on your LAN
  (blood-web v4, no hand-written JavaScript): the three automatic facts, one row per source with
  its state badge, the JSON API (`/api/state`, `/api/diff`), sync and pull behind a confirmation
  page with a per-file preview, and both running as queued jobs with a **continuous progress bar**
  (marching stripes, one source per self-refreshing page, live log tail). Sources are added and
  removed from the browser too. Job URLs are capability tokens, cross-site form posts are refused,
  and the listener binds every interface so a phone on the LAN can open the printed URL.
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
./install.sh              # builds, links ~/.local/bin, installs completions
dotmanager                # first run: the wizard
```

`install.sh` is idempotent — run it again after pulling new versions. It checks the dependencies,
builds, symlinks `~/.local/bin/dotmanager` at the checkout (so rebuilds are picked up automatically),
and appends the completion lines to `~/.bashrc` and `~/.zshrc` once each.

## Put it on your PATH

`./install.sh` does all of this (symlink included) — the manual steps below are if you prefer to do
it yourself. To run `dotmanager` from any terminal, symlink the built binary into `~/.local/bin`:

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
dotmanager [update|pull|undo|ui|log SOURCE|doctor|completion SHELL] [--status|--sync|--restore|--delete] [options]

Actions (without one, dotmanager prints the status table and stops):
  --status            show the status table only
  --sync              push local folders to the repo
  --restore           pull the repo back over the local folders (with backups)
  --delete            remove sources from the repo (asks before each)
  --setup             re-run the first-run wizard with the saved config
  update              update this checkout from its public repo and rebuild
  pull                alias of --restore
  undo                revert the last sync commit and push the revert
  ui                  open the web ui in a browser and keep serving from
                      this terminal (the printed URL is the fallback link)
  log SOURCE          list the repo's commits for SOURCE, newest first, and
                      restore any file from any of them
  doctor              report the environment (git, gh, blood, config, repo)
  completion SHELL    print a bash or zsh completion script

Options:
  --dry-run           plan only; change nothing
  --diff              per-file added/modified/removed preview
  --audit             deny-hidden paths and potential secrets, before pushing
  --yes, -y           confirm every prompt (required for actions with --non-interactive)
  --quiet, -q         no spinner animation
  --verbose, -v       list every denied path instead of a one-line summary
  --non-interactive   never prompt (prompts become errors unless --yes)
  --source NAME=PATH  add a source (repeatable; wins over the config)
  --origin URL_OR_PATH push to this origin instead of creating one (a local
                      bare repo works, which is how the tests run without GitHub)
  -h, --help          this text
  --version           version and exit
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
# ntfy topic for phone pushes on failed pushes; empty = off
notify_ntfy: ""
# port for the web ui (an ephemeral one when taken; always printed at start)
ui_port: 47831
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
blood test                        # 43 unit tests
python3 tools/smoke.py             # 12-phase integration test, no GitHub needed
python3 tools/https_smoke.py       # https auth chain test (local 401 server)
python3 tools/features_smoke.py    # doctor/audit/diff/pull/log/completion test
python3 tools/render_screenshots.py  # re-render docs/screenshots/*.png
python3 tools/update_smoke.py        # `dotmanager update` self-test, no GitHub needed
python3 tools/ui_smoke.py            # web ui server + job flow test, no browser needed
```

The smoke tests drive the real binary against `git init --bare` origins in temporary HOMEs — your
GitHub account is never touched.