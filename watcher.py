#!/usr/bin/env python
"""Board watcher: diffs the env boards every few seconds and raises a toast for every card
that changes lane (started / needs you / review / deploy approval / done / failed).
Also tails alerts.log so the Control tab shows a running alert feed."""
import json
import sys
import time

from kb import CFG, all_boards, STATE
from notify import notify, LOG

SNAP = STATE / "watch.json"

MSG = {
    "Running": ("Started", "{who} on {board}/{proj}  -  {path}"),
    "Blocked": ("NEEDS YOU", "{who} is blocked on {board}: {title}"),
    "Review": ("Ready for review", "{board}: {title}"),
    "Deploy approval": ("DEPLOY APPROVAL", "{board}: {title} - approve in the cf-deployer pane"),
    "Done": ("Done", "{board}: {title}"),
}


def snapshot():
    snap = {}
    for b in all_boards().values():
        for lane, c in b.cards():
            proj = CFG["projects"].get(next((k for k in CFG["projects"] if f"#proj/{k}" in c.text), ""), {})
            snap[c.id] = {"lane": lane, "board": b.key, "title": c.title[:80], "who": c.runner or c.worker or "orchestrator",
                          "failed": c.has("#failed"), "proj": proj.get("note", "-"), "path": proj.get("path", "")}
    return snap


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    prev = json.loads(SNAP.read_text()) if SNAP.exists() else snapshot()
    print("Champ Fleet alerts (toasts on). Ctrl+C to stop.\n")
    pos = LOG.stat().st_size if LOG.exists() else 0
    while True:
        try:
            cur = snapshot()
        except SystemExit:
            time.sleep(2)
            continue
        for cid, c in cur.items():
            old = prev.get(cid)
            if old and old["lane"] == c["lane"] and old["failed"] == c["failed"]:
                continue
            if c["failed"] and (not old or not old["failed"]):
                notify(f"FAILED [{c['board']}]", f"{c['who']}: {c['title']}")
            elif c["lane"] in MSG and (old or c["lane"] != "Done"):
                t, body = MSG[c["lane"]]
                notify(f"{t} [{c['board']}]", body.format(**c))
        prev = cur
        SNAP.write_text(json.dumps(cur))
        if LOG.exists() and LOG.stat().st_size > pos:
            with LOG.open(encoding="utf-8") as f:
                f.seek(pos)
                sys.stdout.write(f.read())
                pos = f.tell()
            sys.stdout.flush()
        time.sleep(4)


if __name__ == "__main__":
    main()
