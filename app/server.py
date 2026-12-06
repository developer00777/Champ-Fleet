#!/usr/bin/env python
"""Champ Fleet desktop app backend.

Serves the UI on http://127.0.0.1:8765 (opened in an Edge app window by launch.pyw), supervises the worker
processes (worker.py --service), streams their output, runs environment checks and drives human-approved deploys.
Security: binds to 127.0.0.1 only, checks the Host header (DNS-rebinding), and every POST needs the per-launch token.
"""
from __future__ import annotations

import collections
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP.parent))
import checks  # noqa: E402
import fleetlib as fl  # noqa: E402
import kb  # noqa: E402
from notify import LOG as ALERT_LOG  # noqa: E402
from notify import notify  # noqa: E402

PORT = 8765
TOKEN = secrets.token_urlsafe(24)
UI = APP / "ui"
CFG, HOME, STATE, VAULT = fl.CFG, fl.HOME, fl.STATE, fl.VAULT
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
OWNER = fl.OWNER
WSL_HOME = "/mnt/" + HOME.drive[0].lower() + HOME.as_posix()[2:]
PY = str(Path(sys.executable).with_name("python.exe")) if sys.executable.lower().endswith("pythonw.exe") else sys.executable
DEPLOYS = STATE / "deploys"
DEPLOYS.mkdir(exist_ok=True)
SERVER_LOG = STATE / "logs" / "app-server.log"


def log(msg):
    with SERVER_LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


# ================================================================ event bus (SSE)
class Bus:
    def __init__(self):
        self.clients: set[queue.Queue] = set()
        self.lock = threading.Lock()

    def sub(self):
        q = queue.Queue(maxsize=5000)
        with self.lock:
            self.clients.add(q)
        return q

    def unsub(self, q):
        with self.lock:
            self.clients.discard(q)

    def pub(self, ev: dict):
        ev.setdefault("ts", time.time())
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(ev)
                except queue.Full:
                    pass


BUS = Bus()


# ================================================================ worker supervisor
class WorkerProc:
    def __init__(self, name):
        self.name = name
        self.kind = CFG["workers"][name]["kind"]
        self.proc: subprocess.Popen | None = None
        self.state = "stopped"
        self.paused = False
        self.card = None
        self.cwd = None
        self.since = time.time()
        self.last = None
        self.console = collections.deque(maxlen=600)
        self.external = None  # {"pid":..,"mode":"terminal"} when run outside the app
        self.chatting = False

    def view(self):
        s = fl.load_session(self.name)
        return {"name": self.name, "kind": self.kind, "env": fl.worker_env(self.name), "boards": CFG["workers"][self.name]["boards"],
                "role": fl.role_line(self.name), "state": self.state, "paused": self.paused, "card": self.card, "cwd": self.cwd,
                "since": self.since, "last": self.last, "external": self.external, "chatting": self.chatting,
                "managed": self.proc is not None and self.proc.poll() is None,
                "session": {"sid": s["sid"][:8], "card": s.get("card")} if s else None}


