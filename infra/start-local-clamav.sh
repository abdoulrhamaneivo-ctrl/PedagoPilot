#!/usr/bin/env bash
# Start a host-installed ClamAV daemon reachable only on Docker's host-gateway IP.
# This is for local development; production should use a managed/private scanner service.
set -euo pipefail

if ! command -v clamd >/dev/null 2>&1; then
  echo "clamd is not installed. Install ClamAV daemon, then retry." >&2
  exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required to discover the host-gateway address." >&2
  exit 1
fi

clamav_db_dir="${CLAMAV_DATABASE_DIR:-/var/lib/clamav}"
scanner_port="${CLAMAV_PORT:-3310}"
host_gateway="$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')"
run_dir="${XDG_RUNTIME_DIR:-/tmp}"
pid_file="$run_dir/pedago-pilot-clamd-$(id -u).pid"
config_file="$run_dir/pedago-pilot-clamd-$(id -u).conf"
log_file="$run_dir/pedago-pilot-clamd-$(id -u).log"

if [[ ! -r "$clamav_db_dir/main.cvd" && ! -r "$clamav_db_dir/main.cld" ]]; then
  echo "No readable ClamAV main signature database in $clamav_db_dir." >&2
  exit 1
fi

if python3 - "$host_gateway" "$scanner_port" <<'PY'
import socket
import sys

try:
    with socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=1):
        pass
except OSError:
    raise SystemExit(1)
PY
then
  echo "A TCP service is already listening at $host_gateway:$scanner_port."
  exit 0
fi

cat >"$config_file" <<EOF
DatabaseDirectory $clamav_db_dir
TCPSocket $scanner_port
TCPAddr $host_gateway
Foreground true
LogFile $log_file
PidFile $pid_file
LogTime true
MaxThreads 4
StreamMaxLength 25M
TemporaryDirectory /tmp
EOF

echo "Starting ClamAV on $host_gateway:$scanner_port. Leave this terminal open."
echo "Log: $log_file"
echo "Stop it with Ctrl+C or infra/stop-local-clamav.sh from another terminal."
exec clamd --config-file="$config_file" --foreground >>"$log_file" 2>&1
