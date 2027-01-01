"""Smoke test for `dotmanager update` — fully local, no GitHub needed.

Builds a fake "public repo" (a bare origin fed from a local clone of the
real checkout), clones it, drops the built binary into the clone and runs
`update` there, so the command resolves its own checkout through
/proc/self/exe exactly like the installed symlink does.

Phases:
  1. behind the origin: fetches, fast-forwards, rebuilds the binary
  2. rerun: already up to date
  3. dirty working tree: refused, nothing touched
  4. a bare binary without a checkout: clear refusal

Usage: python3 tools/update_smoke.py   (exits 0 when every check passes)
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BIN = os.path.abspath(os.path.join(ROOT, "dotmanager"))
SRC = ROOT  # the real checkout the fake public repo is fed from


def git(path, *args):
    proc = subprocess.run(["git", "-C", path] + list(args),
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {path}: {proc.stderr}")
    return proc.stdout.strip()


def run_update(work, env_home):
    env = dict(os.environ)
    env["HOME"] = env_home
    # The rebuild child resolves `blood` from PATH; a non-interactive shell
    # may list an older toolchain first (0.0.28 refuses the lockfile pins),
    # so pin the newer one when present — the suite tests the update flow,
    # not PATH ordering.
    newer = os.path.expanduser("~/.blood/bin")
    if os.path.exists(os.path.join(newer, "blood")):
        env["PATH"] = newer + ":" + env.get("PATH", "")
    proc = subprocess.run([os.path.join(work, "dotmanager"), "update"],
                          env=env, capture_output=True, text=True, timeout=600)
    return proc.returncode, proc.stdout + proc.stderr


def main():
    if not os.path.exists(BIN):
        print("SKIP: build the binary first (blood build)")
        return 0
    checks = {}
    root = tempfile.mkdtemp(prefix="dm-update-")
    try:
        pub = os.path.join(root, "pub.git")
        subprocess.run(["git", "init", "-q", "--bare", pub], check=True, timeout=30)
        work_src = os.path.join(root, "src")
        subprocess.run(["git", "clone", "-q", SRC, work_src], check=True, timeout=120)
        git(work_src, "push", "-q", pub, "main")
        # The fresh bare's HEAD still points at master; follow the pushed branch.
        git(pub, "symbolic-ref", "HEAD", "refs/heads/main")
        # The feature itself gets "published" to the fake public repo the way
        # a real release would: the working tree's sources are committed and
        # pushed, so the binary rebuilt from the fake tip carries the update
        # command and the rerun below exercises the installed binary.
        for name in os.listdir(SRC):
            # package.lock travels with the manifests: a package.blood that
            # declares new dependencies without its matching lock would make
            # the rebuild at the fake tip fail.
            if name.endswith(".blood") or name == "package.lock":
                shutil.copy2(os.path.join(SRC, name), os.path.join(work_src, name))
        git(work_src, "add", "-A")
        # The clone already carries whatever HEAD has: only when the checkout
        # holds uncommitted sources does the copy produce something to commit.
        if git(work_src, "diff", "--cached", "--name-only") != "":
            git(work_src, "-c", "user.name=t", "-c", "user.email=t@t",
                "commit", "-m", "publish update feature")
        git(work_src, "push", "-q", pub, "main")
        # The "new release" waiting on the public repo; the work clone below
        # is made after both pushes, so it starts behind the fake tip.
        work = os.path.join(root, "work")
        subprocess.run(["git", "clone", "-q", pub, work], check=True, timeout=120)
        with open(os.path.join(work_src, "README.md"), "a") as f:
            f.write("\n<!-- update-smoke release -->\n")
        git(work_src, "add", "README.md")
        git(work_src, "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-m", "fake release")
        git(work_src, "push", "-q", pub, "main")
        tip = git(work_src, "rev-parse", "main")

        shutil.copy2(BIN, os.path.join(work, "dotmanager"))
        before_mtime = os.stat(os.path.join(work, "dotmanager")).st_mtime
        home = os.path.join(root, "home")
        os.makedirs(home)

        # Phase 1: behind the origin -> pulls, rebuilds.
        code, text = run_update(work, home)
        checks["update exits 0"] = code == 0
        checks["update reports the pulled commits"] = "pulled" in text
        checks["checkout reached the public tip"] = git(work, "rev-parse", "HEAD") == tip
        after_mtime = os.stat(os.path.join(work, "dotmanager")).st_mtime
        checks["binary was rebuilt in place"] = after_mtime > before_mtime

        # Phase 2: rerun is a no-op.
        code, text = run_update(work, home)
        checks["rerun exits 0"] = code == 0
        checks["rerun says already up to date"] = "already up to date" in text

        # Phase 3: behind the origin again with a dirty working tree -> the
        # update refuses and leaves the local mess alone. (When already up to
        # date nothing merges, so a dirty tree is harmless and not refused.)
        with open(os.path.join(work_src, "README.md"), "a") as f:
            f.write("<!-- second release -->\n")
        git(work_src, "add", "README.md")
        git(work_src, "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-m", "second release")
        git(work_src, "push", "-q", pub, "main")
        with open(os.path.join(work, "README.md"), "a") as f:
            f.write("local mess\n")
        code, text = run_update(work, home)
        checks["dirty tree refused"] = code != 0
        checks["dirty tree message explains"] = "local changes" in text
        checks["dirty tree untouched"] = git(work, "rev-parse", "HEAD") == tip
        git(work, "checkout", "--", "README.md")

        # Phase 4: a binary without a checkout says so.
        loose = os.path.join(root, "loose")
        os.makedirs(loose)
        shutil.copy2(BIN, os.path.join(loose, "dotmanager"))
        proc = subprocess.run([os.path.join(loose, "dotmanager"), "update"],
                              env=dict(os.environ, HOME=home),
                              capture_output=True, text=True, timeout=60)
        checks["loose binary refused"] = proc.returncode != 0
        checks["loose binary message"] = "not a git checkout" in proc.stdout + proc.stderr
    finally:
        shutil.rmtree(root, ignore_errors=True)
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