class Supervisor:
    def __init__(self):
        self.w = {n: WorkerProc(n) for n in CFG["workers"]}
        self.lock = threading.Lock()

    def _push(self, wp: WorkerProc, kind, text):
        item = {"kind": kind, "text": text, "ts": time.time()}
        wp.console.append(item)
        BUS.pub({"type": "out", "worker": wp.name, **item})

    def changed(self, wp):
        BUS.pub({"type": "worker", "worker": wp.view()})

    def start(self, name):
        wp = self.w[name]
        if wp.kind == "deployer":
            return "cf-deployer runs on demand from the Deploys page"
        with self.lock:
            if wp.proc and wp.proc.poll() is None:
                return "already running"
            h = fl.lock_holder(name)
            if h or wp.external:
                return f"running outside the app (pid {(h or wp.external)['pid']}); close it there first"
            wp.proc = subprocess.Popen([PY, str(HOME / "worker.py"), name, "--service"], cwd=str(HOME), stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                       errors="replace", creationflags=NOWIN, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            wp.state, wp.since, wp.paused = "idle", time.time(), False
        threading.Thread(target=self._reader, args=(wp, wp.proc), daemon=True).start()
        self._push(wp, "info", "worker started by the app")
        self.changed(wp)
        return "started"

    def _reader(self, wp: WorkerProc, proc):
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                if line.strip():
                    self._push(wp, "info", line.strip()[:400])
                continue
            t = m.get("t")
            if t == "out":
                self._push(wp, m.get("kind", "text"), m.get("text", ""))
            elif t == "status":
                new_state = m.get("state", wp.state)
                if new_state != wp.state or m.get("card") != wp.card:
                    wp.since = time.time()
                wp.state, wp.paused, wp.card = new_state, bool(m.get("paused")), m.get("card")
                if m.get("cwd"):
                    wp.cwd = m["cwd"]
                self.changed(wp)
            elif t == "result":
                wp.last = {k: m.get(k) for k in ("card", "status", "summary", "question", "ts")}
                self.changed(wp)
        proc.wait()
        if wp.proc is proc:
            wp.state, wp.card, wp.since = "stopped", None, time.time()
            self._push(wp, "info", f"worker process exited (code {proc.returncode})")
            self.changed(wp)

    def send(self, name, cmd):
        wp = self.w[name]
        if not (wp.proc and wp.proc.poll() is None):
            return False
        try:
            wp.proc.stdin.write(json.dumps({"cmd": cmd}) + "\n")
            wp.proc.stdin.flush()
            return True
        except OSError:
            return False

    def stop(self, name, wait=10):
        wp = self.w[name]
        if not (wp.proc and wp.proc.poll() is None):
            return "not running"
        self.send(name, "quit")
        try:
            wp.proc.wait(wait)
        except subprocess.TimeoutExpired:
            wp.proc.terminate()
        return "stopped"

    def start_all(self):
        return {n: self.start(n) for n, wp in self.w.items() if wp.kind != "deployer"}

    def stop_all(self):
        threads = [threading.Thread(target=self.stop, args=(n,)) for n in self.w]
        [t.start() for t in threads]
        [t.join() for t in threads]

    def scan_external(self):
        """Find worker processes not started by the app (terminal panes from the old setup)."""
        ours = {wp.proc.pid for wp in self.w.values() if wp.proc and wp.proc.poll() is None}
        found = {}
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match 'worker\\.py' } | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                               timeout=30, creationflags=NOWIN)
            for line in r.stdout.splitlines():
                pid, _, cmdline = line.partition("|")
                m = re.search(r"worker\.py\"?\s+([a-z0-9-]+)", cmdline)
                if m and pid.strip().isdigit() and int(pid) not in ours and "--service" not in cmdline:
                    found[m.group(1)] = {"pid": int(pid), "mode": "terminal"}
        except Exception as e:  # noqa: BLE001
            log(f"scan_external failed: {e}")
        for n, wp in self.w.items():
            ext = found.get(n)
            if ext != wp.external:
                wp.external = ext
                if ext and wp.state == "stopped":
                    wp.state = "terminal"
                elif not ext and wp.state == "terminal":
                    wp.state = "stopped"
                self.changed(wp)


SUP = Supervisor()


