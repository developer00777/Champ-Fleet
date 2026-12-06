"""Environment health checks for the Champ Fleet desktop app.

Each check returns {"status": ok|warn|fail|info, "detail": str, "fix": {...}|None, "items": [...]|None}.
Quick checks run on "Re-check"; deep checks (builds, tests, smoke test) only when clicked.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fleetlib as fl  # noqa: E402

CFG, HOME, VAULT = fl.CFG, fl.HOME, fl.VAULT
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LA = Path(os.environ.get("LOCALAPPDATA", ""))
SDK = LA / "Android" / "Sdk"
MOBILE = Path(CFG["projects"]["mobile"]["path"])
AWS_LAB = Path(CFG["projects"]["aws-lab"]["path"])
WSL = ["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c"]
WSL_ENV = '. "$HOME/.champ-fleet-env" 2>/dev/null; '


def run(cmd, timeout=30, cwd=None, env=None, shell=False):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, shell=shell, capture_output=True, timeout=timeout, creationflags=NOWIN)
        out = (r.stdout or b"") + (r.stderr or b"")
        txt = out.decode("utf-8", "replace").replace("\x00", "")
        return r.returncode, txt.strip()
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout}s"
    except FileNotFoundError as e:
        return -2, f"not found: {e.filename}"


def http(url, timeout=4):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001
        return None


def R(status, detail, fix=None, items=None):
    return {"status": status, "detail": detail, "fix": fix, "items": items}


def tail(txt, n=6):
    return "\n".join([l for l in txt.splitlines() if l.strip()][-n:])


REGISTRY: list[dict] = []


def check(cid, env, title, deep=False, explain=""):
    def deco(fn):
        REGISTRY.append({"id": cid, "env": env, "title": title, "deep": deep, "explain": explain, "fn": fn})
        return fn
    return deco


# ============================================================== core
@check("claude", "core", "Claude Code installed", explain="Every worker is a Claude Code session.")
def _claude():
    code, txt = run([fl.claude_bin(), "--version"], 20)
    return R("ok", txt.splitlines()[0]) if code == 0 else R("fail", txt or "claude.exe not found")


@check("auth", "core", "Runs on your Claude subscription", explain="Workers must use your claude.ai login, never an API key.")
def _auth():
    code, txt = run([fl.claude_bin(), "auth", "status", "--json"], 25)
    try:
        d = json.loads(txt[txt.index("{"):])
    except (ValueError, json.JSONDecodeError):
        return R("fail", "could not read `claude auth status`: " + txt[:200])
    if not d.get("loggedIn"):
        return R("fail", "Not logged in. Run `claude auth login` in a terminal.")
    plan = d.get("subscriptionType") or d.get("planTier") or "?"
    exp = (d.get("loginExpiresAt") or "")[:10]
    detail = f"claude.ai login · plan: {plan}" + (f" · login renews by {exp}" if exp else "")
    if d.get("authMethod") != "claude.ai":
        return R("warn", f"auth method is {d.get('authMethod')}, not the claude.ai subscription login")
    if os.environ.get("ANTHROPIC_API_KEY"):
        detail += " · ANTHROPIC_API_KEY is set in your environment, but workers strip it"
    return R("ok", detail)


@check("lastrun", "core", "Last worker run used Sonnet on the subscription", explain="Read from the newest worker log.")
def _lastrun():
    logs = sorted((HOME / "state" / "logs").glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in logs[:10]:
        try:
            with p.open(encoding="utf-8") as f:
                for line in f:
                    if '"subtype":"init"' in line.replace(" ", ""):
                        ev = json.loads(line)
                        src = ev.get("apiKeySource")
                        when = time.strftime("%d %b %H:%M", time.localtime(p.stat().st_mtime))
                        d = f"{p.parent.name} · {ev.get('model')} · {'subscription' if src == 'none' else 'API key: ' + str(src)} · {when}"
                        ok = src == "none" and "sonnet" in str(ev.get("model"))
                        return R("ok" if ok else "warn", d)
        except (OSError, json.JSONDecodeError):
            continue
    return R("info", "No worker runs logged yet.")


@check("vault", "core", "Obsidian second brain and boards", explain="Boards, card logs and decisions live in the vault.")
def _vault():
    missing = [b["file"] for b in CFG["boards"].values() if not (VAULT / b["file"]).exists()]
    if not VAULT.exists():
        return R("fail", f"vault not found at {VAULT}")
    if missing:
        return R("fail", "missing boards: " + ", ".join(missing))
    cards = len(list((VAULT / "Agents" / "Cards").glob("*.md")))
    return R("ok", f"{VAULT.name} vault · 3 env boards · {cards} card logs", {"label": "Open vault folder", "action": "open", "path": str(VAULT)})


@check("guard", "core", "Safety guard blocks risky commands", explain="A hook on every worker session; tested with sample commands.")
def _guard():
    cases = [("web-backend", "npx wrangler deploy", "deny"), ("web-backend", "npx wrangler deploy --dry-run", "allow"),
             ("web-backend", "git push origin main", "deny"), ("aws-infra", "docker compose down -v", "deny"),
             ("cf-deployer", "npm run deploy:staging", "ask"), ("web-qa", "npm test", "allow")]
    bad = []
    for w, cmd, want in cases:
        r = subprocess.run([sys.executable, str(HOME / "guard.py")], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}),
                           capture_output=True, text=True, env=dict(os.environ, FLEET_WORKER=w), creationflags=NOWIN)
        got = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout.strip() else "allow"
        if got != want:
            bad.append(f"{w}: `{cmd}` -> {got} (expected {want})")
    return R("fail", "; ".join(bad)) if bad else R("ok", f"{len(cases)}/{len(cases)} sample commands handled correctly (deploys denied, dev allowed)")


@check("disk", "core", "Free disk space on C:", explain="Builds, Docker and emulators need room.")
def _disk():
    free = shutil.disk_usage("C:\\").free / 1e9
    st = "ok" if free > 20 else "warn" if free > 8 else "fail"
    return R(st, f"{free:.1f} GB free" + ("" if st == "ok" else " · below 20 GB, large builds may fail"))


@check("ram", "core", "Memory", explain="WSL gets about half of RAM; Gradle and the emulator are hungry.")
def _ram():
    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                    ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
    m = MS(); m.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    tot, av = m.ullTotalPhys / 2**30, m.ullAvailPhys / 2**30
    return R("ok" if av > 3 else "warn", f"{av:.1f} GB free of {tot:.0f} GB")


@check("docker", "core", "Docker engine", explain="Runs the AWS lab and other dockerised apps.")
def _docker():
    code, txt = run(["docker", "info", "--format", "{{.ServerVersion}}"], 20)
    return R("ok", f"Docker {txt}") if code == 0 else R("fail", "Docker is not running. Start Docker Desktop.")


@check("sac", "core", "Windows Smart App Control", explain="Explains why Flutter runs inside WSL.")
def _sac():
    code, txt = run(["reg", "query", r"HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy", "/v", "VerifiedAndReputablePolicyState"], 10)
    m = re.search(r"0x(\d+)", txt)
    state = {"0": "off", "1": "on (enforcing)", "2": "evaluation"}.get(m.group(1) if m else "", "unknown")
    return R("info", f"{state} · blocks unsigned binaries like the Windows Flutter SDK, so Flutter runs in WSL")


# ============================================================== AWS
def compose_ps(project):
    code, txt = run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}", "--format", "{{json .}}"], 20)
    rows = []
    for line in txt.splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


@check("aws-repo", "aws", "Project folder and git", explain="aws-local-lab, the emulator stack the AWS workers own.")
def _awsrepo():
    if not AWS_LAB.exists():
        return R("fail", f"{AWS_LAB} not found")
    br = fl.git(AWS_LAB, "rev-parse", "--abbrev-ref", "HEAD")
    dirty = len((fl.git(AWS_LAB, "status", "--porcelain") or "").splitlines())
    return R("ok" if br else "warn", f"branch {br or '-'} · {dirty} uncommitted change(s)", {"label": "Open folder", "action": "open", "path": str(AWS_LAB)})


@check("aws-stack", "aws", "Lab containers", explain="moto, Bedrock emulator, gateway, API and worker.")
def _awsstack():
    rows = compose_ps("aws-local-lab")
    if not rows:
        return R("fail", "stack not created", {"label": "Start stack", "action": "docker", "project": "aws-local-lab", "op": "up"})
    items = [{"name": re.sub(r"-\d+$", "", r["Names"].replace("aws-local-lab-", "")), "state": r["State"], "status": r["Status"]} for r in rows]
    down = [i for i in items if i["state"] != "running" or "unhealthy" in i["status"]]
    if down:
        return R("fail", f"{len(down)} of {len(items)} not healthy", {"label": "Start stack", "action": "docker", "project": "aws-local-lab", "op": "start"}, items)
    return R("ok", f"{len(items)} containers running", None, items)


@check("aws-gateway", "aws", "Emulator endpoint 127.0.0.1:4566", explain="Every AWS SDK/CLI call goes here.")
def _awsgw():
    code = http("http://127.0.0.1:4566/")
    if code is None:
        return R("fail", "no answer on 127.0.0.1:4566 (containers may be up but Docker port forwarding is broken)",
                 {"label": "Restart stack", "action": "docker", "project": "aws-local-lab", "op": "restart"})
    return R("ok", f"answering (HTTP {code})")


@check("aws-api", "aws", "DocChat API 127.0.0.1:8080", explain="The demo app running on the emulated AWS.")
def _awsapi():
    code = http("http://127.0.0.1:8080/healthz")
    if code == 200:
        return R("ok", "healthz OK")
    return R("fail", f"healthz {'HTTP ' + str(code) if code else 'unreachable'}",
             {"label": "Restart stack", "action": "docker", "project": "aws-local-lab", "op": "restart"})


@check("aws-cli", "aws", "AWS CLI against the emulator", explain="Dummy keys, local endpoint only.")
def _awscli():
    exe = shutil.which("aws") or r"C:\Program Files\Amazon\AWSCLIV2\aws.exe"
    env = fl.child_env("aws-qa")
    code, txt = run([exe, "s3", "ls"], 25, env=env)
    if code == -2:
        return R("fail", "AWS CLI not installed")
    if code != 0:
        return R("fail", "s3 ls failed: " + tail(txt, 2))
    n = len([l for l in txt.splitlines() if l.strip()])
    return R("ok", f"s3 ls OK · {n} bucket(s) in the emulator")


@check("aws-smoke", "aws", "Lab smoke test", deep=True, explain="tests/smoke_test.py inside the api container (about 20 s).")
def _awssmoke():
    code, txt = run(["docker", "compose", "-p", "aws-local-lab", "exec", "-T", "api", "python", "/lab/tests/smoke_test.py"], 180)
    m = re.search(r"(\d+)\s+passed.*?(\d+)\s+failed", txt, re.S | re.I)
    summary = f"{m.group(1)} passed, {m.group(2)} failed" if m else tail(txt, 3)
    return R("ok" if code == 0 else "fail", summary)


# ============================================================== Mobile
def wsl(cmd, timeout=40):
    return run(WSL + [WSL_ENV + cmd], timeout)


@check("wsl", "mobile", "WSL Ubuntu", explain="Flutter's Linux SDK runs here.")
def _wsl():
    code, txt = wsl("lsb_release -ds; free -g | awk '/Mem/{print $2\" GB RAM\"}'", 30)
    return R("ok", txt.replace("\n", " · ")) if code == 0 else R("fail", "WSL not reachable: " + txt[:200])


@check("flutter", "mobile", "Flutter (Linux SDK in WSL)", explain="Used through the flutter/dart shims in champ-fleet\\wsl-bin.")
def _flutter():
    code, txt = wsl("flutter --version --machine 2>/dev/null", 90)
    try:
        d = json.loads(txt[txt.index("{"):])
        shims = all((HOME / "wsl-bin" / f).exists() for f in ("flutter", "flutter.cmd", "dart", "dart.cmd"))
        return R("ok" if shims else "warn", f"Flutter {d.get('frameworkVersion')} · Dart {d.get('dartSdkVersion', '').split()[0]}" + ("" if shims else " · shims missing"))
    except (ValueError, json.JSONDecodeError):
        return R("fail", "flutter not working in WSL: " + tail(txt, 2), {"label": "Re-run WSL setup", "action": "wsl-setup"})


@check("android-wsl", "mobile", "Android SDK + JDK in WSL", explain="Builds APKs inside WSL.")
def _androidwsl():
    code, txt = wsl('ls "$ANDROID_HOME/platforms" "$ANDROID_HOME/build-tools" 2>&1 | tr "\\n" " "; echo; java -version 2>&1 | head -1', 30)
    ok = code == 0 and "android-" in txt and "version" in txt
    return R("ok" if ok else "fail", re.sub(r"\s+", " ", txt)[:200])


@check("emulator", "mobile", "Android emulator (Windows)", explain="Google-signed, allowed by Smart App Control.")
def _emulator():
    code, txt = run([str(SDK / "emulator" / "emulator.exe"), "-list-avds"], 20)
    if code != 0 or fl.AVD not in txt:
        return R("fail", f"AVD {fl.AVD} not found")
    c2, dev = run([str(SDK / "platform-tools" / "adb.exe"), "devices"], 15)
    running = [l.split()[0] for l in dev.splitlines()[1:] if l.strip().endswith("device")]
    if running:
        return R("ok", f"{fl.AVD} ready · running: {', '.join(running)}")
    return R("info", f"{fl.AVD} installed, not running", {"label": "Start emulator", "action": "emulator"})


@check("mobile-repo", "mobile", "champ_mobile project", explain="Flutter app + Cloudflare Worker backend.")
def _mobilerepo():
    if not MOBILE.exists():
        return R("fail", f"{MOBILE} not found")
    br = fl.git(MOBILE, "rev-parse", "--abbrev-ref", "HEAD")
    gp = (MOBILE / "android" / "gradle.properties").read_text(encoding="utf-8") if (MOBILE / "android" / "gradle.properties").exists() else ""
    m = re.search(r"-Xmx(\d+)[gG]", gp)
    fix = {"label": "Open folder", "action": "open", "path": str(MOBILE)}
    if m and int(m.group(1)) > 3:
        return R("warn", f"branch {br} · Gradle allowed {m.group(1)} GB but WSL has ~7 GB: APK builds can crash WSL. "
                         "Cap org.gradle.jvmargs at -Xmx3G in android/gradle.properties.", fix)
    return R("ok", f"branch {br}", fix)


def flutter_in_mobile(sub, timeout):
    return run(["cmd.exe", "/d", "/c", str(HOME / "wsl-bin" / "flutter.cmd")] + sub, timeout, cwd=str(MOBILE))


@check("flutter-test", "mobile", "flutter analyze + test", deep=True, explain="In the champ_mobile checkout (about 1 min).")
def _ftest():
    c1, t1 = flutter_in_mobile(["analyze"], 300)
    c2, t2 = flutter_in_mobile(["test"], 400)
    ok = c1 == 0 and c2 == 0
    return R("ok" if ok else "fail", f"analyze: {tail(t1, 1)} · test: {tail(t2, 1)}")


@check("flutter-web", "mobile", "flutter build web", deep=True, explain="The part that deploys to Cloudflare (about 2-3 min).")
def _fweb():
    code, txt = flutter_in_mobile(["build", "web"], 900)
    return R("ok" if code == 0 else "fail", tail(txt, 2))


@check("flutter-apk", "mobile", "flutter build apk --debug", deep=True,
       explain="Known issue: crashed WSL (out of memory) on 7 Dec; the Gradle cap fix is on a branch. Stop the emulator before running.")
def _fapk():
    code, txt = flutter_in_mobile(["build", "apk", "--debug"], 1500)
    return R("ok" if code == 0 else "fail", tail(txt, 3))


# ============================================================== Web
WEB = {k: p for k, p in CFG["projects"].items() if p["board"] == "web"}


@check("node", "web", "Node.js and npm", explain="Runs wrangler and the web builds.")
def _node():
    c1, n = run(["node", "--version"], 10)
    c2, m = run("npm --version", 20, shell=True)
    return R("ok" if c1 == 0 and c2 == 0 else "fail", f"node {n} · npm {m}")


@check("wrangler-auth", "web", "Wrangler logged in to Cloudflare", explain="Needed for deploys (done only through the Deploys page).")
def _wauth():
    proj = next((p["path"] for p in WEB.values() if (Path(p["path"]) / "node_modules" / "wrangler").exists()), None)
    if not proj:
        return R("warn", "no project has wrangler installed yet")
    code, txt = run("npx wrangler whoami", 60, cwd=proj, shell=True)
    if "not authenticated" in txt.lower() or "you are not logged in" in txt.lower():
        return R("fail", "Not logged in. Run `npx wrangler login` in a terminal.")
    if "logged in" in txt.lower() or "associated with" in txt.lower():
        return R("ok", "logged in with OAuth (account details hidden)")
    return R("warn", tail(txt, 2))


def _web_project(key):
    p = WEB[key]
    path = Path(p["path"])
    if not path.exists():
        return R("fail", f"{path} not found")
    br = fl.git(path, "rev-parse", "--abbrev-ref", "HEAD") or "-"
    dirty = len((fl.git(path, "status", "--porcelain") or "").splitlines())
    cfgs = [c for c in list(path.glob("wrangler.json*")) + list(path.glob("wrangler.toml")) + list(path.glob("*/wrangler.json*")) + list(path.glob("*/wrangler.toml"))
            if "node_modules" not in c.parts]
    wpkg = next((d / "node_modules" / "wrangler" / "package.json" for d in [path] + [c.parent for c in cfgs]
                 if (d / "node_modules" / "wrangler" / "package.json").exists()), None)
    wver = json.loads(wpkg.read_text(encoding="utf-8"))["version"] if wpkg else None
    scripts = {}
    for d in [path] + [c.parent for c in cfgs]:
        pj = d / "package.json"
        if pj.exists():
            for k, v in (json.loads(pj.read_text(encoding="utf-8")).get("scripts") or {}).items():
                if re.search(r"deploy", k):
                    scripts[k] = v
    envs = set()
    for c in cfgs:
        envs |= set(re.findall(r'"(staging|production|preview)"\s*:', c.read_text(encoding="utf-8", errors="replace")))
    parts = [f"branch {br}", f"{dirty} uncommitted", f"wrangler {wver}" if wver else "wrangler not installed (npm ci needed)",
             f"envs: {', '.join(sorted(envs))}" if envs else "single env", f"deploy scripts: {', '.join(scripts) or 'none'}"]
    st = "ok" if cfgs and wver else "warn"
    return R(st, " · ".join(parts), {"label": "Open folder", "action": "open", "path": str(path)})


for _k, _p in WEB.items():
    check(f"web-{_k}", "web", f"{_p['note']}" + (" (cf-d1 branch)" if _k == "ess-d1" else ""), explain=_p["path"])(
        (lambda k: (lambda: _web_project(k)))(_k))


def _dry(key):
    path = Path(WEB[key]["path"])
    cfgs = [c for c in list(path.glob("wrangler.json*")) + list(path.glob("*/wrangler.json*")) if "node_modules" not in c.parts
            and not re.search(r"\.(staging|test|localtest)\.", c.name)]
    cwd = cfgs[0].parent if cfgs else path
    code, txt = run("npx wrangler deploy --dry-run", 300, cwd=str(cwd), shell=True)
    m = re.search(r"Total Upload:\s*([^\n]+)", txt)
    return R("ok" if code == 0 else "fail", (f"bundle {m.group(1).strip()}" if m else tail(txt, 2)) + f" · in {cwd.name}")


for _k, _p in WEB.items():
    check(f"dry-{_k}", "web", f"Dry-run build: {_p['note']}" + (" (cf-d1)" if _k == "ess-d1" else ""), deep=True,
          explain="wrangler deploy --dry-run: builds the bundle, uploads nothing.")((lambda k: (lambda: _dry(k)))(_k))


# ============================================================== runner
def run_check(cid):
    c = next(x for x in REGISTRY if x["id"] == cid)
    t = time.time()
    try:
        res = c["fn"]()
    except Exception as e:  # noqa: BLE001
        res = R("fail", f"check crashed: {e}")
    res.update(id=cid, env=c["env"], title=c["title"], deep=c["deep"], explain=c["explain"],
               ran_at=time.time(), took=round(time.time() - t, 1))
    return res


def listing():
    return [{k: v for k, v in c.items() if k != "fn"} for c in REGISTRY]


if __name__ == "__main__":
    for c in REGISTRY:
        if not c["deep"]:
            r = run_check(c["id"])
            print(f"{r['status']:5} {r['env']:6} {r['title']:45} {r['took']:5}s  {r['detail'][:110]}")
