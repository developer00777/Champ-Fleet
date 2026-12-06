#!/usr/bin/env python
"""Windows toast + alerts.log line.  python notify.py "Title" "Body"
Also works as a Claude Code Notification hook (reads the hook JSON from stdin when no args)."""
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
LOG = HOME / "state" / "alerts.log"
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$t = [System.Security.SecurityElement]::Escape($env:FLEET_T); $b = [System.Security.SecurityElement]::Escape($env:FLEET_B)
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:FLEET_APP).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def notify(title: str, body: str = "", toast: bool = True):
    LOG.parent.mkdir(exist_ok=True)
    line = f"{dt.datetime.now():%H:%M:%S}  {title}  {body}".rstrip()
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    if toast and os.name == "nt":
        env = dict(os.environ, FLEET_T=title[:120], FLEET_B=body[:250], FLEET_APP=APP_ID)
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        notify(sys.argv[1], " ".join(sys.argv[2:]))
    else:  # Claude Code Notification hook
        try:
            d = json.load(sys.stdin)
        except Exception:
            d = {}
        who = os.environ.get("FLEET_WORKER", "claude")
        notify(f"[{who}] needs you", d.get("message", "waiting for input"))
