"""Starts the server, keeps it running, and opens the dashboard.

- If the server is already running, it just opens the dashboard (no second copy).
- If the server crashes, it is started again (gives up after 5 crashes in 2 minutes).
- "Restart server" in the dashboard is handled here too.
Uses only the standard library. Output goes to data/launcher.log and data/server.log.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
SETTINGS = DATA / "settings.json"
EXIT_RESTART = 3
EXIT_PORT_BUSY = 2


def log(msg):
    DATA.mkdir(exist_ok=True)
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    with open(DATA / "launcher.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        print(line, flush=True)
    except Exception:                 # pythonw has no console
        pass


def read_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def port():
    s = read_settings()
    if s:
        return int(s.get("server", {}).get("port", 8000))
    env = BASE / ".env"                         # first run: settings.json is made from .env
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "SERVER_PORT" and v.strip().strip('"').isdigit():
                return int(v.strip().strip('"'))
    return 8000


def open_browser_setting():
    return bool(read_settings().get("startup", {}).get("open_browser", True))


def server_up(p, timeout=1.0):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{p}/api/health", timeout=timeout) as r:
            return json.loads(r.read()).get("service") == "distress"
    except Exception:
        return False


def log_tail(lines=8):
    """The last lines of server.log, usually the error that stopped the server."""
    try:
        text = (DATA / "server.log").read_text(encoding="utf-8", errors="replace")
        return "\n".join(text.strip().splitlines()[-lines:])
    except Exception:
        return "(server.log could not be read)"


def message_box(text):
    """A visible error even when started without a console window."""
    log("ERROR: " + text)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "Distress Server", 0x10)
        except Exception:
            pass


def main():
    quiet = "--autostart" in sys.argv          # started at Windows login: don't open the browser
    p = port()
    if server_up(p):
        log(f"Server already running on port {p}; opening the dashboard")
        if not quiet:
            webbrowser.open(f"http://127.0.0.1:{p}/")
        return

    python = sys.executable
    if python.lower().endswith("pythonw.exe"):  # the server itself runs without a window too
        python = python[:-len("pythonw.exe")] + "python.exe"
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    crashes = []
    opened = False
    while True:
        p = port()
        log(f"Starting server on port {p}")
        with open(DATA / "server.log", "a", encoding="utf-8") as out:
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            proc = subprocess.Popen([python, str(BASE / "main.py")], cwd=str(BASE), env=env,
                                    stdout=out, stderr=subprocess.STDOUT, creationflags=flags)
            # Wait until it answers, then open the dashboard once
            for _ in range(60):
                if proc.poll() is not None or server_up(p, 0.5):
                    break
                time.sleep(0.5)
            if proc.poll() is None and not opened and not quiet and open_browser_setting():
                webbrowser.open(f"http://127.0.0.1:{p}/")
                opened = True
            code = proc.wait()

        if code == 0:
            log("Server stopped")
            return
        if code == EXIT_RESTART:
            log("Restart requested from the dashboard")
            opened = True                       # the open page reconnects by itself
            continue
        if code == EXIT_PORT_BUSY:
            message_box(f"Port {p} is already used by another program, so the server cannot start.\n\n"
                        f"Close that program, or change \"port\" in {SETTINGS} and run start.bat again.")
            return
        crashes = [t for t in crashes if time.time() - t < 120] + [time.time()]
        log(f"Server exited unexpectedly (code {code}); see data/server.log")
        if len(crashes) >= 5:
            message_box("The server keeps crashing, so it was not restarted.\n\n"
                        f"Last lines of {DATA / 'server.log'}:\n\n{log_tail()}")
            return
        time.sleep(3)


if __name__ == "__main__":
    main()
