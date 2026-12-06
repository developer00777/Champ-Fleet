"""Champ Fleet desktop app launcher (no console window).

Starts app/server.py in the background if nothing is listening on 127.0.0.1:8765, then opens the UI as an
Edge app window (own taskbar icon, no tabs or address bar). Edge and Python are signed, so Smart App Control allows it.
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parent
PORT = 8765
URL = f"http://127.0.0.1:{PORT}/"
NOWIN = 0x08000000
DETACHED = 0x00000008


def listening():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.exists():
                return str(p)
    return None


def main():
    if not listening():
        py = Path(sys.executable).with_name("python.exe")
        log = (APP.parent / "state" / "logs" / "app-server.out").open("ab")
        subprocess.Popen([str(py), str(APP / "server.py")], cwd=str(APP.parent), stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, creationflags=NOWIN | DETACHED, close_fds=True)
        for _ in range(60):
            if listening():
                break
            time.sleep(0.25)
    exe = edge()
    profile = APP.parent / "state" / "edge-profile"
    if exe:
        subprocess.Popen([exe, f"--app={URL}", f"--user-data-dir={profile}", "--window-size=1480,940", "--no-first-run",
                          "--no-default-browser-check"], creationflags=DETACHED, close_fds=True)
    else:
        os.startfile(URL)


if __name__ == "__main__":
    main()
