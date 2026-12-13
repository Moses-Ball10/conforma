#!/usr/bin/env bash
# Stop what scripts/start.sh started (by the process-group ids it saved), then the containers.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="${ROOT}/storage/run"
for name in web worker api; do
  pidfile="${RUN}/${name}.pid"
  [ -f "${pidfile}" ] || continue
  pid="$(cat "${pidfile}")"
  if kill -0 "${pid}" 2>/dev/null; then
    kill -TERM -- "-${pid}" 2>/dev/null || kill -TERM "${pid}"
    echo "stopped ${name}"
  fi
  rm -f "${pidfile}"
done
if [ "${1:-}" != "--keep-db" ]; then
  (cd "${ROOT}" && docker compose stop >/dev/null) && echo "stopped database and broker"
fi
