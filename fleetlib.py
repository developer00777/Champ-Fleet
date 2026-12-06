"""Shared helpers for Champ Fleet: used by worker.py (terminal or service mode) and the desktop app (app/server.py)."""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

HOME = Path(__file__).resolve().parent
if not (HOME / "fleet.json").exists():
    raise SystemExit("Champ Fleet: fleet.json is missing. Copy fleet.example.json to fleet.json and fill in your paths "
                     "(or run install.ps1).")
CFG = json.loads((HOME / "fleet.json").read_text(encoding="utf-8"))
OWNER = CFG.get("owner", "the owner")
AVD = CFG.get("android_avd", "champ_pixel")
VAULT = Path(CFG["vault"])
STATE = HOME / "state"
SESS = STATE / "sessions"
LOCKS = STATE / "locks"
CHATS = STATE / "chats"
for _d in (STATE, SESS, LOCKS, CHATS, STATE / "prompts", STATE / "logs"):
    _d.mkdir(parents=True, exist_ok=True)

RESULT_RE = re.compile(r"FLEET_RESULT\s*(\{.*\})", re.S)
LIMIT_RE = re.compile(r"(usage limit|rate.?limit|limit reached|429|overloaded)", re.I)

ENV_OF_BOARD = {"aws": "aws", "mobile": "mobile", "web": "web"}


def worker_env(name: str) -> str:
    """Which environment a worker belongs to: aws | mobile | web | core (multi-board workers)."""
    boards = CFG["workers"][name]["boards"]
    return boards[0] if len(boards) == 1 else "core"