# ================================================================ chat with a worker
def chat(name: str, text: str, new: bool):
    wp = SUP.w[name]
    if wp.state == "running":
        raise ValueError(f"{name} is busy on card {wp.card and wp.card['id']}. Wait, or stop the run first.")
    if wp.chatting:
        raise ValueError(f"{name} is already answering a message.")
    wp.chatting = True
    was_paused = wp.paused
    SUP.send(name, "pause")
    SUP.changed(wp)
    tfile = fl.CHATS / f"{name}.jsonl"

    def record(role, kind, txt):
        item = {"role": role, "kind": kind, "text": txt, "ts": time.time()}
        with tfile.open("a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
        BUS.pub({"type": "chat", "worker": name, **item})

    def go():
        try:
            s = fl.load_session(name)
            cwd = s["cwd"] if s and Path(s["cwd"]).exists() else str(HOME)
            if new or not s:
                sid = str(uuid.uuid4())
                a = fl.headless_args(name, session=sid, title=f"{name} chat")
                record("system", "info", f"new conversation in {cwd}")
            else:
                sid = s["sid"]
                a = fl.headless_args(name, resume=sid)
            record("user", "text", text)
            result, other, init = fl.stream_claude(a, cwd, fl.child_env(name), text,
                                                   lambda k, t: record("worker", k, t) if k != "info" else None)
            new_sid = (result or {}).get("session_id") or (init or {}).get("session_id") or sid
            fl.save_session(name, new_sid, cwd, s.get("card") if s and not new else None)
            if result is None or result.get("is_error"):
                record("system", "error", "the reply failed: " + ((result or {}).get("result") or other or "no output")[:300])
        except Exception as e:  # noqa: BLE001
            record("system", "error", f"chat failed: {e}")
        finally:
            wp.chatting = False
            if not was_paused:
                SUP.send(name, "resume")
            SUP.changed(wp)
            BUS.pub({"type": "chat_end", "worker": name})

    threading.Thread(target=go, daemon=True).start()


def chat_history(name, limit=300):
    p = fl.CHATS / f"{name}.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    return [json.loads(l) for l in lines if l.strip()]


# ================================================================ board helpers
def card_brief(b, lane, c):
    proj = kb.resolve_project(b.key, c)
    return {"id": c.id, "title": c.title, "board": b.key, "lane": lane, "worker": c.worker, "runner": c.runner,
            "project": proj, "project_note": CFG["projects"].get(proj, {}).get("note") if proj else None,
            "deploy": c.has("#deploy"), "failed": c.has("#failed")}


def boards_view():
    boards = kb.all_boards()
    if any(b.assigned for b in boards.values()):  # hand-typed cards got ids: persist them so they stay stable
        with kb.Lock():
            boards = kb.all_boards()
            for b in boards.values():
                if b.assigned:
                    b.save()
    out = {}
    for key, b in boards.items():
        out[key] = {"title": b.meta["title"], "file": b.meta["file"],
                    "lanes": {l: [card_brief(b, l, c) for c in b.lanes[l]["cards"]] for l in CFG["lanes"]}}
    return out, kb.running_count(boards)


def card_detail(cid):
    boards = kb.all_boards()
    b, lane, c = kb.find_any(cid, boards)
    j = kb.card_json(b, lane, c)
    p = kb.log_path(cid)
    j["log"] = p.read_text(encoding="utf-8") if p.exists() else ""
    j["log_file"] = str(p)
    j["obsidian"] = f"obsidian://open?vault={VAULT.name}&file=" + f"Agents/Cards/{cid}".replace("/", "%2F")
    return j


# ================================================================ docker + ports (cached)
CACHE = {"docker": [], "ports": [], "alerts": []}


def refresh_docker():
    try:
        r = subprocess.run(["docker", "ps", "-a", "--format", "{{json .}}"], capture_output=True, text=True, timeout=20, creationflags=NOWIN)
        projects = {}
        for line in r.stdout.splitlines():
            try:
                c = json.loads(line)
            except json.JSONDecodeError:
                continue
            labels = dict(kv.split("=", 1) for kv in c.get("Labels", "").split(",") if "=" in kv)
            p = labels.get("com.docker.compose.project", "(no compose project)")
            d = projects.setdefault(p, {"project": p, "dir": labels.get("com.docker.compose.project.working_dir"), "containers": []})
            d["containers"].append({"name": c["Names"], "state": c["State"], "status": c["Status"], "ports": c.get("Ports", "")})
        for d in projects.values():
            d["running"] = sum(1 for c in d["containers"] if c["state"] == "running")
            d["unhealthy"] = sum(1 for c in d["containers"] if "unhealthy" in c["status"])
        CACHE["docker"] = sorted(projects.values(), key=lambda d: (-d["running"], d["project"]))
        CACHE["docker_ok"] = r.returncode == 0
    except Exception as e:  # noqa: BLE001
        CACHE["docker_ok"] = False
        log(f"docker refresh failed: {e}")


KNOWN_PORTS = {4566: "AWS lab gateway", 8080: "DocChat API (AWS lab)", 8765: "Champ Fleet app", 8787: "wrangler dev",
               5173: "Vite dev server", 3000: "Next.js dev", 6379: "Redis", 27017: "MongoDB", 5432: "PostgreSQL", 5037: "adb server"}
INTERESTING = ("node", "workerd", "python", "java", "qemu", "adb", "com.docker", "wslrelay", "vpnkit", "docker", "dart", "emulator", "pythonw")


def refresh_ports():
    try:
        ns = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=20, creationflags=NOWIN).stdout
        tl = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20, creationflags=NOWIN).stdout
        names = {}
        for row in tl.splitlines():
            parts = [p.strip('"') for p in row.split('","')]
            if len(parts) >= 2 and parts[1].isdigit():
                names[int(parts[1])] = parts[0]
        seen, out = set(), []
        for line in ns.splitlines():
            f = line.split()
            if len(f) >= 5 and f[3] == "LISTENING":
                host, _, port = f[1].rpartition(":")
                port, pid = int(port), int(f[4])
                proc = names.get(pid, "?")
                if port in seen or port > 40000 or not (port in KNOWN_PORTS or any(k in proc.lower() for k in INTERESTING)):
                    continue
                seen.add(port)
                out.append({"port": port, "host": host, "pid": pid, "process": proc, "label": KNOWN_PORTS.get(port, "")})
        CACHE["ports"] = sorted(out, key=lambda d: d["port"])
    except Exception as e:  # noqa: BLE001
        log(f"ports refresh failed: {e}")


