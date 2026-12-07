# Shared helpers for the dev and e2e scripts.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/docker-compose.dev.yml")

require() {
  for tool in "$@"; do
    command -v "$tool" >/dev/null 2>&1 || { echo "error: '$tool' is required but not installed" >&2; exit 1; }
  done
}

port_in_use() {
  (echo >"/dev/tcp/127.0.0.1/$1") >/dev/null 2>&1
}

require_free_ports() {
  for port in "$@"; do
    if port_in_use "$port"; then
      echo "error: port $port is already in use (another CreatorOS run, or another project?)" >&2
      exit 1
    fi
  done
}

wait_for_url() {  # url, name, seconds
  for _ in $(seq 1 "${3:-60}"); do
    curl -fsS -o /dev/null "$1" 2>/dev/null && return 0
    sleep 1
  done
  echo "error: $2 did not become ready at $1" >&2
  return 1
}

# Run a command in the background with its output prefixed, e.g. "[api] ...".
run_prefixed() {
  local name="$1"; shift
  ( "$@" 2>&1 | sed -u "s/^/[$name] /" ) &
}

services_up() {
  echo "Starting Postgres, Redis and the object store…"
  "${COMPOSE[@]}" up -d --wait
}

# Stop every process this script started, including grandchildren (npx, uv and uvicorn
# spawn their own children, which a plain `kill` of the direct child would orphan).
kill_tree() {
  local child
  for child in $(pgrep -P "$1" 2>/dev/null); do kill_tree "$child"; done
  kill "$1" 2>/dev/null || true
}

stop_children() {
  local child
  for child in $(pgrep -P $$ 2>/dev/null); do kill_tree "$child"; done
}
