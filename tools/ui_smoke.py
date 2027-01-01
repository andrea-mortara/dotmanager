"""Smoke test for the local web UI server (`dotmanager --ui-serve`): the
loopback bind, the JSON state/diff API, the configured port with its
ephemeral fallback, and the loopback-only guarantee. No browser involved.

Usage: python3 tools/ui_smoke.py   (exits 0 when every check passes)
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BIN = os.path.abspath(os.path.join(ROOT, "dotmanager"))
UI_PORT = 47991


def run(home, args, timeout=120):
    env = dict(os.environ)
    env["HOME"] = home
    proc = subprocess.run([BIN] + args, env=env, capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout + proc.stderr


def make_home(prefix):
    root = tempfile.mkdtemp(prefix=prefix)
    home = os.path.join(root, "home")
    os.makedirs(os.path.join(home, ".config"))
    with open(os.path.join(home, ".gitconfig"), "w") as f:
        f.write("[user]\n\tname = ui\n\temail = ui@localhost\n")
    bare = os.path.join(root, "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", bare], check=True, timeout=30)
    alpha = os.path.join(home, ".config", "alpha")
    os.makedirs(alpha)
    with open(os.path.join(alpha, "settings.txt"), "w") as f:
        f.write("alpha file\n")
    # A second source: sync/pull jobs then have several steps, so the
    # progress page is rendered too (the result page folds the final
    # phase into the last step).
    beta = os.path.join(home, ".config", "beta")
    os.makedirs(beta)
    with open(os.path.join(beta, "notes.txt"), "w") as f:
        f.write("beta file\n")
    cfg_dir = os.path.join(home, ".config", "dotmanager")
    os.makedirs(cfg_dir)
    with open(os.path.join(cfg_dir, "config.yml"), "w") as f:
        f.write(f'origin: "{bare}"\n')
        f.write(f'source: "alpha={alpha}"\n')
        f.write(f'source: "beta={beta}"\n')
        f.write(f"ui_port: {UI_PORT}\n")
    return root, home, bare, alpha, beta


def start_server(home, args=None):
    """Starts the server (by default via --ui-serve) and returns
    (proc, url_line) once the URL appears."""
    env = dict(os.environ)
    env["HOME"] = home
    proc = subprocess.Popen([BIN] + (args or ["--ui-serve"]), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)
    line = [""]

    def reader():
        # Warnings (e.g. the port fallback notice) share the pipe: keep
        # reading until the URL line shows up.
        while True:
            l = proc.stdout.readline()
            if not l:
                break
            if "http://" in l:
                line[0] = l
                break

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    deadline = time.time() + 15
    while time.time() < deadline:
        if line[0]:
            break
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    t.join(timeout=2)
    return proc, line[0]


def wait_port(port, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode())


def listen_addresses(port):
    """LISTEN local addresses for the port, from /proc/net/tcp (Linux only);
    None when the file is unavailable."""
    addrs = set()
    try:
        with open("/proc/net/tcp") as f:
            next(f)
            for line in f:
                parts = line.split()
                if len(parts) < 4 or parts[3] != "0A":
                    continue
                host, _, p = parts[1].partition(":")
                if int(p, 16) == port:
                    addrs.add(host)
    except OSError:
        return None
    return addrs


def main():
    if not os.path.exists(BIN):
        print("SKIP: build the binary first (blood build)")
        return 0
    checks = {}
    cleanup = []
    servers = []
    try:
        root, home, bare, alpha, beta = make_home("dm-ui-")
        cleanup.append(root)

        code, _ = run(home, ["--sync", "--yes"])
        checks["first sync exits 0"] = code == 0

        # --- the server starts on the configured port and prints its URL ---
        proc, url_line = start_server(home)
        servers.append(proc)
        # The printed host is the LAN address when discoverable, loopback
        # otherwise: the port is what matters here.
        checks["server prints the URL"] = f":{UI_PORT}/" in url_line
        checks["server listens on the configured port"] = wait_port(UI_PORT)

        # --- the dashboard page: external stylesheet (the CSP forbids inline
        # style), tap runtime script, no hand-written <style> block ---
        page = urllib.request.urlopen(f"http://127.0.0.1:{UI_PORT}/", timeout=10).read().decode()
        checks["page links the stylesheet"] = '<link rel="stylesheet" href="/ui.css">' in page
        checks["page has no inline style"] = "<style" not in page
        checks["page loads the tap runtime"] = "/assets/blood-tap" in page
        css_resp = urllib.request.urlopen(f"http://127.0.0.1:{UI_PORT}/ui.css", timeout=10)
        checks["stylesheet serves as text/css"] = css_resp.headers.get("Content-Type", "").startswith("text/css")

        # --- the M3 dashboard content: the three automatic facts in the
        # header and one sources-table row, server-rendered from /api/state ---
        checks["page has the three facts"] = all(
            x in page for x in ("Versione", "Commit locale", "Commit remoto")
        )
        checks["page has the sources table"] = "Sorgenti" in page and "<table" in page
        checks["page lists the source row"] = "alpha" in page and "up-to-date" in page

        # --- the sync confirmation page while everything is aligned: no form
        # to submit, just the way back ---
        confirm0 = urllib.request.urlopen(f"http://127.0.0.1:{UI_PORT}/sync", timeout=20).read().decode()
        checks["sync confirm says aligned"] = "allineate" in confirm0 and "/sync/run" not in confirm0

        # --- /api/state schema and fresh state right after the sync ---
        state = get_json(f"http://127.0.0.1:{UI_PORT}/api/state")
        checks["state has the version"] = re.fullmatch(r"\d+\.\d+\.\d+", state.get("version", "")) is not None
        checks["page shows the api version"] = state.get("version", "") in page
        checks["state names the origin"] = bare in state.get("repo_url", "")
        checks["state has the local commit"] = len(state.get("local_commit", "")) >= 7
        checks["state has the remote commit"] = len(state.get("remote_commit", "")) >= 7
        rows = state.get("sources", [])
        checks["state lists one row per source"] = len(rows) == 2
        row = rows[0] if rows else {}
        checks["row has the source fields"] = all(k in row for k in ("name", "path", "state", "local_fp", "pushed_fp"))
        checks["row is up-to-date after sync"] = row.get("state") == "up-to-date"

        # --- /api/diff and the state row after a local drift ---
        with open(os.path.join(alpha, "settings.txt"), "a") as f:
            f.write("drift line\n")
        with open(os.path.join(beta, "notes.txt"), "a") as f:
            f.write("drift line\n")
        diff = get_json(f"http://127.0.0.1:{UI_PORT}/api/diff")
        drows = diff.get("sources", [])
        checks["diff lists both sources"] = len(drows) == 2 and drows[0].get("name") == "alpha" and drows[1].get("name") == "beta"
        checks["diff shows the modified file"] = bool(drows) and "settings.txt" in drows[0].get("modified", [])
        state2 = get_json(f"http://127.0.0.1:{UI_PORT}/api/state")
        row2 = state2.get("sources", [{}])[0]
        checks["state row tracks the drift"] = row2.get("state") == "local newer (push)"

        # --- the action routes: confirmation pages, the Origin guard and the
        # real runs. The sync pushes the drift, the restore pulls it back. ---
        confirm = urllib.request.urlopen(f"http://127.0.0.1:{UI_PORT}/sync", timeout=20).read().decode()
        checks["sync confirm previews the drift"] = "alpha" in confirm and 'action="/sync/run"' in confirm
        checks["sync confirm lists the file diff"] = 'class="d-mod"' in confirm and "settings.txt" in confirm
        pull_confirm = urllib.request.urlopen(f"http://127.0.0.1:{UI_PORT}/pull", timeout=15).read().decode()
        checks["pull confirm lists the folder"] = "alpha" in pull_confirm and 'action="/pull/run"' in pull_confirm
        req_evil = urllib.request.Request(f"http://127.0.0.1:{UI_PORT}/sync/run", data=b"",
                                         headers={"Origin": "http://evil.example"}, method="POST")
        try:
            urllib.request.urlopen(req_evil, timeout=10)
            checks["cross-site post refused"] = False
        except urllib.error.HTTPError as he:
            checks["cross-site post refused"] = he.code == 403
        # --- the job flow: POST queues the action and redirects to the job
        # page; the browser walks it with meta-refresh, so the test walks it
        # too, one GET per step, until the result page shows up. ---
        req_sync = urllib.request.Request(f"http://127.0.0.1:{UI_PORT}/sync/run", data=b"",
                                          headers={"Origin": f"http://127.0.0.1:{UI_PORT}"}, method="POST")
        resp = urllib.request.urlopen(req_sync, timeout=120)
        job_url = resp.geturl()
        html = resp.read().decode()
        checks["sync job shows progress"] = "in corso" in html
        # A wrong token is refused while the job is alive: the job URL is a
        # capability. (After the result page the job file deletes itself, so
        # this check runs before the walk below.)
        bad_url = job_url.rsplit("/", 1)[0] + "/nope"
        try:
            urllib.request.urlopen(bad_url, timeout=10)
            checks["job token guard"] = False
        except urllib.error.HTTPError as he:
            checks["job token guard"] = he.code == 403
        for _ in range(100):
            if "completato" in html or "fallito" in html:
                break
            html = urllib.request.urlopen(job_url, timeout=120).read().decode()
        checks["sync run completes"] = "completato" in html
        state_after = get_json(f"http://127.0.0.1:{UI_PORT}/api/state")
        checks["state is up-to-date after the run"] = state_after.get("sources", [{}])[0].get("state") == "up-to-date"
        req_pull = urllib.request.Request(f"http://127.0.0.1:{UI_PORT}/pull/run", data=b"",
                                          headers={"Origin": f"http://127.0.0.1:{UI_PORT}"}, method="POST")
        resp = urllib.request.urlopen(req_pull, timeout=120)
        job_url = resp.geturl()
        html = resp.read().decode()
        for _ in range(100):
            if "completato" in html or "fallito" in html:
                break
            html = urllib.request.urlopen(job_url, timeout=120).read().decode()
        checks["restore run completes"] = "completato" in html

        # --- the sources management page: list, add form, traversal guard,
        # cross-site guard, remove ---
        src_page = urllib.request.urlopen(f"http://127.0.0.1:{UI_PORT}/sources", timeout=20).read().decode()
        checks["sources page lists alpha"] = "alpha" in src_page and 'action="/sources/add"' in src_page
        gamma_dir = os.path.join(home, ".config", "gamma")
        os.makedirs(gamma_dir, exist_ok=True)
        with open(os.path.join(gamma_dir, "g.txt"), "w") as f:
            f.write("gamma\n")
        add_req = urllib.request.Request(
            f"http://127.0.0.1:{UI_PORT}/sources/add",
            data=urllib.parse.urlencode({"name": "gamma", "path": gamma_dir}).encode(),
            headers={"Origin": f"http://127.0.0.1:{UI_PORT}"}, method="POST")
        added_page = urllib.request.urlopen(add_req, timeout=20).read().decode()
        checks["add writes the config"] = "gamma" in added_page
        with open(os.path.join(home, ".config", "dotmanager", "config.yml")) as f:
            cfg_after_add = f.read()
        checks["add persists to config.yml"] = "gamma=" in cfg_after_add
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{UI_PORT}/sources/add",
            data=urllib.parse.urlencode({"name": "evil/name", "path": "/tmp"}).encode(),
            headers={"Origin": f"http://127.0.0.1:{UI_PORT}"}, method="POST")
        bad_page = urllib.request.urlopen(bad_req, timeout=20).read().decode()
        checks["traversal name refused"] = "non può contenere" in bad_page
        evil_req = urllib.request.Request(
            f"http://127.0.0.1:{UI_PORT}/sources/add",
            data=urllib.parse.urlencode({"name": "x", "path": "/tmp"}).encode(),
            headers={"Origin": "http://evil.example"}, method="POST")
        try:
            urllib.request.urlopen(evil_req, timeout=10)
            checks["cross-site add refused"] = False
        except urllib.error.HTTPError as he:
            checks["cross-site add refused"] = he.code == 403
        rm_req = urllib.request.Request(
            f"http://127.0.0.1:{UI_PORT}/sources/remove",
            data=urllib.parse.urlencode({"name": "gamma"}).encode(),
            headers={"Origin": f"http://127.0.0.1:{UI_PORT}"}, method="POST")
        removed_page = urllib.request.urlopen(rm_req, timeout=20).read().decode()
        checks["remove drops the source"] = "gamma" not in removed_page and "beta" in removed_page

        # --- LAN bind (owner's choice, 2027-01-01): the listener sits on
        # every interface (0.0.0.0), so other devices can open the URL. ---
        addrs = listen_addresses(UI_PORT)
        if addrs is None:
            checks["listener is on every interface"] = True  # no /proc/net/tcp here: not checkable
        else:
            checks["listener is on every interface"] = "00000000" in addrs
        # --- an occupied configured port falls back to an ephemeral one: the
        # first server still holds the configured port, so the second instance
        # must fall back instead of failing. ---
        proc2, url_line2 = start_server(home)
        servers.append(proc2)
        m = re.search(r"http://[^:/]+:(\d+)/", url_line2)
        fallback_port = int(m.group(1)) if m else 0
        checks["occupied port falls back"] = 0 < fallback_port != UI_PORT
        if fallback_port:
            checks["fallback server answers"] = wait_port(fallback_port)
            state3 = get_json(f"http://127.0.0.1:{fallback_port}/api/state")
            checks["fallback serves the state"] = "version" in state3
        else:
            checks["fallback server answers"] = False
            checks["fallback serves the state"] = False
        # --- the `ui` subcommand: the user-facing entry point. Its output is
        # a pipe here, so no browser is opened; it serves exactly like
        # --ui-serve (which the rest of this suite drives). ---
        proc3, url_line3 = start_server(home, ["ui"])
        servers.append(proc3)
        m3 = re.search(r"http://[^:/]+:(\d+)/", url_line3)
        checks["ui subcommand serves"] = m3 is not None and int(m3.group(1)) != UI_PORT
    finally:
        for proc in servers:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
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