def docker_action(project, op):
    known = {d["project"]: d for d in CACHE["docker"]}
    if project not in known and project != "aws-local-lab":
        raise ValueError(f"unknown compose project {project}")
    if op not in ("up", "start", "stop", "restart"):
        raise ValueError("op must be up/start/stop/restart")
    if op == "up":
        wd = (known.get(project) or {}).get("dir") or CFG["projects"]["aws-lab"]["path"]
        cmd, cwd = ["docker", "compose", "-p", project, "up", "-d"], wd
    else:
        cmd, cwd = ["docker", "compose", "-p", project, op], None

    def go():
        BUS.pub({"type": "toast", "level": "info", "text": f"docker compose {op} {project}..."})
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=600, creationflags=NOWIN)
        ok = r.returncode == 0
        line = f"- {time.strftime('%Y-%m-%d %H:%M')} {op} {project} - from the Champ Fleet app ({'ok' if ok else 'failed'})\n"
        with (VAULT / "Agents" / "Environments.md").open("a", encoding="utf-8") as f:
            f.write(line)
        notify(f"Docker {op} {project}", "done" if ok else "failed: " + (r.stderr or r.stdout)[-200:], toast=False)
        refresh_docker()
        BUS.pub({"type": "toast", "level": "ok" if ok else "fail", "text": f"{op} {project}: {'done' if ok else 'failed'}"})
        time.sleep(4)
        run_checks(env="aws" if project == "aws-local-lab" else None)

    threading.Thread(target=go, daemon=True).start()


# ================================================================ environment checks
ENV: dict[str, dict] = {}
ENV_RUNNING: set[str] = set()
POOL = ThreadPoolExecutor(max_workers=6)


def _run_one(cid):
    try:
        res = checks.run_check(cid)
        ENV[cid] = res
        BUS.pub({"type": "env", "check": res})
    finally:
        ENV_RUNNING.discard(cid)
        BUS.pub({"type": "env_running", "ids": sorted(ENV_RUNNING)})


def run_checks(ids=None, env=None):
    todo = []
    for c in checks.REGISTRY:
        if ids is not None:
            if c["id"] not in ids:
                continue
        elif c["deep"] or (env and c["env"] != env):
            continue
        if c["id"] in ENV_RUNNING:
            continue
        ENV_RUNNING.add(c["id"])
        todo.append(c["id"])
    BUS.pub({"type": "env_running", "ids": sorted(ENV_RUNNING)})
    for cid in todo:
        POOL.submit(_run_one, cid)
    return todo


def fix_action(f):
    a = f.get("action")
    if a == "open":
        path = Path(f["path"]).resolve()
        roots = [HOME, VAULT, Path(CFG["worktree_root"])] + [Path(p["path"]) for p in CFG["projects"].values()]
        if not any(str(path).lower().startswith(str(r).lower()) for r in roots):
            raise ValueError("path is outside the fleet's folders")
        os.startfile(str(path))
        return "opened"
    if a == "docker":
        docker_action(f["project"], f["op"])
        return f"docker {f['op']} started"
    if a == "emulator":
        emu = Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk/emulator/emulator.exe"
        subprocess.Popen([str(emu), "-avd", fl.AVD, "-no-snapshot-save"], creationflags=NOWIN | 0x00000008,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Timer(60, lambda: run_checks(ids=["emulator"])).start()
        return "emulator starting (about a minute)"
    if a == "wsl-setup":
        def go():
            r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", WSL_HOME + "/wsl/setup-flutter.sh"],
                               capture_output=True, timeout=3600, creationflags=NOWIN)
            BUS.pub({"type": "toast", "level": "ok" if r.returncode == 0 else "fail", "text": "WSL Flutter setup finished"})
            run_checks(env="mobile")
        threading.Thread(target=go, daemon=True).start()
        return "WSL setup running"
    raise ValueError(f"unknown fix action {a}")


# ================================================================ deploys (plan by cf-deployer, steps approved by you)
OPT = r"(\s+(--env|-e|-c|--config)\s+[\w./\-]+)*"
ALLOW = [r"git merge --no-ff fleet/fl[a-z0-9]+", r"npm (ci|install)", r"npm run [\w:.\-]+",
         r"npx wrangler deploy(\s+--dry-run)?" + OPT, r"npx wrangler versions (upload|deploy)" + OPT,
         r"npx wrangler deployments list" + OPT, r"npx wrangler d1 migrations (list|apply) [\w\-]+ --remote" + OPT,
         r"npx opennextjs-cloudflare (build|deploy)", r"flutter build web(\s+--release)?"]
PLAN_RE = re.compile(r"FLEET_PLAN\s*(\{.*\})", re.S)
DEPLOY_LOCK = threading.Lock()


def dpath(cid):
    return DEPLOYS / f"{cid}.json"


def dload(cid):
    p = dpath(cid)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"card": cid, "plan": None, "steps": [], "planning": False}


def dsave(cid, d):
    dpath(cid).write_text(json.dumps(d, indent=1), encoding="utf-8")
    BUS.pub({"type": "deploy_state", "card": cid, "deploy": d})


def deploy_roots(card):
    roots = []
    if card.get("project_path"):
        roots.append(Path(card["project_path"]))
    wt = (card.get("side") or {}).get("worktree")
    if wt:
        roots.append(Path(wt))
    return roots


