"""Render dotmanager screens to PNG screenshots for the README.

Captures the real binary under a pty against a local bare origin (no GitHub),
runs the raw output through a small terminal emulator (cursor moves, erase,
SGR truecolor) and draws the final grid with Pillow using Noto Sans Mono.

Scenarios:
  wizard  first-run full-screen checklist (fresh HOME, detected sources)
  status  the status table with mixed states (up-to-date / local newer / new)
  sync    a push run: status table, copied files, commit line

Usage: python3 tools/render_screenshots.py [wizard status sync]

Outputs: docs/screenshots/<name>.png
"""
import fcntl
import os
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time

BIN = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dotmanager"))
OUT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "screenshots"))

ROWS = 30
COLS = 100
PAD = 16
FONT_SIZE = 20

REGULAR_FONT = "/usr/share/fonts/noto/NotoSansMono-Regular.ttf"
BOLD_FONT = "/usr/share/fonts/noto/NotoSansMono-Bold.ttf"
FALLBACK_FONT = "/usr/share/fonts/TTF/DejaVuSansMono.ttf"

# The app sets its own defaults explicitly (#dee2e7 on #0f1216); match them so
# cells without an SGR color blend in exactly like in a real terminal.
DEFAULT_FG = (222, 226, 231)
DEFAULT_BG = (15, 18, 22)


# ---------------------------------------------------------------------------
# Minimal terminal emulator: bytes -> styled grid
# ---------------------------------------------------------------------------

class Cell:
    __slots__ = ("ch", "fg", "bg", "bold")

    def __init__(self, ch, fg, bg, bold):
        self.ch = ch
        self.fg = fg
        self.bg = bg
        self.bold = bold


