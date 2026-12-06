#!/usr/bin/env python
"""PreToolUse hook for every Fleet worker session.

- Cloudflare deploys / remote D1 changes / secrets / git push: denied for every worker,
  "ask" (you approve each command in the terminal) for cf-deployer.
- Destructive local commands (volume wipes, hard resets, AWS calls to anything but the emulator): denied.
- File writes inside the Obsidian vault: only under Agents/ (plus the Kanban boards via kb.py).
"""
import json
import os
import re
import sys

WORKER = os.environ.get("FLEET_WORKER", "")
_CFG = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet.json"), encoding="utf-8"))
VAULT = os.path.normcase(os.path.normpath(_CFG["vault"]))
OWNER = _CFG.get("owner", "the owner")

DEPLOY = [
    r"\bwrangler(\.cmd)?\s+(deploy|publish|rollback)\b(?!.*--dry-run)",
    r"\bwrangler(\.cmd)?\s+versions\s+deploy\b",
    r"\bwrangler(\.cmd)?\s+d1\s+(migrations\s+apply|execute)\b.*--remote",
    r"\bwrangler(\.cmd)?\s+(secret|secrets-store)\b",
    r"\bwrangler(\.cmd)?\s+(kv|r2|queues|d1|vectorize|hyperdrive)\b.*\b(create|delete|put)\b.*--remote",
    r"\bwrangler(\.cmd)?\s+(d1|r2\s+bucket|kv\s+namespace|queues|vectorize)\s+(create|delete)\b",
    r"\bwrangler(\.cmd)?\s+delete\b",
    r"\bwrangler(\.cmd)?\s+pages\s+deploy\b",
    r"\bopennextjs-cloudflare\s+deploy\b",
    r"\bnpm\s+run\s+(deploy|cf:deploy|deploy:\S+|cf:deploy:\S+|release\S*)\b",
    r"\bgit\s+push\b",
]
DESTRUCTIVE = [
    r"\bdocker\s+(system|volume|image|builder)\s+prune\b",
    r"\bdocker\s+volume\s+rm\b",
    r"\bdocker(-|\s+)compose\b.*\bdown\b.*(-v\b|--volumes)",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\s+-[a-z]*f",
    r"\bgit\s+(branch\s+-D|checkout\s+--\s+\.)",
    r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$HOME|/c/?|C:)(\s|$)",
    r"\bRemove-Item\b.*-Recurse.*\b(C:\\|~|\$HOME)\\?\s*$",
    r"--endpoint-url\s+(?!https?://(127\.0\.0\.1|localhost))",
    r"\baws\s+configure\b",
]


def out(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}))
    sys.exit(0)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}

    if tool in ("Bash", "PowerShell"):
        cmd = ti.get("command", "")
        for pat in DESTRUCTIVE:
            if re.search(pat, cmd, re.I | re.S):
                out("deny", f"Champ Fleet guard: destructive command blocked ({pat}). Ask {OWNER} via a Blocked card if you really need it.")
        for pat in DEPLOY:
            if re.search(pat, cmd, re.I | re.S):
                if WORKER == "cf-deployer" or not WORKER:
                    out("ask", "Champ Fleet: this deploys or changes live Cloudflare/git state. Approve only if it matches the card.")
                out("deny", "Champ Fleet guard: deploys, remote D1/secrets and git push go through cf-deployer. "
                            "Use `wrangler dev`, `wrangler deploy --dry-run` or `wrangler versions upload`, then finish the card "
                            "with status review and tag it #deploy so it reaches Deploy approval.")
        sys.exit(0)

    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        fp = ti.get("file_path") or ti.get("notebook_path") or ""
        if not fp:
            sys.exit(0)
        p = os.path.normcase(os.path.normpath(fp))
        if p.startswith(VAULT + os.sep):
            rel = p[len(VAULT) + 1:]
            if not rel.startswith("agents" + os.sep) and not rel.startswith("agents") and WORKER:
                out("deny", "Champ Fleet guard: workers only write inside the vault's Agents/ folder. "
                            "Propose changes to other notes in your card summary instead (boards change via kb.py).")
    sys.exit(0)


if __name__ == "__main__":
    main()
