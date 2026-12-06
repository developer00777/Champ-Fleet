#!/usr/bin/env python
"""kb.py - Champ Fleet board tool.

The boards are Obsidian Kanban markdown files in the vault, so Obsidian shows them live and
you can drag cards by hand. Every write goes through a lock so workers never clobber each other.

Card line:  - [ ] <title> @worker #proj/<key> #deploy [[Project Note]] [[Agents/Cards/<id>|log]] ^<id>
  @worker       who should do it (no @ = orchestrator routes it)
  #proj/<key>   project key from fleet.json (or just link the project note)
  #deploy       after review, goes to "Deploy approval" for cf-deployer
  #run/<worker> set by kb while a worker is busy with the card
  #failed       the last run failed

Usage (agents and humans):
  python kb.py add --board web --title "..." [--worker web-backend] [--proj consumer] [--deploy] [--lane Ready]
  python kb.py list [--board web] [--lane Ready]
  python kb.py show <id>
  python kb.py comment <id> "text" [--as name]
  python kb.py move <id> <lane> [--worker name]
  python kb.py status [--watch]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import string
import sys
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent
CFG = json.loads((HOME / "fleet.json").read_text(encoding="utf-8"))
OWNER = CFG.get("owner", "owner")
VAULT = Path(CFG["vault"])
LANES = CFG["lanes"]
STATE = HOME / "state"
STATE.mkdir(exist_ok=True)
LOCK = STATE / "kb.lock"
SIDE = STATE / "cards.json"
CARD_DIR = VAULT / "Agents" / "Cards"

ID_RE = re.compile(r"\s*\^(fl[a-z0-9]{4,})\s*$")
WORKER_RE = re.compile(r"(?<![\w/])@([a-z][a-z0-9-]+)")
PROJ_RE = re.compile(r"#proj/([a-z0-9-]+)")
RUN_RE = re.compile(r"#run/([a-z0-9-]+)")
LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
TAG_STRIP = re.compile(r"(#proj/\S+|#run/\S+|#deploy\b|#failed\b|@[a-z][a-z0-9-]+|\[\[Agents/Cards/[^\]]+\]\]|\^fl[a-z0-9]+)")


def now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- locking
class Lock:
    def __enter__(self):
        deadline = time.time() + 30
        while True:
            try:
                fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - LOCK.stat().st_mtime > 20:  # stale lock from a crashed process
                        LOCK.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                if time.time() > deadline:
                    raise SystemExit("kb: board lock busy, try again")
                time.sleep(0.1 + random.random() * 0.2)

    def __exit__(self, *a):
        LOCK.unlink(missing_ok=True)


# ---------------------------------------------------------------- board model
class Card:
    def __init__(self, text: str, checked: bool = False, extra: list[str] | None = None):
        self.text, self.checked, self.extra = text.rstrip(), checked, extra or []

    # fields -----------------------------------------------------------
    @property
    def id(self):
        m = ID_RE.search(self.text)
        return m.group(1) if m else None

    @property
    def worker(self):
        m = WORKER_RE.search(self.text)
        return m.group(1) if m else None

    @property
    def runner(self):
        m = RUN_RE.search(self.text)
        return m.group(1) if m else None

    @property
    def title(self):
        t = TAG_STRIP.sub("", self.text)
        t = LINK_RE.sub(lambda m: m.group(1), t)
        return re.sub(r"\s+", " ", t).strip()

    def has(self, tag):
        return re.search(rf"(?<!\S){re.escape(tag)}(?!\S)", self.text) is not None

    def links(self):
        return [l for l in LINK_RE.findall(self.text) if not l.startswith("Agents/")]

    # edits ------------------------------------------------------------
    def _set_trailing_id(self, cid):
        self.text = ID_RE.sub("", self.text).rstrip() + f" ^{cid}"

    def add_token(self, tok):
        if not self.has(tok):
            cid = self.id
            self.text = ID_RE.sub("", self.text).rstrip() + f" {tok}"
            if cid:
                self._set_trailing_id(cid)

    def drop(self, pattern):
        self.text = re.sub(r"\s*" + pattern, "", self.text)

    def set_worker(self, w):
        self.drop(r"(?<![\w/])@[a-z][a-z0-9-]+")
        if w:
            self.add_token(f"@{w}")

    def line(self):
        out = [f"- [{'x' if self.checked else ' '}] {self.text}"]
        return "\n".join(out + self.extra)


class Board:
    def __init__(self, key):
        self.key = key
        self.meta = CFG["boards"][key]
        self.path = VAULT / self.meta["file"]
        self.front, self.footer = "", ""
        self.lanes: dict[str, dict] = {}
        self.assigned = False  # True when hand-typed cards got new ids during load (caller should save)
        self.load()

    def load(self):
        if not self.path.exists():
            self.create()
        raw = self.path.read_text(encoding="utf-8")
        m = re.match(r"(---\n.*?\n---\n)(.*)", raw, re.S)
        self.front, body = (m.group(1), m.group(2)) if m else ("", raw)
        i = body.find("%% kanban:settings")
        if i >= 0:
            body, self.footer = body[:i], body[i:]
        lane = None
        for ln in body.splitlines():
            if ln.startswith("## "):
                lane = ln[3:].strip()
                self.lanes.setdefault(lane, {"cards": [], "other": []})
            elif lane is None:
                continue
            elif re.match(r"- \[[ xX]\] ", ln):
                self.lanes[lane]["cards"].append(Card(ln[6:], ln[3] in "xX"))
            elif ln.startswith(("    ", "\t")) and self.lanes[lane]["cards"]:
                self.lanes[lane]["cards"][-1].extra.append(ln)
            elif ln.strip():
                self.lanes[lane]["other"].append(ln)
        for l in LANES:
            self.lanes.setdefault(l, {"cards": [], "other": []})
        # give ids to cards a human typed in Obsidian
        for l in self.lanes.values():
            for c in l["cards"]:
                if not c.id:
                    c._set_trailing_id(new_id())
                    self.assigned = True

    def create(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        front = (
            "---\n\nkanban-plugin: board\n"
            f"title: {self.meta['title']}\ntype: board\nfleet_board: {self.key}\n"
            f"area: \"{self.meta['area']}\"\ntags: [board, fleet]\nupdated: {dt.date.today()}\n\n---\n\n"
        )
        body = "".join(f"## {l}\n\n" + ("**Complete**\n" if l == "Done" else "") + "\n\n" for l in LANES)
        footer = ('%% kanban:settings\n```\n{"kanban-plugin":"board","list-collapse":[' +
                  ",".join(["false"] * len(LANES)) + '],"show-checkboxes":true}\n```\n%%\n')
        self.path.write_text(front + body + footer, encoding="utf-8")

    def save(self):
        parts = [self.front.rstrip("\n") + "\n\n"]
        order = LANES + [l for l in self.lanes if l not in LANES]
        for name in order:
            lane = self.lanes[name]
            parts.append(f"## {name}\n\n")
            if lane["other"]:
                parts.append("\n".join(lane["other"]) + "\n")
            for c in lane["cards"]:
                parts.append(c.line() + "\n")
            parts.append("\n\n")
        txt = "".join(parts) + self.footer
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(txt, encoding="utf-8")
        os.replace(tmp, self.path)

    def cards(self):
        for lname, lane in self.lanes.items():
            for c in lane["cards"]:
                yield lname, c

    def find(self, cid):
        for lname, lane in self.lanes.items():
            for c in lane["cards"]:
                if c.id == cid:
                    return lname, c
        return None, None

    def move(self, card, lane):
        for l in self.lanes.values():
            if card in l["cards"]:
                l["cards"].remove(card)
        card.checked = lane == "Done"
        self.lanes[lane]["cards"].append(card)


def new_id():
    return "fl" + "".join(random.choices(string.ascii_lowercase + string.digits, k=5))


def all_boards():
    return {k: Board(k) for k in CFG["boards"]}


def find_any(cid, boards):
    for b in boards.values():
        lane, c = b.find(cid)
        if c:
            return b, lane, c
    raise SystemExit(f"kb: no card {cid}")


# ---------------------------------------------------------------- sidecar + logs
def side_load():
    return json.loads(SIDE.read_text(encoding="utf-8")) if SIDE.exists() else {}


def side_update(cid, **kv):
    d = side_load()
    d.setdefault(cid, {}).update({k: v for k, v in kv.items() if v is not None})
    SIDE.write_text(json.dumps(d, indent=2), encoding="utf-8")
    return d[cid]


def resolve_project(board_key, card):
    m = PROJ_RE.search(card.text)
    if m and m.group(1) in CFG["projects"]:
        return m.group(1)
    links = set(card.links())
    hits = [k for k, p in CFG["projects"].items() if p["board"] == board_key and p["note"] in links]
    if hits:
        return hits[0]
    on_board = [k for k, p in CFG["projects"].items() if p["board"] == board_key]
    return on_board[0] if len(on_board) == 1 else None


def log_path(cid):
    return CARD_DIR / f"{cid}.md"


def ensure_log(board, card, proj):
    p = log_path(card.id)
    if p.exists():
        return p
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    note = CFG["projects"].get(proj, {}).get("note") if proj else None
    p.write_text(
        "---\n"
        f"title: \"{card.title[:80].replace(chr(34), '')}\"\ntype: card-log\ntags: [fleet, card]\n"
        f"updated: {dt.date.today()}\ncard: {card.id}\nboard: \"[[{board.meta['title']}]]\"\n"
        + (f"project: \"[[{note}]]\"\n" if note else "")
        + "---\n\n"
        f"# {card.title}\n\n"
        "> Run log for one Fleet card. To answer a blocked worker, write under a `## Answer` heading\n"
        "> (or run `kb comment <id> \"...\"`), then drag the card back to **Ready**.\n\n",
        encoding="utf-8",
    )
    card.add_token(f"[[Agents/Cards/{card.id}|log]]")
    return p


def append_log(cid, who, text):
    p = log_path(cid)
    if not p.exists():
        CARD_DIR.mkdir(parents=True, exist_ok=True)
        p.write_text(f"---\ntitle: {cid}\ntype: card-log\ntags: [fleet, card]\nupdated: {dt.date.today()}\n---\n\n", encoding="utf-8")
    with p.open("a", encoding="utf-8") as f:
        f.write(f"\n## {now()} - {who}\n\n{text.strip()}\n")


def card_json(board, lane, card):
    proj = resolve_project(board.key, card)
    return {
        "id": card.id, "title": card.title, "text": card.text, "board": board.key, "lane": lane,
        "worker": card.worker, "runner": card.runner, "project": proj,
        "project_path": CFG["projects"].get(proj, {}).get("path") if proj else None,
        "project_note": CFG["projects"].get(proj, {}).get("note") if proj else None,
        "deploy": card.has("#deploy"), "failed": card.has("#failed"),
        "links": card.links(), "side": side_load().get(card.id, {}),
    }


# ---------------------------------------------------------------- worker operations
def running_count(boards):
    return sum(1 for b in boards.values() for lane, c in b.cards() if lane == "Running")


def claim(worker):
    """Atomically pick the next card for `worker` and mark it running. Returns card json or None."""
    w = CFG["workers"][worker]
    kind = w["kind"]
    with Lock():
        boards = all_boards()
        # crash recovery: a card this worker already holds
        for b in boards.values():
            for lane, c in b.cards():
                if c.runner == worker and lane in ("Running", "Deploy approval"):
                    b.save()
                    return card_json(b, lane, c)
        if kind != "deployer" and running_count(boards) >= CFG["max_parallel"]:
            for b in boards.values():
                b.save()  # persists ids for hand-typed cards
            return None
        want_lane = w.get("lane", "Ready")
        pick = None
        for key in w["boards"]:
            b = boards[key]
            for c in list(b.lanes[want_lane]["cards"]):
                if c.runner:
                    continue
                if kind == "coder" and c.worker != worker:
                    continue
                if kind == "router" and c.worker:
                    continue
                pick = (b, c)
                break
            if pick:
                break
        if not pick:
            for b in boards.values():
                b.save()
            return None
        b, c = pick
        proj = resolve_project(b.key, c)
        ensure_log(b, c, proj)
        c.drop(r"#failed\b")
        c.add_token(f"#run/{worker}")
        if kind != "deployer":
            b.move(c, "Running")
        for bb in boards.values():
            bb.save()
        append_log(c.id, "kb", f"Claimed by **{worker}** ({kind}).")
        lane, _ = b.find(c.id)
        return card_json(b, lane, c)


def finish(cid, lane, worker=None, assign=None, failed=False, add=None):
    with Lock():
        boards = all_boards()
        b, _, c = find_any(cid, boards)
        c.drop(r"#run/[a-z0-9-]+")
        if failed:
            c.add_token("#failed")
        if assign is not None:
            c.set_worker(assign)
        for t in add or []:
            c.add_token(t)
        b.move(c, lane)
        b.save()
        return card_json(b, lane, c)


# ---------------------------------------------------------------- CLI
def add_card(board, title, worker=None, proj=None, deploy=False, lane="Ready", note=None, parent=None, by=OWNER):
    """Create a card and its log note. Returns the new card id."""
    if board not in CFG["boards"]:
        raise SystemExit(f"kb: unknown board {board}")
    if lane not in LANES:
        raise SystemExit(f"kb: unknown lane {lane}")
    with Lock():
        boards = all_boards()
        b = boards[board]
        txt = re.sub(r"\s+", " ", title).strip()
        if worker:
            if worker not in CFG["workers"]:
                raise SystemExit(f"kb: unknown worker {worker}")
            txt += f" @{worker}"
        if proj:
            if proj not in CFG["projects"]:
                raise SystemExit(f"kb: unknown project {proj}; known: {', '.join(CFG['projects'])}")
            txt += f" #proj/{proj} [[{CFG['projects'][proj]['note']}]]"
        if deploy:
            txt += " #deploy"
        c = Card(txt)
        c._set_trailing_id(new_id())
        b.lanes[lane]["cards"].append(c)
        ensure_log(b, c, proj)
        if parent:
            append_log(c.id, by, f"Split from card {parent}.")
            append_log(parent, by, f"Created sub-card {c.id}: {c.title} -> {worker or 'unassigned'}")
        if note:
            append_log(c.id, by, note)
        for bb in boards.values():
            bb.save()
        return c.id


def cmd_add(a):
    print(add_card(a.board, a.title, a.worker, a.proj, a.deploy, a.lane, a.note, a.parent, a.by))


def cmd_list(a):
    boards = all_boards()
    for b in boards.values():
        if a.board and b.key != a.board:
            continue
        for lane, c in b.cards():
            if a.lane and lane != a.lane:
                continue
            if lane == "Done" and not a.all and not a.lane:
                continue
            print(f"{c.id}  {b.key:<6} {lane:<15} {('@'+c.worker) if c.worker else '-':<14} {c.title[:90]}")


def cmd_show(a):
    boards = all_boards()
    b, lane, c = find_any(a.id, boards)
    j = card_json(b, lane, c)
    print(json.dumps(j, indent=2))
    p = log_path(a.id)
    if p.exists():
        print("\n----- log -----\n" + p.read_text(encoding="utf-8"))


def cmd_comment(a):
    append_log(a.id, a.by, a.text)
    print("ok")


def cmd_move(a):
    if a.lane not in LANES:
        raise SystemExit(f"kb: lane must be one of {LANES}")
    j = finish(a.id, a.lane, assign=a.worker)
    append_log(a.id, a.by, f"Moved to **{a.lane}**" + (f", assigned to @{a.worker}" if a.worker else "") + ".")
    print(json.dumps(j))


def status_text():
    boards = all_boards()
    out = [f"Champ Fleet  {now()}   running {running_count(boards)}/{CFG['max_parallel']}"]
    for b in boards.values():
        counts = {l: len(b.lanes[l]["cards"]) for l in LANES}
        out.append(f"\n[{b.key}] " + "  ".join(f"{l}:{n}" for l, n in counts.items() if n and l != "Done")
                   + f"  Done:{counts['Done']}")
        for lane in ("Running", "Blocked", "Review", "Deploy approval", "Ready"):
            for c in b.lanes[lane]["cards"]:
                who = c.runner or c.worker or "unassigned"
                flag = " FAILED" if c.has("#failed") else ""
                out.append(f"  {lane[:8]:<8} {who:<13} {c.id} {c.title[:60]}{flag}")
    return "\n".join(out)


def cmd_status(a):
    if not a.watch:
        print(status_text())
        return
    while True:
        try:
            txt = status_text()
        except SystemExit as e:
            txt = str(e)
        os.system("cls" if os.name == "nt" else "clear")
        print(txt)
        time.sleep(5)


def main():
    p = argparse.ArgumentParser(description="Champ Fleet board tool")
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("add"); s.add_argument("--board", required=True, choices=list(CFG["boards"]))
    s.add_argument("--title", required=True); s.add_argument("--worker"); s.add_argument("--proj")
    s.add_argument("--deploy", action="store_true"); s.add_argument("--lane", default="Ready", choices=LANES)
    s.add_argument("--parent"); s.add_argument("--note"); s.add_argument("--as", dest="by", default=os.environ.get("FLEET_WORKER", OWNER))
    s.set_defaults(f=cmd_add)
    s = sp.add_parser("list"); s.add_argument("--board"); s.add_argument("--lane"); s.add_argument("--all", action="store_true"); s.set_defaults(f=cmd_list)
    s = sp.add_parser("show"); s.add_argument("id"); s.set_defaults(f=cmd_show)
    s = sp.add_parser("comment"); s.add_argument("id"); s.add_argument("text")
    s.add_argument("--as", dest="by", default=os.environ.get("FLEET_WORKER", OWNER)); s.set_defaults(f=cmd_comment)
    s = sp.add_parser("move"); s.add_argument("id"); s.add_argument("lane"); s.add_argument("--worker")
    s.add_argument("--as", dest="by", default=os.environ.get("FLEET_WORKER", OWNER)); s.set_defaults(f=cmd_move)
    s = sp.add_parser("status"); s.add_argument("--watch", action="store_true"); s.set_defaults(f=cmd_status)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
