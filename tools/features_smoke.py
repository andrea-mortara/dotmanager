"""Smoke test for the feature commands: doctor, audit, --diff, completion,
pull, log and the pull offer. Everything runs against bare origins in
temporary HOMEs — no GitHub involved.

Usage: python3 tools/features_smoke.py   (exits 0 when every check passes)
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BIN = os.path.abspath(os.path.join(ROOT, "dotmanager"))
DATA = ".local/share/dotmanager"


def run(home, args, stdin_data=None, timeout=120):
    env = dict(os.environ)
    env["HOME"] = home
    proc = subprocess.run([BIN] + args, env=env, input=stdin_data,
                          capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout + proc.stderr


def git(path, *args):
    proc = subprocess.run(["git", "-C", path] + list(args),
                          capture_output=True, text=True, timeout=60)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def make_home(prefix):
    root = tempfile.mkdtemp(prefix=prefix)
    home = os.path.join(root, "home")
    os.makedirs(os.path.join(home, ".config"))
    with open(os.path.join(home, ".gitconfig"), "w") as f:
        f.write("[user]\n\tname = feat\n\temail = feat@localhost\n")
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
    return root, home, bare, alpha, beta


def write_config(home, bare, alpha, beta):
    """A real config file: the runs then need no flags and never meet the
    wizard."""
    cfg_dir = os.path.join(home, ".config", "dotmanager")
    os.makedirs(cfg_dir)
    fd = os.open(os.path.join(cfg_dir, "config.yml"),
                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f'origin: "{bare}"\n')
        f.write(f'source: "alpha={alpha}"\n')
        f.write(f'source: "beta={beta}"\n')


def main():
    if not os.path.exists(BIN):
        print("SKIP: build the binary first (blood build)")
        return 0
    checks = {}
    cleanup = []
    try:
        root, home, bare, alpha, beta = make_home("dm-feat-")
        cleanup.append(root)

        # doctor without any config: warns, never fails (git is present).
        code, text = run(home, ["doctor"])
        checks["doctor exits 0 without config"] = code == 0
        checks["doctor warns about missing config"] = "WARN" in text and "config" in text

        # From here on the config file exists, so no run meets the wizard.
        write_config(home, bare, alpha, beta)

        # First sync creates clone + state.
        code, _ = run(home, ["--sync", "--yes"])
        checks["first sync exits 0"] = code == 0
        code, text = run(home, ["doctor"])
        checks["doctor exits 0 after sync"] = code == 0
        checks["doctor sees the clone"] = "ok" in text and "clone" in text
        checks["doctor sees the state"] = "state" in text

        # audit: the deny-listed secret stays hidden and named; a token
        # shape in an ordinary file is reported by label only.
        with open(os.path.join(alpha, ".env"), "w") as f:
            f.write("SECRET=do-not-sync\n")
        with open(os.path.join(alpha, "leak.txt"), "w") as f:
            f.write("notes: ghp_0123456789abcdef0123456789abcdef0123\n")
        code, text = run(home, ["audit"])
        checks["audit exits 0"] = code == 0
        checks["audit names the hidden .env"] = "hidden (deny list): .env" in text
        checks["audit reports the token shape"] = "possible secret: leak.txt [github token]" in text
        checks["audit never prints the secret"] = "do-not-sync" not in text

        # --diff previews added and modified files, then stops.
        with open(os.path.join(alpha, "settings.txt"), "a") as f:
            f.write("drift line\n")
        with open(os.path.join(alpha, "newfile.txt"), "w") as f:
            f.write("brand new\n")
        code, text = run(home, ["--diff"])
        checks["diff exits 0"] = code == 0
        checks["diff shows the modified file"] = "~ settings.txt" in text
        checks["diff shows the added file"] = "+ newfile.txt" in text
        checks["diff stops before acting"] = "push updates now?" not in text

        # completion scripts.
        code, text = run(home, ["completion", "bash"])
        checks["bash completion exits 0"] = code == 0
        checks["bash completion looks like bash"] = "complete -F" in text
        code, text = run(home, ["completion", "zsh"])
        checks["zsh completion exits 0"] = code == 0
        checks["zsh completion looks like zsh"] = "_dotmanager()" in text
        code, text = run(home, ["completion", "fish"])
        checks["unknown shell refused"] = code == 1

        # pull restores the local folders over a divergence.
        with open(os.path.join(beta, "kitty.conf"), "w") as f:
            f.write("diverged locally\n")
        code, text = run(home, ["pull", "--yes"])
        checks["pull exits 0"] = code == 0
        with open(os.path.join(beta, "kitty.conf")) as f:
            checks["pull restored beta"] = f.read() == "beta file\n"

        # log lists the commits of a source by date; empty answer quits.
        code, text = run(home, ["log", "alpha"], stdin_data="\n")
        checks["log exits 0"] = code == 0
        checks["log lists commits"] = "commits touching alpha" in text and "1)" in text
        code, text = run(home, ["log", "alpha"], stdin_data="99\n\n")
        checks["log refuses out-of-range numbers"] = "not a number in this list" in text

        # The pull offer: the remote moves ahead inside a source folder, a
        # plain run asks; "n" leaves it alone, "y" pulls it.
        work2 = os.path.join(root, "work2")
        subprocess.run(["git", "clone", "-q", bare, work2], check=True, timeout=60)
        with open(os.path.join(work2, "alpha", "settings.txt"), "a") as f:
            f.write("from other machine\n")
        git(work2, "add", "alpha/settings.txt")
        git(work2, "-c", "user.name=w", "-c", "user.email=w@w", "commit", "-m", "other machine")
        git(work2, "push", "-q", "origin", "HEAD")
        code, text = run(home, [], stdin_data="n\n")
        checks["plain run offers the pull"] = "pull updates now?" in text
        with open(os.path.join(alpha, "settings.txt")) as f:
            checks["n leaves the remote alone"] = f.read() == "alpha file\n"
        code, text = run(home, [], stdin_data="y\n")
        checks["y pulls the remote"] = code == 0
        with open(os.path.join(alpha, "settings.txt")) as f:
            checks["pull brought the remote version"] = "from other machine" in f.read()

        # undo: a sync commits+pushes; `undo` reverts that commit and pushes
        # the revert. Local folders stay untouched; the repo loses the line.
        with open(os.path.join(alpha, "settings.txt"), "a") as f:
            f.write("undo me\n")
        code, text = run(home, ["--sync", "--yes"])
        checks["sync before undo exits 0"] = code == 0
        code, text = run(home, ["undo"], stdin_data="n\n")
        checks["undo with n skips"] = "skipped" in text
        code, text = run(home, ["undo", "--non-interactive"])
        checks["undo refuses without yes"] = "refusing to undo" in text
        code, text = run(home, ["undo", "--yes"])
        checks["undo exits 0"] = code == 0
        checks["undo reports the new commit"] = "annullato" in text
        _, head_msg = git(bare, "log", "-1", "--format=%s")
        checks["origin carries the revert"] = head_msg.startswith("Revert ")
        repo_dir = os.path.join(home, ".local", "share", "dotmanager", "repo")
        with open(os.path.join(repo_dir, "alpha", "settings.txt")) as f:
            checks["repo lost the undone line"] = f.read() == "alpha file\nfrom other machine\n"
        with open(os.path.join(alpha, "settings.txt")) as f:
            checks["local untouched by undo"] = "undo me" in f.read()
    finally:
        for path in cleanup:
            shutil.rmtree(path, ignore_errors=True)
    failed = [name for name, ok in checks.items() if not ok]
    for name, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
    if failed:
        print(f"{len(failed)} check(s) failed")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())