#!/usr/bin/env python
"""worker.py <name> [--service] - one Champ Fleet worker.

Terminal mode (default): polls the boards for this worker's next card and streams the run in the console.
  Keys: [c] chat (resume last session)  [n] new chat  [p] pause/resume  [s] status  [q] quit  [d] deploy (cf-deployer)
Service mode (--service): run by the Champ Fleet desktop app. JSON lines out on stdout, commands in on stdin:
  {"cmd": "pause" | "resume" | "interrupt" | "quit"}
Only one process per worker can run at a time (state/locks/<name>.json).
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
import uuid
from pathlib import Path

import fleetlib as fl
import kb
from kb import CFG, HOME, STATE, append_log, claim, finish, side_update
from notify import notify

args = [a for a in sys.argv[1:] if not a.startswith("--")]
SERVICE = "--service" in sys.argv
NAME = args[0] if args else sys.exit("usage: worker.py <name> [--service]")
if NAME not in CFG["workers"]:
    sys.exit(f"unknown worker {NAME}; known: {', '.join(CFG['workers'])}")
W = CFG["workers"][NAME]
KIND = W["kind"]
LOGS = STATE / "logs" / NAME
PROMPTS = STATE / "prompts"
LOGS.mkdir(parents=True, exist_ok=True)

if os.name == "nt" and not SERVICE:
    import msvcrt

C = {"dim": "\033[2m", "b": "\033[1m", "r": "\033[31m", "g": "\033[32m", "y": "\033[33m", "c": "\033[36m", "m": "\033[35m", "x": "\033[0m"}
KIND_COLOR = {"text": "x", "tool": "dim", "error": "y", "info": "dim", "ok": "g", "warn": "y", "fail": "r", "head": "g"}

CTRL = {"paused": False, "interrupt": False, "quit": False}
HOLDER: dict = {}
_out_lock = threading.Lock()


# ---------------------------------------------------------------- output (terminal or JSON)
def emit(obj: dict):
    with _out_lock:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def out(kind: str, text: str):
    if SERVICE:
        emit({"t": "out", "kind": kind, "text": text, "ts": time.time()})
    else:
        body = textwrap.indent(text, "  ") if kind == "text" else ("  > " + text if kind == "tool" else text)
        print(f"{C[KIND_COLOR.get(kind, 'x')]}{body}{C['x']}", flush=True)


def status(state: str, card: dict | None = None, cwd: str | None = None):
    if SERVICE:
        emit({"t": "status", "state": state, "paused": CTRL["paused"], "cwd": cwd,
              "card": {"id": card["id"], "title": card["title"], "board": card["board"]} if card else None, "ts": time.time()})
    else:
        sys.stdout.write(f"\033]0;{NAME} - {state}{(' ' + card['id']) if card else ''}\007")
        sys.stdout.flush()


# ---------------------------------------------------------------- worktrees
def prepare_cwd(card):
    """Return (cwd, info). Coders get a git worktree on fleet/<id>; reviewers/deployers use that worktree."""
    cid, path = card["id"], card.get("project_path")
    side = card.get("side", {})
    if KIND == "router" or not path:
        return str(HOME), {}
    if KIND in ("reviewer", "deployer"):
        wt = side.get("worktree")
        return (wt if wt and Path(wt).exists() else path), side
    if not Path(path).exists():
        return str(HOME), {"note": f"project folder {path} does not exist yet"}
    if fl.git(path, "rev-parse", "--is-inside-work-tree") != "true":
        return path, {}
    wt = side.get("worktree")
    if wt and Path(wt).exists():
        return wt, side
    base = fl.git(path, "rev-parse", "--abbrev-ref", "HEAD") or "main"
    base_sha = fl.git(path, "rev-parse", "HEAD")
    wt = str(Path(CFG["worktree_root"]) / card["project"] / cid)
    branch = f"fleet/{cid}"
    Path(wt).parent.mkdir(parents=True, exist_ok=True)
    if fl.git(path, "rev-parse", "--verify", branch):
        fl.git(path, "worktree", "add", wt, branch, check=True)
    else:
        fl.git(path, "worktree", "add", "-b", branch, wt, base_sha, check=True)
    for pat in (".dev.vars", ".dev.vars.*", ".env", ".env.local", "*/.dev.vars", "*/.env", "*/.env.local"):
        for f in Path(path).glob(pat):
            if f.is_file() and "node_modules" not in f.parts:
                dst = Path(wt) / f.relative_to(path)
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dst)
    info = side_update(cid, worktree=wt, branch=branch, base=base, base_sha=base_sha, repo=path, worker=NAME)
    return wt, info


def try_merge(card, info):
    repo, branch, base = info.get("repo"), info.get("branch"), info.get("base")
    if not (repo and branch and base):
        return "no branch to merge"
    if not fl.git(repo, "log", "--oneline", f"{info.get('base_sha', base)}..{branch}"):
        return "no commits on the branch; nothing to merge"
    if fl.git(repo, "status", "--porcelain") or fl.git(repo, "rev-parse", "--abbrev-ref", "HEAD") != base:
        return f"left unmerged (main checkout is dirty or not on {base}). Merge later: git -C \"{repo}\" merge --no-ff {branch}"
    r = subprocess.run(["git", "-C", repo, "merge", "--no-ff", "-m", f"Merge {branch}: {card['title'][:60]}", branch], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True)
    if r.returncode:
        fl.git(repo, "merge", "--abort")
        return f"merge conflict, left unmerged: git -C \"{repo}\" merge --no-ff {branch}"
    if info.get("worktree"):
        fl.git(repo, "worktree", "remove", info["worktree"])
    return f"merged {branch} into {base} (local only, not pushed)"


# ---------------------------------------------------------------- prompts
def card_prompt(card, cwd, info):
    log = kb.log_path(card["id"])
    hist = log.read_text(encoding="utf-8") if log.exists() else "(none)"
    if len(hist) > 12000:
        hist = hist[:2000] + "\n...\n" + hist[-9000:]
    lines = [
        f"Card {card['id']} on the {card['board']} board: \"{card['title']}\"",
        f"Raw card text: {card['text']}",
        f"Project: {card.get('project_note') or '-'} (key {card.get('project') or '-'}) at {card.get('project_path') or '-'}",
        f"Vault project note: Projects/{card['project_note']}.md" if card.get("project_note") else "",
        f"Your working directory: {cwd}",
    ]
    if info.get("branch"):
        lines.append(f"Git: branch {info['branch']} in a worktree, base branch {info.get('base')} at {str(info.get('base_sha', ''))[:10]}.")
        if KIND == "coder":
            lines.append("Fresh worktrees have no node_modules / build output: install dependencies first if you need them.")
    if info.get("note"):
        lines.append(f"Note: {info['note']}")
    if KIND == "reviewer":
        lines.append(f"Original worker: @{card.get('worker')}. Card tagged #deploy: {card['deploy']}.")
    lines += ["", f"Card history (Agents/Cards log, includes {fl.OWNER}'s answers):", hist, "",
              "Do this card now. Second brain first, then the work. End with the FLEET_RESULT line."]
    return "\n".join(l for l in lines if l)


def has_commits(info):
    return bool(info.get("repo") and info.get("branch") and
                fl.git(info["repo"], "log", "--oneline", f"{info.get('base_sha', info.get('base'))}..{info['branch']}"))


def apply_result(card, res, info, sid):
    cid, st = card["id"], res.get("status", "failed")
    note = [f"**Status:** {st}", f"**Summary:** {res.get('summary', '').strip()}"]
    if res.get("question"):
        note.append(f"**Question for {fl.OWNER}:** {res['question']}")
    if res.get("notes_used"):
        note.append("**Notes used:** " + ", ".join(res["notes_used"]))
    note.append(f"Session: `{sid}` (continue it from the {NAME} chat)")
    add = ["#deploy"] if res.get("deploy") else []

    if st == "limit":
        back = {"reviewer": "Review"}.get(KIND, "Ready")
        finish(cid, back)
        append_log(cid, NAME, "Hit the subscription usage limit; card put back. " + res.get("summary", ""))
        notify(f"[{NAME}] usage limit", "Pausing 15 minutes. Card returned to " + back)
        return 15 * 60

    if KIND == "router":
        lane = {"done": "Done", "review": "Done", "blocked": "Blocked"}.get(st, "Blocked")
        finish(cid, lane, failed=st == "failed")
    elif KIND == "reviewer":
        if st in ("done", "review"):
            if card["deploy"]:
                finish(cid, "Deploy approval")
                note.append("Approved -> Deploy approval.")
            else:
                note.append("Approved. " + try_merge(card, info))
                finish(cid, "Done")
        elif st == "failed":
            finish(cid, "Ready", failed=True)
            note.append(f"Changes requested -> back to @{card.get('worker')}.")
        else:
            finish(cid, "Blocked")
    else:
        if st in ("review", "done"):
            lane = "Review" if (st == "review" or has_commits(info)) else ("Deploy approval" if res.get("deploy") else "Done")
            finish(cid, lane, add=add)
        elif st == "blocked":
            finish(cid, "Blocked", add=add)
        else:
            finish(cid, "Blocked", failed=True, add=add)
    append_log(cid, NAME, "\n".join(note))
    return 0


# ---------------------------------------------------------------- one card
def run_card(card) -> float:
    """Run one claimed card end to end. Returns seconds to wait before the next claim."""
    status("running", card)
    out("head", f"=== {card['id']}  [{card['board']}]  {card['title']}")
    try:
        cwd, info = prepare_cwd(card)
    except Exception as e:  # noqa: BLE001
        finish(card["id"], "Blocked", failed=True)
        append_log(card["id"], NAME, f"Could not prepare the working directory: {e}")
        out("fail", f"setup failed: {e}")
        return 0
    status("running", card, cwd)
    out("info", f"cwd: {cwd}")
    sid = str(uuid.uuid4())
    fl.save_session(NAME, sid, cwd, card["id"])
    raw = LOGS / f"{card['id']}-{int(time.time())}.jsonl"
    CTRL["interrupt"] = False
    try:
        result, other, _ = fl.stream_claude(fl.headless_args(NAME, session=sid, title=f"{NAME} {card['id']}"), cwd,
                                            fl.child_env(NAME), card_prompt(card, cwd, info), out, raw, HOLDER)
    except KeyboardInterrupt:
        CTRL["interrupt"] = True
        result, other = None, ""
        if HOLDER.get("proc"):
            HOLDER["proc"].terminate()
    if CTRL["interrupt"]:
        finish(card["id"], "Review" if KIND == "reviewer" else "Ready")
        append_log(card["id"], NAME, f"Run stopped by {fl.OWNER}; card put back.")
        out("warn", "stopped; card put back. Worker paused.")
        CTRL["paused"], CTRL["interrupt"] = True, False
        return 0
    res = fl.parse_result(result, other)
    kind = {"done": "ok", "review": "ok", "blocked": "warn"}.get(res.get("status"), "fail")
    out(kind, f"--- {res.get('status')}: {res.get('summary', '')[:400]}")
    if res.get("question"):
        out("warn", f"? {res['question']}")
    if SERVICE:
        emit({"t": "result", "card": card["id"], "status": res.get("status"), "summary": res.get("summary", ""),
              "question": res.get("question", ""), "ts": time.time()})
    return apply_result(card, res, info, sid)


# ---------------------------------------------------------------- terminal extras
def run_deployer_terminal(card, cwd, info):
    p = PROMPTS / f"deploy-{card['id']}.md"
    p.write_text(card_prompt(card, cwd, info) + f"\n\nYou are interactive: talk to {fl.OWNER}, ask before each step.", encoding="utf-8")
    sid = str(uuid.uuid4())
    fl.save_session(NAME, sid, cwd, card["id"])
    subprocess.call(fl.base_args(NAME) + ["--session-id", sid, "-n", f"deploy {card['id']}",
                                          f"Read {p} and start the deploy for that card."], cwd=cwd, env=fl.child_env(NAME))
    ans = input("Card: [d] deployed -> Done   [b] blocked   [Enter] leave in Deploy approval > ").strip().lower()
    lane = {"d": "Done", "b": "Blocked"}.get(ans, "Deploy approval")
    finish(card["id"], lane)
    append_log(card["id"], NAME, f"Deploy session `{sid}` ended -> {lane}.")


def chat_terminal(new=False):
    s = fl.load_session(NAME)
    cwd = s["cwd"] if s and Path(s["cwd"]).exists() else str(HOME)
    a = fl.base_args(NAME)
    if s and not new:
        a += ["--resume", s["sid"]]
    else:
        sid = str(uuid.uuid4())
        a += ["--session-id", sid, "-n", f"{NAME} chat"]
        fl.save_session(NAME, sid, cwd, None)
    subprocess.call(a, cwd=cwd, env=fl.child_env(NAME))


def banner():
    os.system("cls")
    print(f"{C['c']}{C['b']}{NAME}{C['x']}{C['c']}  ({KIND}, boards: {', '.join(W['boards'])}, model: {CFG['model']}){C['x']}")
    print(f"{C['dim']}" + ("[d] deploy next  " if KIND == "deployer" else "") + f"[c] chat  [n] new chat  [p] pause  [s] status  [q] quit{C['x']}")


# ---------------------------------------------------------------- loops
CMD_IN = None  # private, non-inheritable copy of the app's command pipe (service mode)


def detach_stdin():
    """Service mode: keep the app's command pipe for ourselves and give every child process NUL as stdin.

    Child programs inherit the worker's stdin. When it is the app's pipe and stdin_reader is blocked reading it,
    Windows serialises handle queries on that pipe, so programs that probe stdin at startup (Git for Windows,
    MSYS tools) hang forever. With NUL as the inherited stdin, nothing can block on our pipe.
    """
    global CMD_IN
    fd = os.dup(0)
    os.set_inheritable(fd, False)
    CMD_IN = os.fdopen(fd, "r", encoding="utf-8", errors="replace")
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    if os.name == "nt":
        import ctypes
        import msvcrt
        ctypes.windll.kernel32.SetStdHandle(-10, msvcrt.get_osfhandle(0))  # STD_INPUT_HANDLE -> NUL
    sys.stdin = open(os.devnull, "r")


def stdin_reader():
    for line in (CMD_IN or sys.stdin):
        try:
            cmd = json.loads(line).get("cmd")
        except json.JSONDecodeError:
            continue
        if cmd == "pause":
            CTRL["paused"] = True
        elif cmd == "resume":
            CTRL["paused"] = False
        elif cmd == "interrupt":
            CTRL["interrupt"] = True
            if HOLDER.get("proc"):
                HOLDER["proc"].terminate()
        elif cmd == "quit":
            CTRL["quit"] = True
            if HOLDER.get("proc"):
                CTRL["interrupt"] = True
                HOLDER["proc"].terminate()
        status("paused" if CTRL["paused"] else "idle")
    CTRL["quit"] = True  # app went away


def service_loop():
    if KIND == "deployer":
        out("info", "cf-deployer is run on demand by the app (Deploys page).")
        return
    threading.Thread(target=stdin_reader, daemon=True).start()
    status("idle")
    wait_until, last = 0.0, 0.0
    while not CTRL["quit"]:
        if CTRL["paused"] or time.time() < wait_until or time.time() - last < CFG["poll_seconds"]:
            time.sleep(0.3)
            continue
        last = time.time()
        try:
            card = claim(NAME)
        except SystemExit as e:
            out("warn", str(e))
            continue
        if card:
            wait_until = time.time() + run_card(card)
            status("paused" if CTRL["paused"] else "idle")


def terminal_loop():
    os.system("")
    banner()
    paused, wait_until, last = False, 0.0, 0.0
    while True:
        status("paused" if paused else "idle")
        if os.name == "nt" and msvcrt.kbhit():
            k = msvcrt.getwch().lower()
            if k == "q":
                return
            if k == "p":
                paused = not paused
                out("warn", "paused" if paused else "resumed")
            if k in ("c", "n"):
                chat_terminal(new=k == "n")
                banner()
            if k == "s":
                print(kb.status_text())
            if k == "d" and KIND == "deployer":
                card = claim(NAME)
                if card:
                    cwd, info = prepare_cwd(card)
                    run_deployer_terminal(card, cwd, info)
                banner()
            continue
        if KIND == "deployer" or paused or time.time() < wait_until or time.time() - last < CFG["poll_seconds"]:
            time.sleep(0.3)
            continue
        last = time.time()
        try:
            card = claim(NAME)
        except SystemExit as e:
            out("warn", str(e))
            continue
        if card:
            wait_until = time.time() + run_card(card)
            paused = paused or CTRL["paused"]
            CTRL["paused"] = False
            print(f"{C['dim']}[c] chat about this card  [n] new chat  [p] pause  [s] status  [q] quit{C['x']}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    holder = fl.acquire_lock(NAME, "service" if SERVICE else "terminal")
    if holder:
        msg = f"{NAME} is already running (pid {holder['pid']}, {holder.get('mode')}). Not starting a second copy."
        out("fail", msg)
        if not SERVICE:
            input("Press Enter to close.")
        sys.exit(2)
    atexit.register(fl.release_lock, NAME)
    if SERVICE:
        detach_stdin()
        service_loop()
    else:
        terminal_loop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