def validate_step(card, step):
    cmd = re.sub(r"\s+", " ", step.get("cmd", "")).strip()
    step["cmd"] = cmd
    cwd = Path(step.get("cwd") or card.get("project_path") or ".").resolve()
    step["cwd"] = str(cwd)
    if not any(str(cwd).lower().startswith(str(r.resolve()).lower()) for r in deploy_roots(card)):
        return False, "folder is outside this card's project/worktree"
    if not any(re.fullmatch(p, cmd) for p in ALLOW):
        return False, "not on the deploy allowlist; run it yourself if you really want it"
    m = re.fullmatch(r"npm run ([\w:.\-]+)", cmd)
    if m:
        pj = cwd / "package.json"
        scripts = json.loads(pj.read_text(encoding="utf-8")).get("scripts", {}) if pj.exists() else {}
        if m.group(1) not in scripts:
            return False, f"no script '{m.group(1)}' in {pj}"
        step["resolved"] = scripts[m.group(1)]
    return True, ""


def plan_deploy(cid):
    card = card_detail(cid)
    d = dload(cid)
    if d.get("planning"):
        raise ValueError("already planning")
    d.update(planning=True, plan=None, steps=[], error=None, progress=[])
    dsave(cid, d)
    cwd = (card.get("side") or {}).get("worktree") or card.get("project_path") or str(HOME)
    if not Path(cwd).exists():
        cwd = card.get("project_path") or str(HOME)
    side = card.get("side") or {}
    prompt = f"""Prepare a Cloudflare deploy PLAN for card {cid}: "{card['title']}".
Project: {card.get('project_note')} at {card.get('project_path')}. Reviewed work: branch {side.get('branch', '-')} in worktree {side.get('worktree', '-')}, base {side.get('base', '-')}.
Do NOT deploy or change anything: you only inspect and plan. {OWNER} approves and runs each step in the Champ Fleet app.
Inspect: git log/diff --stat base..branch, package.json scripts, wrangler config(s) and their envs, whether D1 migrations changed,
whether the main checkout is clean (git -C "{card.get('project_path')}" status --porcelain).
Allowed step commands (exact forms): git merge --no-ff fleet/<card> (cwd = main checkout, only if it is clean) | npm ci | npm install |
npm run <script> | npx wrangler deploy [--env X] [-c file] | npx wrangler versions upload|deploy [--env X] |
npx wrangler d1 migrations apply <DB> --remote [--env X] | npx wrangler deployments list [--env X] | npx opennextjs-cloudflare build|deploy | flutter build web.
Order: merge (or deploy straight from the worktree if the main checkout is dirty) -> install deps if node_modules is missing -> build
(e.g. flutter build web) -> remote migrations if they changed -> deploy to staging first when a staging env exists -> verify with
deployments list. Production is a separate, later step and only if the card asks for it. Use absolute Windows paths for cwd.
End with exactly one line:
FLEET_PLAN {{"summary": "...", "target": "staging|production|default", "risks": "...", "steps": [{{"label": "...", "cwd": "C:\\\\...", "cmd": "..."}}]}}"""

    def go():
        prog = []

        def on_item(kind, text):
            prog.append({"kind": kind, "text": text})
            BUS.pub({"type": "deploy_progress", "card": cid, "kind": kind, "text": text})

        try:
            result, other, _ = fl.stream_claude(fl.headless_args("cf-deployer", title=f"deploy plan {cid}"), cwd,
                                                fl.child_env("cf-deployer"), prompt, on_item)
            text = (result or {}).get("result") or ""
            m = None
            for m in PLAN_RE.finditer(text):
                pass
            plan = None
            if m:
                raw = m.group(1)
                for end in range(len(raw), 0, -1):
                    try:
                        plan = json.loads(raw[:end])
                        break
                    except json.JSONDecodeError:
                        continue
            d2 = dload(cid)
            d2["progress"] = prog[-80:]
            if not plan:
                d2.update(planning=False, error="cf-deployer did not return a plan. " + (text or other)[-400:])
            else:
                steps = []
                for s in plan.get("steps", [])[:12]:
                    ok, why = validate_step(card, s)
                    steps.append({**s, "allowed": ok, "why": why, "status": "pending"})
                d2.update(planning=False, plan={k: plan.get(k) for k in ("summary", "target", "risks")}, steps=steps, error=None)
            dsave(cid, d2)
            append_log(cid, "cf-deployer", "Deploy plan prepared in the Champ Fleet app: " + (plan or {}).get("summary", "no plan"))
        except Exception as e:  # noqa: BLE001
            d2 = dload(cid)
            d2.update(planning=False, error=f"planning failed: {e}")
            dsave(cid, d2)

    threading.Thread(target=go, daemon=True).start()