def role_line(name: str) -> str:
    """First sentence of the worker's role prompt, for UI display."""
    p = HOME / "agents" / f"{name}.md"
    if not p.exists():
        return ""
    lines = [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    return lines[0][:220] if lines else ""


# ---------------------------------------------------------------- claude invocation
def claude_bin() -> str:
    exe = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    return str(exe) if exe.exists() else (shutil.which("claude") or "claude")


def child_env(name: str) -> dict:
    env = dict(os.environ, FLEET_WORKER=name, PYTHONIOENCODING="utf-8")
    # flutter/dart come from WSL via shims: Smart App Control blocks the unsigned Windows Flutter SDK.
    la = Path(os.environ.get("LOCALAPPDATA", ""))
    extra = [str(HOME / "wsl-bin"), str(la / "Android/Sdk/platform-tools"), str(la / "Android/Sdk/emulator"),
             r"C:\Program Files\Amazon\AWSCLIV2"]
    path = [p for p in env.get("PATH", "").split(os.pathsep) if "dev\\flutter" not in p.lower().replace("/", "\\")]
    env["PATH"] = os.pathsep.join([p for p in extra if Path(p).exists()] + path)
    env.update(AWS_ENDPOINT_URL="http://127.0.0.1:4566", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
               AWS_DEFAULT_REGION="us-east-1", AWS_REGION="us-east-1")
    env.pop("AWS_PROFILE", None)
    env.pop("ANTHROPIC_API_KEY", None)  # always the subscription login, never an API key
    return env


def render(text: str, worker: str | None = None) -> str:
    """Fill the placeholders used in agents/*.md and settings.template.json from fleet.json."""
    rep = {"{HOME}": str(HOME), "{HOME_POSIX}": HOME.as_posix(), "{VAULT}": str(VAULT),
           "{WORKTREES}": str(CFG.get("worktree_root", "")), "{owner}": OWNER, "{avd}": AVD}
    if worker:
        rep["{worker}"] = worker
    for key, p in CFG["projects"].items():
        rep["{project:" + key + "}"] = p["path"]
    for k, v in rep.items():
        text = text.replace(k, v)
    return text


def settings_file() -> str:
    """settings.json (hooks with absolute paths) is generated from settings.template.json; it is git-ignored."""
    out = HOME / "settings.json"
    txt = render((HOME / "settings.template.json").read_text(encoding="utf-8"))
    if not out.exists() or out.read_text(encoding="utf-8") != txt:
        out.write_text(txt, encoding="utf-8")
    return str(out)


def system_prompt_file(name: str) -> str:
    common = (HOME / "agents/_common.md").read_text(encoding="utf-8")
    role = (HOME / f"agents/{name}.md").read_text(encoding="utf-8")
    p = STATE / "prompts" / f"{name}.md"
    p.write_text(render(common + "\n\n" + role, name), encoding="utf-8")
    return str(p)


def base_args(name: str) -> list[str]:
    return [claude_bin(), "--model", CFG["model"], "--settings", settings_file(),
            "--append-system-prompt-file", system_prompt_file(name),
            "--add-dir", str(VAULT), "--add-dir", str(HOME)]


def headless_args(name: str, session: str | None = None, resume: str | None = None, title: str | None = None) -> list[str]:
    a = base_args(name) + ["-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "dontAsk"]
    if resume:
        a += ["--resume", resume]
    else:
        a += ["--session-id", session or str(uuid.uuid4())]
    if title:
        a += ["-n", title]
    return a


def describe_event(ev: dict) -> list[tuple[str, str]]:
    """Turn one stream-json event into display items (kind, text)."""
    out = []
    t = ev.get("type")
    if t == "system" and ev.get("subtype") == "init":
        auth = "subscription" if ev.get("apiKeySource") == "none" else f"API key ({ev.get('apiKeySource')})"
        out.append(("info", f"session {str(ev.get('session_id', ''))[:8]} · {ev.get('model')} · {auth}"))
    elif t == "assistant":
        for part in ev.get("message", {}).get("content", []):
            if part.get("type") == "text" and part["text"].strip():
                txt = RESULT_RE.sub("", part["text"]).strip()
                if txt:
                    out.append(("text", txt))
            elif part.get("type") == "tool_use":
                i = part.get("input", {}) or {}
                arg = i.get("command") or i.get("file_path") or i.get("pattern") or i.get("url") or i.get("description") or ""
                arg = str(arg).splitlines()[0][:220] if arg else ""
                out.append(("tool", f"{part.get('name')}: {arg}"))
    elif t == "user":
        content = ev.get("message", {}).get("content")
        for part in content if isinstance(content, list) else []:
            if isinstance(part, dict) and part.get("type") == "tool_result" and part.get("is_error"):
                c = part.get("content")
                c = c if isinstance(c, str) else json.dumps(c)[:400]
                out.append(("error", c.strip()[:400]))
    return out


def stream_claude(args, cwd, env, prompt, on_item, raw_path=None, holder=None):
    """Run claude headless, feeding `prompt` on stdin. Calls on_item(kind, text) live.
    Returns (result_event | None, non-json output, init_event | None)."""
    raw = open(raw_path, "w", encoding="utf-8") if raw_path else None
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if holder is not None:
        holder["proc"] = proc
    proc.stdin.write(prompt)
    proc.stdin.close()
    result, init, other = None, None, []
    try:
        for line in proc.stdout:
            if raw:
                raw.write(line)
                raw.flush()
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                if line.strip():
                    other.append(line.strip())
                    on_item("info", line.strip()[:300])
                continue
            if ev.get("type") == "result":
                result = ev
                continue
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                init = ev
            for kind, text in describe_event(ev):
                on_item(kind, text)
        proc.wait()
    finally:
        if raw:
            raw.close()
        if holder is not None:
            holder.pop("proc", None)
    return result, "\n".join(other), init


def parse_result(result, other):
    text = (result or {}).get("result") or ""
    if result is None or result.get("is_error"):
        blob = text + " " + other + " " + json.dumps(result or {})
        if LIMIT_RE.search(blob):
            return {"status": "limit", "summary": (text or other)[:300]}
        return {"status": "failed", "summary": f"claude run errored: {(text or other)[:400]}"}
    m = None
    for m in RESULT_RE.finditer(text):
        pass
    if not m:
        return {"status": "blocked", "summary": text[-600:], "question": "Worker ended without a FLEET_RESULT line; read the summary and decide."}
    raw = m.group(1)
    for end in range(len(raw), 0, -1):  # tolerate trailing text after the JSON
        try:
            return json.loads(raw[:end])
        except json.JSONDecodeError:
            continue
    return {"status": "blocked", "summary": text[-600:], "question": "Could not parse FLEET_RESULT."}


# ---------------------------------------------------------------- sessions
def load_session(name: str) -> dict | None:
    p = SESS / f"{name}.json"
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except json.JSONDecodeError:
        return None


def save_session(name: str, sid: str, cwd: str, card: str | None):
    (SESS / f"{name}.json").write_text(json.dumps({"sid": sid, "cwd": cwd, "card": card}))


# ---------------------------------------------------------------- git
def git(path, *a, check=False):
    r = subprocess.run(["git", "-C", str(path), *a], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(a)}: {r.stderr.strip()}")
    return r.stdout.strip() if r.returncode == 0 else None


# ---------------------------------------------------------------- single-instance locks
def pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def lock_holder(name: str) -> dict | None:
    p = LOCKS / f"{name}.json"
    try:
        d = json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    return d if pid_alive(d.get("pid", 0)) else None


def acquire_lock(name: str, mode: str) -> dict | None:
    """Returns None on success, or the holder dict if another live process runs this worker."""
    h = lock_holder(name)
    if h and h.get("pid") != os.getpid():
        return h
    (LOCKS / f"{name}.json").write_text(json.dumps({"pid": os.getpid(), "mode": mode, "started": time.time()}))
    return None


def release_lock(name: str):
    p = LOCKS / f"{name}.json"
    try:
        if json.loads(p.read_text()).get("pid") == os.getpid():
            p.unlink()
    except (FileNotFoundError, json.JSONDecodeError):
        pass
