#!/usr/bin/env bash
# Stop only the local clamd process started for PÉDAGO PILOT.
set -euo pipefail

run_dir="${XDG_RUNTIME_DIR:-/tmp}"
pid_file="$run_dir/pedago-pilot-clamd-$(id -u).pid"

if [[ ! -f "$pid_file" ]]; then
  echo "No PÉDAGO PILOT local clamd pid file found."
  exit 0
fi

clamd_pid="$(cat "$pid_file")"
if kill -0 "$clamd_pid" 2>/dev/null; then
  kill "$clamd_pid"
  echo "Stopped clamd process $clamd_pid."
else
  echo "clamd process $clamd_pid was already stopped."
fi
rm -f "$pid_file"