def append_log(cid, who, text):
    try:
        kb.append_log(cid, who, text)
    except Exception as e:  # noqa: BLE001
        log(f"append_log failed: {e}")


def run_step(cid, n):
    card = card_detail(cid)
    d = dload(cid)
    steps = d.get("steps") or []
    if n >= len(steps):
        raise ValueError("no such step")
    if any(s["status"] not in ("ok", "skipped") for s in steps[:n]):
        raise ValueError("run (or skip) the earlier steps first")
    s = steps[n]
    ok, why = validate_step(card, s)
    if not ok:
        raise ValueError(why)
    if s["status"] == "running" or not DEPLOY_LOCK.acquire(blocking=False):
        raise ValueError("a deploy step is already running")
    if s["cmd"].startswith("git merge"):
        repo = s["cwd"]
        if fl.git(repo, "status", "--porcelain"):
            DEPLOY_LOCK.release()
            raise ValueError("main checkout has uncommitted changes; can't merge safely")

    def go():
        try:
            s.update(status="running", started=time.time(), out=[])
            dsave(cid, d)
            env = dict(os.environ)
            env.pop("FLEET_WORKER", None)
            env["PATH"] = str(HOME / "wsl-bin") + os.pathsep + env.get("PATH", "")
            proc = subprocess.Popen(["cmd.exe", "/d", "/s", "/c", s["cmd"]], cwd=s["cwd"], env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
            lines = []
            for line in proc.stdout:
                line = line.rstrip()
                lines.append(line)
                BUS.pub({"type": "deploy_out", "card": cid, "step": n, "line": line[:500]})
            proc.wait()
            vid = None
            for l in lines:
                m = re.search(r"(?:Current )?Version ID:\s*([0-9a-f-]{8,})", l)
                if m:
                    vid = m.group(1)
            s.update(status="ok" if proc.returncode == 0 else "fail", exit=proc.returncode, ended=time.time(),
                     out=lines[-80:], version=vid)
            d["version"] = vid or d.get("version")
            dsave(cid, d)
            append_log(cid, OWNER, f"Ran deploy step {n + 1} `{s['cmd']}` -> exit {proc.returncode}" + (f", version {vid}" if vid else ""))
        finally:
            DEPLOY_LOCK.release()

    threading.Thread(target=go, daemon=True).start()


def finish_deploy(cid, result):
    card = card_detail(cid)
    d = dload(cid)
    if result == "done":
        kb.finish(cid, "Done")
        ran = [s for s in d.get("steps", []) if s["status"] == "ok"]
        with (VAULT / "Agents" / "Deployments.md").open("a", encoding="utf-8") as f:
            f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} {card.get('project_note')} · target {(d.get('plan') or {}).get('target', '?')} · "
                    f"card {cid} · {len(ran)} step(s) · version {d.get('version') or '-'}\n")
        append_log(cid, OWNER, "Deploy confirmed in the Champ Fleet app -> Done.")
    elif result == "blocked":
        kb.finish(cid, "Blocked")
        append_log(cid, OWNER, "Deploy blocked in the Champ Fleet app.")
    else:
        append_log(cid, OWNER, "Deploy postponed.")
    return result


# ================================================================ alerts: board watcher + alerts.log tail
MSG = {"Running": ("Started", "{who} on {board}: {title}"), "Blocked": ("Needs you", "{who} is blocked on {board}: {title}"),
       "Review": ("Ready for review", "{board}: {title}"), "Deploy approval": ("Deploy approval", "{board}: {title}"),
       "Done": ("Done", "{board}: {title}")}


def watcher():
    snap_file = STATE / "watch.json"
    prev = None
    while True:
        try:
            cur = {}
            for b in kb.all_boards().values():
                for lane, c in b.cards():
                    if c.id:
                        cur[c.id] = {"lane": lane, "board": b.key, "title": c.title[:80], "who": c.runner or c.worker or "orchestrator",
                                     "failed": c.has("#failed")}
            if prev is None:
                prev = json.loads(snap_file.read_text()) if snap_file.exists() else cur
            for cid, c in cur.items():
                old = prev.get(cid)
                if old and old["lane"] == c["lane"] and old["failed"] == c["failed"]:
                    continue
                if c["failed"] and (not old or not old["failed"]):
                    notify(f"FAILED [{c['board']}]", f"{c['who']}: {c['title']}")
                elif c["lane"] in MSG and (old or c["lane"] != "Done"):
                    t, body = MSG[c["lane"]]
                    notify(f"{t} [{c['board']}]", body.format(**c))
                BUS.pub({"type": "board"})
            prev = cur
            snap_file.write_text(json.dumps(cur))
        except SystemExit:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"watcher: {e}")
        time.sleep(4)


