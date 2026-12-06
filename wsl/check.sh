#!/usr/bin/env bash
for t in git curl unzip xz zip tar; do printf "%s=%s\n" "$t" "$(command -v $t || echo MISSING)"; done
