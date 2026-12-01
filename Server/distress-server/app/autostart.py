"""Start the server when you log in to Windows (no admin rights needed).

Puts a small hidden-window script in your Startup folder. Turning it off deletes that script.
"""
import os
import sys
from pathlib import Path

from .settings import BASE_DIR

NAME = "Distress Server.vbs"


def _startup_dir():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def supported():
    return sys.platform == "win32" and _startup_dir() is not None


def enabled():
    d = _startup_dir()
    return bool(d and (d / NAME).exists())


def set_enabled(on):
    if not supported():
        raise RuntimeError("Start-with-Windows only works on Windows")
    path = _startup_dir() / NAME
    if not on:
        if path.exists():
            path.unlink()
        return
    pythonw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
    launcher = BASE_DIR / "launcher.py"
    # Window style 0 = hidden. --autostart: start quietly, don't open the browser at login.
    script = (
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f'sh.CurrentDirectory = "{BASE_DIR}"\r\n'
        f'sh.Run """{pythonw}"" ""{launcher}"" --autostart", 0, False\r\n'
    )
    path.write_text(script, encoding="mbcs")      # Windows Script Host reads the ANSI code page
