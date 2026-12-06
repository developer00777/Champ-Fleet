#!/usr/bin/env bash
uptime; free -m | sed -n 2p
dmesg 2>/dev/null | grep -iE 'oom|killed process|out of memory' | tail -5 || true
ls ~/.gradle 2>/dev/null | head; du -sh ~/.gradle 2>/dev/null