class Screen:
    def __init__(self, rows, cols):
        self.rows = rows
        self.cols = cols
        self.reset()

    def reset(self):
        self.reset_style()
        self.grid = [[Cell(" ", DEFAULT_FG, DEFAULT_BG, False) for _ in range(self.cols)] for _ in range(self.rows)]
        self.cx = 0
        self.cy = 0

    def reset_style(self):
        self.fg = DEFAULT_FG
        self.bg = DEFAULT_BG
        self.bold = False

    def put(self, ch):
        if 0 <= self.cy < self.rows and 0 <= self.cx < self.cols:
            self.grid[self.cy][self.cx] = Cell(ch, self.fg, self.bg, self.bold)
        self.cx += 1
        if self.cx >= self.cols:
            self.cx = self.cols - 1

    def feed(self, data: bytes):
        text = data.decode("utf-8", "replace")
        i = 0
        n = len(text)
        while i < n:
            c = text[i]
            if c == "\x1b":
                i = self._escape(text, i)
            elif c == "\n":
                self.cy = min(self.cy + 1, self.rows - 1)
                i += 1
            elif c == "\r":
                self.cx = 0
                i += 1
            elif c == "\t":
                self.cx = (self.cx // 8 + 1) * 8
                i += 1
            elif ord(c) >= 32:
                self.put(c)
                i += 1
            else:
                i += 1
        return

    def _escape(self, text, i):
        if i + 1 >= len(text):
            return i + 1
        nxt = text[i + 1]
        if nxt == "[":
            return self._csi(text, i + 1)
        if nxt in "P]^_":
            j = i + 2
            while j < len(text):
                if text[j] == "\x07":
                    return j + 1
                if text[j] == "\x1b" and j + 1 < len(text) and text[j + 1] == "\\":
                    return j + 2
                j += 1
            return len(text)
        return i + 2

    def _csi(self, text, i):
        j = i + 1
        params = ""
        private = ""
        while j < len(text):
            c = text[j]
            if c == "?" or c == ">" or c == "=":
                private += c
                j += 1
            elif " " <= c <= "?":
                params += c
                j += 1
            elif "@" <= c <= "~":
                break
            else:
                return j + 1
        final = text[j] if j < len(text) else ""
        self._dispatch_csi(final, params, private)
        return j + 1

    def _dispatch_csi(self, final, params, private):
        nums = [int(p) for p in params.split(";") if p.isdigit()] if params else []

        def n(th):
            return nums[0] if len(nums) >= 1 and nums[0] > 0 else th

        if final == "H" or final == "f":
            row = nums[0] if len(nums) >= 1 and nums[0] > 0 else 1
            col = nums[1] if len(nums) >= 2 and nums[1] > 0 else 1
            self.cy = min(row - 1, self.rows - 1)
            self.cx = min(col - 1, self.cols - 1)
        elif final == "A":
            self.cy = max(self.cy - n(1), 0)
        elif final == "B" or final == "e":
            self.cy = min(self.cy + n(1), self.rows - 1)
        elif final == "C":
            self.cx = min(self.cx + n(1), self.cols - 1)
        elif final == "D":
            self.cx = max(self.cx - n(1), 0)
        elif final == "E":
            self.cy = min(self.cy + n(1), self.rows - 1)
        elif final == "F":
            self.cy = max(self.cy - n(1), 0)
        elif final == "G":
            self.cx = min(max(n(1) - 1, 0), self.cols - 1)
        elif final == "d":
            self.cy = min(max(n(1) - 1, 0), self.rows - 1)
        elif final == "X":
            count = n(1)
            for x in range(self.cx, min(self.cx + count, self.cols)):
                self.grid[self.cy][x] = Cell(" ", self.fg, self.bg, False)
        elif final == "J":
            if not nums or nums[0] == 0:
                self._erase_line_range(self.cy, self.cx, self.cols)
                for y in range(self.cy + 1, self.rows):
                    self._erase_row(y)
            elif nums[0] == 1:
                for y in range(0, self.cy):
                    self._erase_row(y)
                self._erase_line_range(0, 0, self.cx)
            elif nums[0] == 2:
                for y in range(self.rows):
                    self._erase_row(y)
        elif final == "K":
            mode = nums[0] if nums else 0
            if mode == 0:
                self._erase_line_range(self.cy, self.cx, self.cols)
            elif mode == 1:
                self._erase_line_range(self.cy, 0, self.cols)
            elif mode == 2:
                self._erase_row(self.cy)
        elif final == "m":
            self._sgr(nums)
        elif final == "h" and 1049 in nums:
            self.reset()

    def _erase_row(self, y):
        for x in range(self.cols):
            self.grid[y][x] = Cell(" ", DEFAULT_FG, DEFAULT_BG, False)

    def _erase_line_range(self, y, x0, x1):
        for x in range(x0, min(x1, self.cols)):
            self.grid[y][x] = Cell(" ", DEFAULT_FG, DEFAULT_BG, False)

    def _sgr(self, nums):
        i = 0
        while i < len(nums):
            v = nums[i]
            if v == 0:
                self.reset_style()
            elif v == 1:
                self.bold = True
            elif v == 22:
                self.bold = False
            elif v == 38 or v == 48:
                color, i2 = self._extended(nums, i)
                if color is not None:
                    if v == 38:
                        self.fg = color
                    else:
                        self.bg = color
                i = i2 - 1
            elif v == 39:
                self.fg = DEFAULT_FG
            elif v == 49:
                self.bg = DEFAULT_BG
            i += 1

    def _extended(self, nums, i):
        if i + 1 >= len(nums):
            return None, i + 1
        mode = nums[i + 1]
        if mode == 2 and i + 4 < len(nums):
            return (nums[i + 2], nums[i + 3], nums[i + 4]), i + 5
        return None, i + 2


# ---------------------------------------------------------------------------
# Grid -> PNG
# ---------------------------------------------------------------------------

def render_png(screen: Screen, out_path: str):
    from PIL import Image, ImageDraw, ImageFont

    regular = ImageFont.truetype(REGULAR_FONT, FONT_SIZE)
    bold = ImageFont.truetype(BOLD_FONT, FONT_SIZE)
    fallback = ImageFont.truetype(FALLBACK_FONT, FONT_SIZE)
    cell_w = int(round(regular.getlength("0")))
    cell_h = int(round(FONT_SIZE * 1.3))
    max_row = -1
    max_col = -1
    for y in range(screen.rows):
        for x in range(screen.cols):
            cell = screen.grid[y][x]
            if cell.ch != " " or cell.bg != DEFAULT_BG:
                if y > max_row:
                    max_row = y
                if x > max_col:
                    max_col = x
    rows_used = max_row + 1 if max_row >= 0 else screen.rows
    cols_used = max_col + 1 if max_col >= 0 else screen.cols
    img_w = cols_used * cell_w + 2 * PAD
    img_h = rows_used * cell_h + 2 * PAD
    img = Image.new("RGB", (img_w, img_h), DEFAULT_BG)
    draw = ImageDraw.Draw(img)
    for y in range(rows_used):
        for x in range(cols_used):
            cell = screen.grid[y][x]
            px = PAD + x * cell_w
            py = PAD + y * cell_h
            if cell.bg != DEFAULT_BG:
                draw.rectangle([px, py, px + cell_w - 1, py + cell_h - 1], fill=cell.bg)
            if cell.ch != " ":
                font = fallback if ord(cell.ch) > 0x2500 and cell.ch in "●○" else (bold if cell.bold else regular)
                draw.text((px, py + (cell_h - FONT_SIZE) // 2 - 1), cell.ch, font=font, fill=cell.fg)
    img.save(out_path)
    return img_w, img_h


# ---------------------------------------------------------------------------
# Capture helpers
# ---------------------------------------------------------------------------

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
        else:
            break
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


def wait_exit(pid, fd, buf, timeout):
    """Drain until the child exits; returns (buf, exit_status)."""
    deadline = time.time() + timeout
    status = None
    while time.time() < deadline:
        buf += drain(fd, 0.3)
        try:
            done, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            status = 0
            break
        if done == pid:
            break
    if status is None:
        try:
            os.kill(pid, 9)
            _, status = os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
    return buf, status


def kill_reap(pid, fd):
    try:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
    except (ProcessLookupError, ChildProcessError):
        pass
    os.close(fd)


def fork_dotmanager(home, args):
    pid, fd = pty.fork()
    if pid == 0:
        env = dict(os.environ)
        env["TERM"] = "xterm-256color"
        env["HOME"] = home
        os.execve(BIN, ["dotmanager"] + args, env)
        os._exit(127)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    return pid, fd


def make_sources(home):
    """Fake source folders for the default catalog (kitty, nvim, btop)."""
    paths = {}
    for name, rel in (("kitty", ".config/kitty"), ("nvim", ".config/nvim"), ("btop", ".config/btop")):
        p = os.path.join(home, rel)
        os.makedirs(p, exist_ok=True)
        with open(os.path.join(p, "config.txt"), "w") as f:
            f.write(f"{name} config\n")
        paths[name] = p
    return paths


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

def capture_wizard():
    """First-run checklist on a fresh HOME against a bare origin."""
    root = tempfile.mkdtemp(prefix="dm-shot-wiz-")
    try:
        home = os.path.join(root, "home")
        os.makedirs(os.path.join(home, ".config"))
        make_sources(home)
        bare = os.path.join(root, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True, timeout=30)
        pid, fd = fork_dotmanager(home, ["--origin", bare])
        buf = b""
        buf, found = wait_for(fd, buf, "first run", 20)
        if not found:
            print("  [wizard] timeout waiting for the checklist")
        buf += drain(fd, 1.0)
        kill_reap(pid, fd)
        return buf
    finally:
        shutil.rmtree(root, ignore_errors=True)


def setup_synced_home():
    """A HOME with kitty+nvim already pushed and btop added afterwards.

    Returns (root, home, bare, paths); the caller leaves the home dirty:
    kitty has a local change pending, btop was never synced.
    """
    root = tempfile.mkdtemp(prefix="dm-shot-sync-")
    home = os.path.join(root, "home")
    os.makedirs(os.path.join(home, ".config"))
    with open(os.path.join(home, ".gitconfig"), "w") as f:
        f.write("[user]\n\tname = shot\n\temail = shot@localhost\n")
    bare = os.path.join(root, "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", bare], check=True, timeout=30)
    paths = make_sources(home)
    cfg_dir = os.path.join(home, ".config", "dotmanager")
    os.makedirs(cfg_dir)
    fd = os.open(os.path.join(cfg_dir, "config.yml"),
                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f'origin: "{bare}"\n')
        f.write(f'source: "kitty={paths["kitty"]}"\n')
        f.write(f'source: "nvim={paths["nvim"]}"\n')
    env = dict(os.environ)
    env["HOME"] = home
    proc = subprocess.run(
        [BIN, "--sync", "--yes", "--non-interactive", "--quiet",
         "--origin", bare],
        env=env, capture_output=True, text=True, timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"setup sync failed: {proc.stdout}\n{proc.stderr}")
    # Now dirty the state: change kitty, add btop to the config only.
    with open(os.path.join(paths["kitty"], "config.txt"), "a") as f:
        f.write("changed locally\n")
    with open(os.path.join(cfg_dir, "config.yml"), "a") as f:
        f.write(f'source: "btop={paths["btop"]}"\n')
    return root, home, bare, paths


def capture_status():
    root, home, bare, _ = setup_synced_home()
    try:
        pid, fd = fork_dotmanager(home, ["--status"])
        buf, _ = wait_exit(pid, fd, b"", 60)
        return buf
    finally:
        shutil.rmtree(root, ignore_errors=True)


def capture_sync():
    root, home, bare, _ = setup_synced_home()
    try:
        pid, fd = fork_dotmanager(home, ["--sync", "--yes"])
        buf, _ = wait_exit(pid, fd, b"", 120)
        return buf
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    if not os.path.exists(BIN):
        print("SKIP: build the binary first (blood build)")
        return 0
    os.makedirs(OUT_DIR, exist_ok=True)
    want = sys.argv[1:] or ["wizard", "status", "sync"]
    for name in want:
        if name == "wizard":
            buf = capture_wizard()
        elif name == "status":
            buf = capture_status()
        elif name == "sync":
            buf = capture_sync()
        else:
            print(f"unknown scenario: {name}")
            continue
        screen = Screen(ROWS, COLS)
        screen.feed(buf)
        w, h = render_png(screen, os.path.join(OUT_DIR, f"{name}.png"))
        print(f"  {name}.png  ({w}x{h}, {len(buf)} bytes captured)")
    return 0


if __name__ == "__main__":
    sys.exit(main())