def parse_alert(line):
    m = re.match(r"(\d\d:\d\d:\d\d)\s{2}(.*?)\s{2}(.*)$", line)
    return {"time": m.group(1), "title": m.group(2), "body": m.group(3)} if m else {"time": "", "title": line, "body": ""}


def alert_tailer():
    pos = ALERT_LOG.stat().st_size if ALERT_LOG.exists() else 0
    if ALERT_LOG.exists():
        CACHE["alerts"] = [parse_alert(l) for l in ALERT_LOG.read_text(encoding="utf-8").splitlines()[-80:] if l.strip()]
    while True:
        try:
            if ALERT_LOG.exists() and ALERT_LOG.stat().st_size > pos:
                with ALERT_LOG.open(encoding="utf-8") as f:
                    f.seek(pos)
                    new = f.read()
                    pos = f.tell()
                for l in new.splitlines():
                    if l.strip():
                        a = parse_alert(l)
                        CACHE["alerts"] = (CACHE["alerts"] + [a])[-80:]
                        BUS.pub({"type": "alert", **a})
        except Exception as e:  # noqa: BLE001
            log(f"alert tailer: {e}")
        time.sleep(1.5)


def background():
    tick = 0
    while True:
        if tick % 5 == 0:
            refresh_docker()
            refresh_ports()
        if tick % 10 == 0:
            SUP.scan_external()
        tick += 1
        time.sleep(3)


# ================================================================ runs history
def runs(name):
    out = []
    for p in sorted((STATE / "logs" / name).glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]:
        status = None
        try:
            for line in p.read_text(encoding="utf-8").splitlines()[-4:]:
                if '"type":"result"' in line.replace(" ", ""):
                    status = fl.parse_result(json.loads(line), "").get("status")
        except (OSError, json.JSONDecodeError):
            pass
        out.append({"file": p.name, "card": p.name.split("-")[0], "at": p.stat().st_mtime, "size": p.stat().st_size, "status": status or "?"})
    return out


def run_detail(name, file):
    p = STATE / "logs" / name / Path(file).name
    items, res = [], None
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "result":
            res = fl.parse_result(ev, "")
        for k, t in fl.describe_event(ev):
            items.append({"kind": k, "text": t})
    return {"items": items[-800:], "result": res}


