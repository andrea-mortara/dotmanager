"""Smoke test for dotmanager — drives the real binary, no GitHub needed.

Every phase runs against a temporary HOME and a `git init --bare` origin, so
the whole lifecycle is testable offline: first sync (manifest + deny list),
dry run, up-to-date rerun, local change pushed, restore with backups, delete
visible in git log, the numbered first-run wizard (piped stdin) and the
full-screen wizard (pty, keys driven).

Usage: python3 tools/smoke.py
Exits 0 when every check passes.
"""
import fcntl
import json
import os
import pty
import select
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BIN = os.path.abspath(os.path.join(ROOT, "dotmanager"))
DATA = ".local/share/dotmanager"


def run(home, args, stdin_data=None, timeout=60):
    """Run dotmanager with HOME=home; returns (exit_code, stdout+stderr)."""
    env = dict(os.environ)
    env["HOME"] = home
    proc = subprocess.run(
        [BIN] + args,
        env=env,
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout + proc.stderr


def git_bare(bare, *args):
    """Run git against the bare repo; returns stdout (stderr merged)."""
    proc = subprocess.run(
        ["git", "--git-dir=" + bare] + list(args),
        capture_output=True,
        text=True,
        timeout=30,
    )
    return (proc.stdout + proc.stderr).strip()


def bare_tree(bare):
    """All paths at the tip of the first branch of the bare repo."""
    refs = git_bare(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    if refs == "":
        return []
    branch = refs.split("\n")[0]
    out = git_bare(bare, "ls-tree", "-r", "--name-only", branch)
    return sorted(out.split("\n")) if out else []


def bare_count(bare):
    refs = git_bare(bare, "rev-list", "--count", "--all")
    return int(refs) if refs.isdigit() else -1


def make_home(prefix, with_sources=True):
    """A temp HOME with git identity, a bare origin and two source folders."""
    root = tempfile.mkdtemp(prefix=prefix)
    home = os.path.join(root, "home")
    os.makedirs(os.path.join(home, ".config"))
    with open(os.path.join(home, ".gitconfig"), "w") as f:
        f.write("[user]\n\tname = smoke\n\temail = smoke@localhost\n")
    bare = os.path.join(root, "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", bare], check=True, timeout=30)
    alpha = os.path.join(home, ".config", "alpha")
    beta = os.path.join(home, ".config", "beta")
    os.makedirs(alpha)
    os.makedirs(beta)
    with open(os.path.join(alpha, "settings.txt"), "w") as f:
        f.write("alpha file\n")
    with open(os.path.join(beta, "kitty.conf"), "w") as f:
        f.write("beta file\n")
    # A secret that must never travel: the deny list has to catch it.
    with open(os.path.join(alpha, ".env"), "w") as f:
        f.write("SECRET=do-not-sync\n")
    # Symlinks: a link to a directory and a broken link must be skipped,
    # never fail the scan (the owner's ~/.qwen holds both).
    os.symlink("../beta", os.path.join(alpha, "linkdir"))
    os.symlink("nowhere", os.path.join(alpha, "broken-link"))
    # A link to a regular file syncs its content as an ordinary file.
    os.symlink("settings.txt", os.path.join(alpha, "filelink"))
    if not with_sources:
        pass
    return root, home, bare, alpha, beta


def read_file(path):
    with open(path) as f:
        return f.read()


def main():
    if not os.path.exists(BIN):
        print("SKIP: build the binary first (blood build)")
        return 0
    checks = {}
    cleanup = []

    # ------------------------------------------------------------------
    # Phases 1-7: the sync lifecycle against a bare origin.
    # ------------------------------------------------------------------
    root, home, bare, alpha, beta = make_home("dm-smoke-")
    cleanup.append(root)
    sync_args = ["--sync", "--non-interactive", "--yes",
                 "--source", "alpha=" + alpha, "--source", "beta=" + beta,
                 "--origin", bare]

    # Phase 1: first sync pushes both sources, skips .env, writes manifest.
    code, text = run(home, sync_args)
    checks["first sync exits 0"] = code == 0
    tree = bare_tree(bare)
    checks["repo has alpha/settings.txt"] = "alpha/settings.txt" in tree
    checks["repo has beta/kitty.conf"] = "beta/kitty.conf" in tree
    checks["repo has manifest.json"] = "manifest.json" in tree
    checks[".env never reached the repo"] = not any(p.endswith(".env") for p in tree)
    checks["symlinks stay out of the repo"] = not any("linkdir" in p or "broken-link" in p for p in tree)
    checks["file link synced as ordinary file"] = "alpha/filelink" in tree
    if "alpha/filelink" in tree:
        refs = git_bare(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").split("\n")[0]
        link_content = git_bare(bare, "show", "refs/heads/" + refs + ":alpha/filelink")
        checks["file link holds the target content"] = link_content.strip() == "alpha file"
    checks["normal run summarizes skips"] = "deny-listed paths (--verbose to list)" in text
    checks["normal run hides skipped files"] = "skipped (deny list):" not in text
    manifest_path = os.path.join(home, DATA, "repo", "manifest.json")
    ok_manifest = False
    if os.path.exists(manifest_path):
        try:
            man = json.loads(read_file(manifest_path))
            ok_manifest = man["version"] == 1 and "alpha" in man["sources"] and "beta" in man["sources"]
        except Exception:
            ok_manifest = False
    checks["manifest.json parses with both sources"] = ok_manifest
    checks["state.yml was written"] = os.path.exists(os.path.join(home, DATA, "state.yml"))
    commits_after_first = bare_count(bare)

    # Phase 2: a dry run changes nothing.
    code, text = run(home, sync_args[:1] + ["--dry-run"] + sync_args[1:])
    checks["dry run exits 0"] = code == 0
    checks["dry run commits nothing"] = bare_count(bare) == commits_after_first
    checks["dry run says so"] = "nothing committed" in text

    # Phase 3: an unchanged rerun is up-to-date and adds no commit.
    code, text = run(home, sync_args)
    checks["rerun exits 0"] = code == 0
    checks["rerun shows up-to-date"] = text.count("up-to-date") >= 2
    checks["rerun commits nothing"] = bare_count(bare) == commits_after_first
    checks["rerun says nothing to commit"] = "nothing to commit" in text

    # Phase 4: a local change shows "local newer (push)" and lands in the repo.
    with open(os.path.join(alpha, "settings.txt"), "a") as f:
        f.write("changed line\n")
    with open(os.path.join(alpha, "new.txt"), "w") as f:
        f.write("new file\n")
    code, text = run(home, ["--verbose"] + sync_args)
    checks["change run exits 0"] = code == 0
    checks["status shows local newer (push)"] = "local newer (push)" in text
    checks["verbose lists denied files"] = "skipped (deny list): .env" in text
    checks["change run committed"] = bare_count(bare) == commits_after_first + 1
    tree = bare_tree(bare)
    checks["new file reached the repo"] = "alpha/new.txt" in tree
    refs = git_bare(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").split("\n")[0]
    pushed_content = git_bare(bare, "show", "refs/heads/" + refs + ":alpha/settings.txt")
    checks["changed content reached the repo"] = "changed line" in pushed_content

    # Phase 5: restore rebuilds local from the repo, keeping a backup.
    with open(os.path.join(beta, "kitty.conf"), "w") as f:
        f.write("locally modified, diverged from the repo\n")
    code, text = run(home, ["--restore", "--yes",
                            "--source", "alpha=" + alpha, "--source", "beta=" + beta,
                            "--origin", bare])
    checks["restore exits 0"] = code == 0
    checks["restore says restored"] = "restored beta" in text and "restored alpha" in text
    local_beta = read_file(os.path.join(beta, "kitty.conf"))
    checks["local beta matches the repo version"] = local_beta == "beta file\n"
    backups = os.path.join(home, DATA, "backups")
    backup_names = os.listdir(backups) if os.path.isdir(backups) else []
    checks["timestamped backup of beta exists"] = any(n.startswith("beta-") for n in backup_names)
    checks["timestamped backup of alpha exists"] = any(n.startswith("alpha-") for n in backup_names)
    code, text = run(home, ["--status",
                            "--source", "alpha=" + alpha, "--source", "beta=" + beta,
                            "--origin", bare])
    checks["state says up-to-date after restore"] = text.count("up-to-date") >= 2

    # Phase 6: delete removes the repo folders, visible in git log, local intact.
    code, text = run(home, ["--delete", "--yes",
                            "--source", "alpha=" + alpha, "--source", "beta=" + beta,
                            "--origin", bare])
    checks["delete exits 0"] = code == 0
    tree = bare_tree(bare)
    checks["repo folders deleted"] = not any(p.startswith("alpha/") or p.startswith("beta/") for p in tree)
    log = git_bare(bare, "log", "--oneline", "--all")
    checks["delete commit is in git log"] = "dotmanager delete" in log
    checks["local alpha folder untouched"] = os.path.exists(os.path.join(alpha, "settings.txt"))

    # ------------------------------------------------------------------
    # Phase 7: the numbered (non-TTY) first-run wizard.
    # ------------------------------------------------------------------
    root2, home2, bare2, _, _ = make_home("dm-smoke-wiz-", with_sources=False)
    cleanup.append(root2)
    extra = os.path.join(home2, ".config", "alpha2")
    os.makedirs(extra)
    with open(os.path.join(extra, "conf"), "w") as f:
        f.write("x\n")
    code, text = run(home2, ["--origin", bare2],
                     stdin_data="\n" + extra + "\n" + "\n")
    checks["numbered wizard exits 0"] = code == 0
    cfg_path = os.path.join(home2, ".config", "dotmanager", "config.yml")
    checks["wizard wrote config.yml"] = os.path.exists(cfg_path)
    if os.path.exists(cfg_path):
        mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
        checks["config.yml mode is 600"] = mode == 0o600
        contents = read_file(cfg_path)
        checks["config holds the added source"] = "source: \"alpha2=" + extra + "\"" in contents
    checks["wizard printed the source list"] = "alpha2" in text

    # ------------------------------------------------------------------
    # Phase 8: the full-screen wizard on a pty.
    # ------------------------------------------------------------------
    root3, home3, bare3, _, _ = make_home("dm-smoke-tui-", with_sources=False)
    cleanup.append(root3)
    mango = os.path.join(home3, ".config", "mango")
    os.makedirs(mango)
    kitty_src = os.path.join(home3, ".config", "kitty")
    os.makedirs(kitty_src)
    with open(os.path.join(kitty_src, "kitty.conf"), "w") as f:
        f.write("tui test\n")
    checks["tui wizard"] = tui_wizard_check(home3, bare3, mango, kitty_src)

    # ------------------------------------------------------------------
    # Phase 9: the push offer on a plain run.
    # ------------------------------------------------------------------
    root4, home4, bare4, alpha4, _ = make_home("dm-offer-", with_sources=False)
    cleanup.append(root4)
    code, _ = run(home4, ["--sync", "--non-interactive", "--yes",
                          "--source", "alpha=" + alpha4, "--origin", bare4])
    checks["offer phase first sync"] = code == 0
    commits_before = bare_count(bare4)
    with open(os.path.join(alpha4, "settings.txt"), "a") as f:
        f.write("offer change\n")
    code, text = run(home4, ["--source", "alpha=" + alpha4, "--origin", bare4],
                     stdin_data="y\n")
    checks["plain run asks to push"] = "push updates now?" in text
    checks["answer y pushes"] = code == 0 and bare_count(bare4) == commits_before + 1
    with open(os.path.join(alpha4, "settings.txt"), "a") as f:
        f.write("second change\n")
    code, text = run(home4, ["--source", "alpha=" + alpha4, "--origin", bare4],
                     stdin_data="\n")
    checks["empty answer leaves the change waiting"] = bare_count(bare4) == commits_before + 1
    checks["second run asks again"] = "push updates now?" in text
    code, text = run(home4, ["--source", "alpha=" + alpha4, "--origin", bare4, "--yes"])
    checks["yes answers the offer"] = code == 0 and bare_count(bare4) == commits_before + 2

    # ------------------------------------------------------------------
    # Phase 10: commits work where the git config chain has no identity.
    # ------------------------------------------------------------------
    root5, home5, bare5, alpha5, _ = make_home("dm-ident-", with_sources=False)
    cleanup.append(root5)
    # Drop the identity make_home wrote: the fallback chain must take over.
    os.unlink(os.path.join(home5, ".gitconfig"))
    code, text = run(home5, ["--sync", "--non-interactive", "--yes",
                             "--source", "alpha=" + alpha5, "--origin", bare5])
    checks["identityless commit succeeds"] = code == 0
    if code == 0:
        author = git_bare(bare5, "log", "--format=%ae", "-1")
        checks["commit carries a fallback author"] = "@" in author

    # ------------------------------------------------------------------
    # Phase 11: a local commit left unpushed by an earlier failed run
    # still reaches the remote on the next sync.
    # ------------------------------------------------------------------
    repo5 = os.path.join(home5, DATA, "repo")
    stuck_env = dict(os.environ)
    stuck_env["HOME"] = home5
    subprocess.run(
        ["git", "-C", repo5, "-c", "user.name=t", "-c", "user.email=t@t",
         "commit", "--allow-empty", "-m", "stuck commit"],
        check=True, capture_output=True, text=True, timeout=30, env=stuck_env,
    )
    before11 = bare_count(bare5)
    code, text = run(home5, ["--sync", "--non-interactive", "--yes",
                             "--source", "alpha=" + alpha5, "--origin", bare5])
    checks["stranded commit run exits 0"] = code == 0
    checks["stranded commit says nothing to commit"] = "nothing to commit" in text
    checks["stranded commit reached the remote"] = bare_count(bare5) == before11 + 1

    # ------------------------------------------------------------------
    # Phase 12: files over the remote's limit stay local, reported.
    # ------------------------------------------------------------------
    root6, home6, bare6, alpha6, _ = make_home("dm-big-", with_sources=False)
    cleanup.append(root6)
    huge = os.path.join(alpha6, "huge.bin")
    with open(huge, "wb") as f:
        f.truncate(101_000_000)  # sparse: full size, no disk cost
    code, text = run(home6, ["--sync", "--non-interactive", "--yes",
                             "--source", "alpha=" + alpha6, "--origin", bare6])
    checks["oversized sync exits 0"] = code == 0
    checks["oversized file reported"] = "over the remote's 100 MB limit" in text
    tree = bare_tree(bare6)
    checks["oversized file stayed out of the repo"] = not any("huge.bin" in p for p in tree)
    checks["small files still synced"] = "alpha/settings.txt" in tree

    # ------------------------------------------------------------------
    failed = [name for name, ok in checks.items() if not ok]
    for name, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
    for path in cleanup:
        shutil.rmtree(path, ignore_errors=True)
    if failed:
        print(f"{len(failed)} check(s) failed")
        return 1
    print("all checks passed")
    return 0


# ----------------------------------------------------------------------
# The pty-driven full-screen wizard
# ----------------------------------------------------------------------

def drain(fd, seconds):
    buf = b""
    end = time.time() + seconds
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.2)
        if fd in r:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
    return buf


def wait_for(fd, buf, pattern, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pattern in buf.decode("utf-8", "replace"):
            return buf, True
        chunk = drain(fd, 0.2)
        if not chunk:
            break
        buf += chunk
    return buf, pattern in buf.decode("utf-8", "replace")


def tui_wizard_check(home, bare, mango, kitty_src):
    """Drives the TUI wizard: uncheck mangowm, add kitty, save; returns ok."""
    env = dict(os.environ)
    env["HOME"] = home
    env["TERM"] = "xterm-256color"
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(BIN, ["dotmanager", "--origin", bare], env)
        os._exit(127)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 100, 0, 0))
    ok = True
    try:
        buf = b""
        buf, found = wait_for(fd, buf, "first run", 15)
        if not found:
            print("  (tui wizard never announced itself)")
            return False
        # The checklist must show the detected source, checked.
        buf, found = wait_for(fd, buf, "mangowm", 10)
        if not found:
            print("  (checklist never listed mangowm)")
            return False
        os.write(fd, b" ")            # space toggles mangowm off
        time.sleep(0.4)
        os.write(fd, b"\r")           # enter -> add-more screen
        buf, found = wait_for(fd, buf, "add more sources", 10)
        if not found:
            print("  (never reached the add-more screen)")
            return False
        os.write(fd, (kitty_src + "\r").encode())  # type the path, add it
        buf, found = wait_for(fd, buf, "added kitty", 10)
        if not found:
            print("  (kitty was never added)")
            ok = False
        os.write(fd, b"\r")           # empty enter: save all and continue
        buf, found = wait_for(fd, buf, "saved", 15)
        if not found:
            print("  (the config was never reported as saved)")
            ok = False
        deadline = time.time() + 15
        status = None
        while time.time() < deadline:
            buf += drain(fd, 0.3)
            try:
                pid_done, status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                status = 0
                break
            if pid_done == pid:
                break
            time.sleep(0.2)
        if status is None:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            status = -1
        ok = ok and os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    if not ok:
        return False
    cfg_path = os.path.join(home, ".config", "dotmanager", "config.yml")
    if not os.path.exists(cfg_path):
        print("  (tui wizard wrote no config)")
        return False
    contents = read_file(cfg_path)
    if "kitty=" + kitty_src not in contents.replace("\"", ""):
        print("  (config does not hold kitty)")
        return False
    if "mangowm" in contents:
        print("  (config still holds the unchecked mangowm)")
        return False
    mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
    if mode != 0o600:
        print(f"  (config mode is {oct(mode)}, want 0o600)")
        return False
    return True


if __name__ == "__main__":
    sys.exit(main())