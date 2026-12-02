#!/usr/bin/env bash
# Stops only the processes recorded by start-all.sh.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
for f in var/run/*.pid; do [ -e "$f" ] || exit 0; pid=$(cat "$f"); kill "$pid" 2>/dev/null && echo "stopped $(basename "$f" .pid)"; rm -f "$f"; done