# ================================================================ HTTP
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        pass

    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def j(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"bad host", "text/plain")
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        try:
            if p in ("/", "/index.html"):
                html = (UI / "index.html").read_text(encoding="utf-8").replace("__FLEET_TOKEN__", TOKEN)
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'"})
            if p in ("/app.js", "/app.css", "/favicon.svg"):
                ctype = {"js": "text/javascript", "css": "text/css", "svg": "image/svg+xml"}[p.rsplit(".", 1)[1]]
                return self._send(200, (UI / p[1:]).read_bytes(), ctype + "; charset=utf-8")
            if p == "/api/stream":
                return self.stream()
            if p == "/api/state":
                boards, running = boards_view()
                return self.j({"fleet": {"model": CFG["model"], "max_parallel": CFG["max_parallel"], "running": running,
                                         "lanes": CFG["lanes"], "vault": str(VAULT), "home": str(HOME),
                                         "worktree_root": CFG.get("worktree_root", ""), "owner": OWNER},
                               "boards": boards, "workers": [wp.view() for wp in SUP.w.values()],
                               "projects": CFG["projects"], "docker": CACHE["docker"], "docker_ok": CACHE.get("docker_ok", True),
                               "ports": CACHE["ports"], "alerts": CACHE["alerts"][-60:],
                               "env": {"checks": list(ENV.values()), "running": sorted(ENV_RUNNING), "registry": checks.listing()},
                               "deploys": {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in DEPLOYS.glob("*.json")}})
            m = re.fullmatch(r"/api/card/(fl[a-z0-9]+)", p)
            if m:
                return self.j(card_detail(m.group(1)))
            m = re.fullmatch(r"/api/worker/([a-z0-9-]+)/(console|chat|runs|run|prompt)", p)
            if m and m.group(1) in SUP.w:
                name, what = m.groups()
                if what == "console":
                    return self.j(list(SUP.w[name].console))
                if what == "chat":
                    return self.j(chat_history(name))
                if what == "runs":
                    return self.j(runs(name))
                if what == "run":
                    return self.j(run_detail(name, q.get("file", [""])[0]))
                if what == "prompt":
                    return self.j({"role": fl.render((HOME / "agents" / f"{name}.md").read_text(encoding="utf-8"), name),
                                   "common": fl.render((HOME / "agents" / "_common.md").read_text(encoding="utf-8"), name)})
            m = re.fullmatch(r"/api/deploy/(fl[a-z0-9]+)", p)
            if m:
                return self.j(dload(m.group(1)))
            return self.j({"error": "not found"}, 404)
        except SystemExit as e:
            return self.j({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            return self.j({"error": str(e)}, 500)

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Fleet-Token") != TOKEN:
            return self._send(403, b'{"error":"forbidden"}')
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self.j({"error": "bad json"}, 400)
        p = urlparse(self.path).path
        try:
            return self.j(self.route_post(p, body) or {"ok": True})
        except (ValueError, SystemExit) as e:
            return self.j({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            return self.j({"error": str(e)}, 500)

    def route_post(self, p, b):
        if p == "/api/fleet/start":
            return {"result": SUP.start_all()}
        if p == "/api/fleet/stop":
            threading.Thread(target=SUP.stop_all, daemon=True).start()
            return {"result": "stopping"}
        if p == "/api/quit":
            def bye():
                SUP.stop_all()
                os._exit(0)
            threading.Thread(target=bye, daemon=True).start()
            return {"result": "quitting"}
        m = re.fullmatch(r"/api/worker/([a-z0-9-]+)/(start|stop|pause|resume|interrupt|chat)", p)
        if m and m.group(1) in SUP.w:
            name, op = m.groups()
            if op == "start":
                return {"result": SUP.start(name)}
            if op == "stop":
                threading.Thread(target=SUP.stop, args=(name,), daemon=True).start()
                return {"result": "stopping"}
            if op == "chat":
                text = (b.get("text") or "").strip()
                if not text:
                    raise ValueError("empty message")
                chat(name, text, bool(b.get("new")))
                return {"result": "sent"}
            if not SUP.send(name, op):
                raise ValueError(f"{name} is not running in the app")
            return {"result": op}
        if p == "/api/card":
            cid = kb.add_card(b["board"], b["title"], b.get("worker") or None, b.get("proj") or None, bool(b.get("deploy")),
                              b.get("lane") or "Ready", b.get("note") or None, None, OWNER)
            BUS.pub({"type": "board"})
            return {"id": cid}
        m = re.fullmatch(r"/api/card/(fl[a-z0-9]+)/(move|answer|comment)", p)
        if m:
            cid, op = m.groups()
            if op == "move":
                if b["lane"] not in CFG["lanes"]:
                    raise ValueError("bad lane")
                kb.finish(cid, b["lane"], assign=b.get("worker"))
                append_log(cid, OWNER, f"Moved to **{b['lane']}**" + (f", assigned to @{b['worker']}" if b.get("worker") else "") + " (Champ Fleet app).")
            elif op == "answer":
                append_log(cid, OWNER, "**Answer:** " + b["text"].strip())
                if b.get("requeue", True):
                    kb.finish(cid, "Ready")
            else:
                append_log(cid, OWNER, b["text"].strip())
            BUS.pub({"type": "board"})
            return {"result": op}
        if p == "/api/env/check":
            return {"started": run_checks(ids=b.get("ids"), env=b.get("env"))}
        if p == "/api/fix":
            return {"result": fix_action(b)}
        m = re.fullmatch(r"/api/docker/([\w.\-]+)/(up|start|stop|restart)", p)
        if m:
            docker_action(*m.groups())
            return {"result": "started"}
        m = re.fullmatch(r"/api/deploy/(fl[a-z0-9]+)/(plan|finish)", p)
        if m:
            cid, op = m.groups()
            if op == "plan":
                plan_deploy(cid)
                return {"result": "planning"}
            return {"result": finish_deploy(cid, b.get("result", "later"))}
        m = re.fullmatch(r"/api/deploy/(fl[a-z0-9]+)/step/(\d+)/(run|skip)", p)
        if m:
            cid, n, op = m.group(1), int(m.group(2)), m.group(3)
            if op == "run":
                run_step(cid, n)
            else:
                d = dload(cid)
                d["steps"][n]["status"] = "skipped"
                dsave(cid, d)
                append_log(cid, OWNER, f"Skipped deploy step {n + 1} `{d['steps'][n]['cmd']}`.")
            return {"result": op}
        if p == "/api/open":
            return {"result": fix_action({"action": "open", "path": b["path"]})}
        raise ValueError("unknown endpoint")

    def stream(self):
        q = BUS.sub()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=15)
                    self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False, default=str).encode("utf-8") + b"\n\n")
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            BUS.unsub(q)


def main():
    sys.stdout = sys.stdout or open(os.devnull, "w")
    sys.stderr = sys.stderr or open(os.devnull, "w")
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    log(f"server up on {PORT} (pid {os.getpid()})")
    for target in (watcher, alert_tailer, background):
        threading.Thread(target=target, daemon=True).start()
    SUP.scan_external()
    if CFG.get("app", {}).get("autostart", False):
        threading.Thread(target=SUP.start_all, daemon=True).start()
    run_checks()
    srv.serve_forever()


if __name__ == "__main__":
    main()
