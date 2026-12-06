# Champ Fleet

A Windows desktop app that runs a fleet of AI coding workers on your own machine. Each worker is a
[Claude Code](https://docs.claude.com/en/docs/claude-code) session with a single job (AWS infrastructure, Flutter UI,
web backend, QA, review, and so on). They take tasks from Kanban boards in your Obsidian vault and run in their own git
worktrees. Nothing ships without your approval.

- **Runs on your Claude subscription login.** Workers run `claude` with your claude.ai account (Sonnet by default). No API key is used.
- **Three dev environments out of the box:** an emulated AWS lab in Docker, a Flutter mobile setup (Flutter inside WSL plus the Android emulator) and Cloudflare Workers web projects deployed with wrangler.
- **One window to see everything:** environment health checks with one-click fixes, live Kanban boards, each worker's console and chat, and step-by-step Cloudflare deploys you approve.

## Screens

| Screen | What you do there |
|---|---|
| **Overview** | Health of every environment, what needs you (blocked cards, deploy approvals, failing checks), what's running now, Docker stacks and ports, an activity feed |
| **Environments** | All setup checks per environment, each with a Fix button. Deep checks (real builds, tests, dry-run deploys) run when you click Run |
| **Boards** | The Obsidian Kanban boards with drag and drop. Click a card to read its log, answer a worker's question, add notes or reassign it |
| **Workers** | Start, pause and stop workers. Watch the live console, chat with a worker (it resumes its own session), browse past runs, read its instructions |
| **Deploys** | cf-deployer writes a deploy plan without changing anything. You run each allowlisted step yourself, staging first |
| **How it works** | The card flow, the environments, where files live and the safety rules |

## Requirements

- Windows 10 or 11, Microsoft Edge (preinstalled) and Python 3.11+
- Claude Code CLI: `npm install -g @anthropic-ai/claude-code`, then run `claude` once and log in with your Claude subscription
- Git, plus an [Obsidian](https://obsidian.md) vault with the Kanban community plugin (the boards are plain Markdown files)
- Optional, depending on which environments you use:
  - Docker Desktop for the AWS lab
  - WSL Ubuntu for Flutter
  - Node.js and wrangler for Cloudflare projects

## Install

```powershell
git clone https://github.com/developer00777/Champ-Fleet.git champ-fleet
cd champ-fleet
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer checks the prerequisites, creates `fleet.json` from `fleet.example.json` and puts a **Champ Fleet** shortcut on your desktop.
Then edit `fleet.json`:

| Key | Meaning |
|---|---|
| `owner` | Your name. Workers address their questions to you |
| `vault` | Path to your Obsidian vault. Boards go in `Kanban/`, card logs and decisions in `Agents/` |
| `worktree_root` | Where per-card git worktrees are created |
| `model` | Claude model alias for workers (`sonnet`) |
| `max_parallel` | How many cards may run at the same time |
| `boards` | The three boards (aws, mobile, web) and their note paths. Missing boards are created on first run |
| `projects` | Your repositories: key, board, display name and local path |
| `workers` | Worker names, kind, boards and lanes they pull from |
| `android_avd` | Name of the Android emulator image used by the mobile environment |

Your `fleet.json`, the generated `settings.json` and the whole `state/` folder are git-ignored. Logs, chats and sessions never leave your machine.

## Start

Double-click **Champ Fleet**. `app/launch.pyw` starts the local server (`app/server.py`, on 127.0.0.1:8765 only) if it isn't
already running, then opens the UI in an Edge app window. Workers don't start until you press **Start** on the Overview or Workers screen.

The server binds to localhost only, checks the Host header and requires a per-launch token on every action.

## How a card travels

1. **You** add a card on the Boards screen (or directly in Obsidian). Tag a worker with `@name`, or leave it to the orchestrator.
2. **orchestrator** routes unassigned cards in Ready and adds context from your vault.
3. **A worker** does the work in its own branch `fleet/<card>` and a separate worktree, so your checkout isn't touched.
4. The worker moves the card to **Review**, or to **Blocked** with a question you answer in the card drawer.
5. **reviewer** approves only if every acceptance check actually ran.
6. Cards tagged `#deploy` go to **Deploy approval**. cf-deployer writes the plan and you click Run on each step.
7. **Done**: the work is merged into your main branch only when that checkout is clean, and the result is logged in the vault.

## Safety

`guard.py` is a PreToolUse hook on every worker session:

- **Deploys:** workers can't run `wrangler deploy`, remote D1 migrations, secrets commands or `git push`. Deploys run only from the Deploys screen, after your click.
- **Destructive commands** are blocked: volume and system prunes, `compose down -v`, `git reset --hard`, `git clean -f`, and AWS calls to anything other than the local emulator.
- **Vault writes:** workers may write only under `Agents/` in your vault.
- **Secrets:** workers can't read `.env`, `.dev.vars` or wrangler credentials.

## Environments

- **AWS Lab:** a Docker Compose stack (moto plus a Bedrock stub behind a gateway on `127.0.0.1:4566`). Workers use dummy keys against the emulator, so nothing touches real AWS.
- **Mobile:** Windows Smart App Control can block the unsigned Windows Flutter SDK. The fleet therefore runs the Linux SDK inside WSL through the shims in `wsl-bin/`.
  - Set up WSL with `wsl/root-deps.sh` (run as root), then `wsl/setup-flutter.sh`.
  - The Android emulator and `adb` come from the Windows Android SDK, which is Google-signed.
- **Web:** Cloudflare Workers projects. Workers run builds and `wrangler deploy --dry-run`. Real deploys go through the Deploys screen.

## Terminal mode

The original terminal layout still works: `fleet.cmd` / `fleet.ps1` opens a Windows Terminal window with one pane per worker,
and `python kb.py` is the board CLI (`add`, `list`, `show`, `comment`, `move`, `status`). Use either the app or the terminal panes,
not both at once; each worker holds a single-instance lock.

## Files

| Path | What it is |
|---|---|
| `app/server.py` | Desktop app backend: worker supervisor, live events (SSE), checks, deploys |
| `app/checks.py` | Environment health checks |
| `app/ui/` | The UI (plain HTML, CSS and JavaScript, no build step) |
| `app/launch.pyw` | Launcher used by the desktop shortcut |
| `app/DESIGN.md` | The UI design spec |
| `fleetlib.py` | Shared helpers: config, prompts, Claude Code invocation, locks |
| `worker.py` | Worker loop (`--service` for the app, interactive for terminal mode) |
| `kb.py` | Kanban board library and CLI |
| `guard.py` | Safety hook |
| `notify.py` | Windows notifications |
| `watcher.py` | Board-change alerts for terminal mode |
| `agents/*.md` | Worker instructions. Placeholders like `{HOME}`, `{VAULT}`, `{owner}` and `{project:key}` are filled from `fleet.json` |
| `settings.template.json` | Claude Code settings for workers (permissions and hooks) |
| `wsl/`, `wsl-bin/` | WSL Flutter setup and the `flutter` / `dart` shims |
| `install.ps1` | Installer |
