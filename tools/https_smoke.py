"""Smoke test for the https auth mode — no GitHub account is touched.

A local HTTPS server on 127.0.0.1 challenges every request with 401/Basic, so
git must answer with credentials. dotmanager stores the token behind an askpass
helper and points GIT_ASKPASS at it; this test proves the whole chain:

  1. the token arrives at the server as Basic x-access-token:<token>;
  2. the token file is mode 600 and the askpass helper mode 700;
  3. the helper answers git's prompts correctly on its own;
  4. DOTMANAGER_TOKEN wins over the config's token key.

Usage: python3 tools/https_smoke.py   (exits 0 when every check passes)
"""
import base64
import http.server
import os
import shutil
import ssl
import stat
import subprocess
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BIN = os.path.abspath(os.path.join(ROOT, "dotmanager"))
DATA = ".local/share/dotmanager"

seen_auth = []


class Challenge(http.server.BaseHTTPRequestHandler):
    """Answers every request with 401 + a Basic challenge, recording the answer."""

    def do_GET(self):
        auth = self.headers.get("Authorization")
        if auth is not None:
            seen_auth.append(auth)
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="git"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def start_server(tmp):
    """Self-signed TLS server on an ephemeral port; returns (server, port)."""
    key = os.path.join(tmp, "key.pem")
    cert = os.path.join(tmp, "cert.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=localhost"],
        check=True, capture_output=True, timeout=60,
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Challenge)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, server.server_address[1]


def make_home(prefix, port):
    """Temp HOME with a source folder and an https config pointing at the server."""
    root = tempfile.mkdtemp(prefix=prefix)
    home = os.path.join(root, "home")
    alpha = os.path.join(home, ".config", "alpha")
    os.makedirs(alpha)
    with open(os.path.join(alpha, "settings.txt"), "w") as f:
        f.write("alpha file\n")
    cfg_dir = os.path.join(home, ".config", "dotmanager")
    os.makedirs(cfg_dir)
    fd = os.open(os.path.join(cfg_dir, "config.yml"),
                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f'auth_mode: "https"\n')
        f.write('token: "cfg-token-123"\n')
        f.write(f'origin: "https://127.0.0.1:{port}/dotfiles.git"\n')
        f.write(f'source: "alpha={alpha}"\n')
    return root, home


def run_dotmanager(home, extra_env=None):
    env = dict(os.environ)
    env["HOME"] = home
    env["GIT_SSL_NO_VERIFY"] = "1"
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [BIN, "--sync", "--yes", "--non-interactive"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    return proc


def decoded_user(token):
    return "x-access-token:" + token


def main():
    if not os.path.exists(BIN):
        print("SKIP: build the binary first (blood build)")
        return 0
    checks = {}
    cleanup = []
    cert_dir = tempfile.mkdtemp(prefix="dm-https-cert-")
    cleanup.append(cert_dir)
    server, port = start_server(cert_dir)
    try:
        # Run 1: the token comes from the config file.
        root, home = make_home("dm-https-", port)
        cleanup.append(root)
        proc = run_dotmanager(home)
        checks["clone fails against the 401-only server"] = proc.returncode != 0
        got = [a for a in seen_auth
               if a == "Basic " + base64.b64encode(decoded_user("cfg-token-123").encode()).decode()]
        checks["server saw the config token via askpass"] = len(got) > 0
        token_file = os.path.join(home, DATA, "https-token")
        checks["token file exists"] = os.path.exists(token_file)
        if os.path.exists(token_file):
            mode = stat.S_IMODE(os.stat(token_file).st_mode)
            checks["token file mode is 600"] = mode == 0o600
            with open(token_file) as f:
                checks["token file holds the token"] = f.read().strip() == "cfg-token-123"
        askpass = os.path.join(home, DATA, "askpass")
        checks["askpass helper exists"] = os.path.exists(askpass)
        if os.path.exists(askpass):
            mode = stat.S_IMODE(os.stat(askpass).st_mode)
            checks["askpass mode is 700"] = mode == 0o700
        # The helper answers git's prompts on its own.
        user_out = subprocess.run([askpass, "Username for 'https://127.0.0.1': "],
                                  capture_output=True, text=True, timeout=10)
        pass_out = subprocess.run([askpass, "Password for 'https://127.0.0.1': "],
                                  capture_output=True, text=True, timeout=10)
        checks["askpass answers the username prompt"] = user_out.stdout.strip() == "x-access-token"
        checks["askpass answers the password prompt with the token"] = pass_out.stdout.strip() == "cfg-token-123"

        # Run 2: DOTMANAGER_TOKEN wins over the config key.
        seen_auth.clear()
        proc = run_dotmanager(home, {"DOTMANAGER_TOKEN": "env-token-456"})
        got = [a for a in seen_auth
               if a == "Basic " + base64.b64encode(decoded_user("env-token-456").encode()).decode()]
        checks["server saw the env token (it wins over the config)"] = len(got) > 0
        with open(token_file) as f:
            checks["token file was refreshed from the env"] = f.read().strip() == "env-token-456"
    finally:
        server.shutdown()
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
    raise SystemExit(main())