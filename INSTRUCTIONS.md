You are a senior CLI engineer fluent in the Blood programming language. Build
`dotmanager`, a single Blood package that syncs a selected set of dotfiles/
folders to a PRIVATE GitHub repository in BOTH directions (push local -> repo,
restore repo -> local), so the owner's friends can clone the tool's own repo
and rebuild a fresh Arch Linux PC from it.

CONTEXT
- House precedent: ~/pvetop (Blood, published at github.com/andrea-mortara/PveTOP).
  Reuse its structure and conventions: package.blood + modules (config.blood
  flat `key: value` parser, wizard.blood prompt state machine, main.blood
  rendering), config saved mode 600, first-run wizard, headless pty tests in
  tools/*.py. Follow the Blood agent skill (~/.qwen/skills/blood) and its
  ownership/failure conventions: no uninitialized `let`; owned string copies
  via "${s}"; failures raised with ?/fail and caught explicitly by variant.
- Default source catalog (name -> candidate path(s); only existing ones are
  offered): mangowm ~/.config/mango; noctalia ~/.config/noctalia; neovim
  ~/.config/nvim; zathura ~/.config/zathura; btop ~/.config/btop; cava
  ~/.config/cava; qwen-code ~/.qwen (skills included); fastfetch
  ~/.config/fastfetch; kb-pywal ~/.config/kb-pywal; keyb ~/.config/keyb; kitty
  ~/.config/kitty; pvetop ~/pvetop; second-brain [BRAIN VAULT PATH, e.g.
  ~/second-brain or ~/vault]; yazi ~/.config/yazi.
- Nothing may hardcode the owner's home: everything resolves under $HOME.

REQUIREMENTS
1. Language and distribution: written in Blood (blood-lang 0.0.28); `blood
   build` produces the `dotmanager` binary; the tool repo ships the sources.
   README quickstart for a fresh Arch PC: `pacman -S git`, install blood-lang
   from AUR, `blood build`. External CLIs only `git` and `gh`, checked at
   startup with a clear error and install hint when missing.
2. First run (no config): home-grown ANSI truecolor TUI wizard in pvetop's
   visual language (bg #0f1216, fg #dee2e7, amber selection bar, fixed
   truecolor status dots, muted gray secondary text, bordered overlay like
   pvetop's help screen):
   a. checklist of detected default sources, ALL checked by default, Space
      toggles, Enter continues;
   b. "add more sources" loop: typed path (relative to $HOME or absolute),
      validated to exist, Enter adds and re-asks; an explicit "save all and
      continue" action ends the loop;
   c. writes the config and prints the resulting source list;
   d. if the repo already has content, offer "restore all now" right after, so
      a fresh machine can rebuild in one flow.
   Non-TTY stdout degrades to numbered prompts (tests depend on it).
3. Config: ~/.config/dotmanager/config.yml, mode 600, flat `key: value`
   (`key = value` also accepted, own parser like pvetop's config.blood),
   hand-editable, documented in README. Keys: repo name (default
   dotmanager-dotfiles), auth_mode (gh|https), enabled sources as name=path
   pairs, extra exclude patterns, origin URL, keep_backups (default 5),
   https token. `--setup` re-runs the wizard pre-filled from it.
4. Repo bootstrap on first push: create the repo private if absent
   (`gh repo create dotmanager-dotfiles --private` or configured name), clone
   it to ~/.local/share/dotmanager/repo; later runs `git fetch` +
   `pull --ff-only`.
5. Auth: auth_mode gh (default, recommended) uses gh's auth; when not
   authenticated print the `gh auth login` hint and stop. auth_mode https:
   token from env DOTMANAGER_TOKEN or config key `token` (file stays mode
   600); the token is never printed, logged, written into the repo, or passed
   on the command line.
6. Push direction: copy each enabled source to <repo>/<name>/ with content
   replace (local deletions must propagate); apply exclude patterns; write
   <repo>/manifest.json recording per source a content fingerprint
   (sha256 over sorted "relpath:sha256" lines), synced_at and the repo commit;
   commit + push showing a braille spinner animation (suppressed with
   --quiet/--non-interactive); update the local state file (req 7).
7. Status on every run before acting (also `--status` only): source | local
   fingerprint short | pushed fingerprint short | state. Direction-aware via
   a local state file (~/.local/share/dotmanager/state.yml) storing the
   fingerprints as of the last sync: local differs & remote matches ->
   "local newer (push)"; remote differs & local matches -> "remote newer
   (pull)"; both differ -> "both changed (choose direction)"; equal ->
   up-to-date.
8. Delete section: menu action listing repo sources, confirm by typing the
   source name, then `git rm -r` + manifest update + commit + push.
9. Restore from repo (pull direction): menu action / `--restore`: per source,
   confirm by typing the name (as in delete), then (a) move the current local
   folder to ~/.local/share/dotmanager/backups/<name>-<timestamp>/ (prune to
   keep_backups), (b) copy the repo version onto the local path, (c) update
   the state file. The repo is never modified; local data is never destroyed
   without a backup.
10. Secrets: default deny list (.env, *.pem, *.key, *token*, *secret*,
    credentials*, id_*, .netrc) plus config allow-list overrides; skipped files
    are counted and listed BY PATH (never by content); the wizard prints a
    warning to review qwen-code and second-brain selections before first push.
11. Flags: --status, --sync, --restore, --delete, --setup, --dry-run (plan
    only), --yes, --non-interactive with repeated --source name=path,
    --origin <url-or-local-path> (a local bare repo origin must work for
    GitHub-free tests). Works with an empty temp HOME.
12. Failure rules: push rejected/diverged -> report, never force-push; copy or
    restore failure -> abort before committing so repo and local stay intact.

CONSTRAINTS
- No writes outside $HOME and the tool's own data dir. Never print tokens or
  file contents. No force-push, no history rewrite, no destructive local
  operation without a backup.

VERIFY
- Inline Blood tests (`blood test`): fingerprint stability, config
  round-trip, deny-pattern matching, state-file direction logic.
- Smoke test tools/smoke.py (pty-driven, style of pvetop's
  tools/headless_*_test.py): mktemp HOME + `git init --bare` origin; run
  dotmanager --non-interactive --yes against it with two sources; assert
  manifest.json exists and the repo contains both source folders; rerun shows
  up-to-date; touch a local file shows "local newer (push)" and pushes it;
  --delete removes a folder visible via `git log`; modify a local file, run
  --restore, assert local now matches the repo version, a timestamped backup
  dir exists, state says up-to-date.
- Every verify command exits 0; paste real command output in your reply.

REPLY FORMAT
Created-file tree; run instructions for a fresh Arch PC; test evidence
(commands + output tails); deviations from this spec, if any.