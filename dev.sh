#!/usr/bin/env bash
# Start, stop and inspect the whole development stack with one command.
#
#   ./dev.sh start              Fuseki + Keycloak + backend + frontend (login on)
#   ./dev.sh start --no-auth    skip Keycloak, everybody is a dev admin (quick, less memory)
#   ./dev.sh start --memory     skip Fuseki: data lives in the backend's memory and is lost on restart
#   ./dev.sh stop               stop what this script started
#   ./dev.sh restart [options]  stop, then start
#   ./dev.sh status             what is running
#   ./dev.sh logs [service]     follow the logs (fuseki, keycloak, backend, frontend)
#
# Options can be combined: ./dev.sh start --no-auth --memory --open
# Where things are installed can be overridden: FUSEKI_HOME, KEYCLOAK_HOME, JAVA_HOME.
#
# Logs and process ids live in .dev/ (ignored by git). Services that were already running
# (started by hand) are left alone, and `stop` only stops what this script started.

set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
RUN="$ROOT/.dev"
mkdir -p "$RUN/logs" "$RUN/pids"

FUSEKI_HOME="${FUSEKI_HOME:-$HOME/fuseki/apache-jena-fuseki-6.2.0}"
KEYCLOAK_HOME="${KEYCLOAK_HOME:-$HOME/keycloak/keycloak-26.0.8}"
if [ -z "${JAVA_HOME:-}" ] && [ -x "$HOME/fuseki/jdk-21.0.13+9-jre/Contents/Home/bin/java" ]; then
  JAVA_HOME="$HOME/fuseki/jdk-21.0.13+9-jre/Contents/Home"
fi
[ -n "${JAVA_HOME:-}" ] && export JAVA_HOME PATH="$JAVA_HOME/bin:$PATH"

FUSEKI_URL='http://localhost:3030/$/ping'
KEYCLOAK_URL='http://localhost:8080/realms/easy'
BACKEND_URL='http://localhost:8000/api/health'
FRONTEND_URL='http://localhost:5173/'
SERVICES="fuseki keycloak backend frontend"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
say() { printf '  %s\n' "$*"; }

up() { curl -fs -o /dev/null --max-time 2 "$1"; }

health_url() {
  case "$1" in
    fuseki) echo "$FUSEKI_URL" ;;
    keycloak) echo "$KEYCLOAK_URL" ;;
    backend) echo "$BACKEND_URL" ;;
    frontend) echo "$FRONTEND_URL" ;;
  esac
}

pid_of() { cat "$RUN/pids/$1.pid" 2>/dev/null; }

alive() { # is the pid recorded for this service still running?
  local pid
  pid="$(pid_of "$1")"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

kill_tree() { # PID [SIGNAL]: a process and everything it started (uvicorn --reload, npm -> vite, ...)
  local pid="$1" sig="${2:--TERM}" child
  for child in $(pgrep -P "$pid" 2>/dev/null); do kill_tree "$child" "$sig"; done
  kill "$sig" "$pid" 2>/dev/null || true
}

# launch NAME DIR WAIT_SECONDS COMMAND...   (the command runs in DIR, detached from this terminal)
launch() {
  local name="$1" dir="$2" wait="$3" url pid i
  shift 3
  url="$(health_url "$name")"
  if up "$url"; then
    say "$name: already running"
    return 0
  fi
  ( cd "$dir" && exec nohup "$@" ) >"$RUN/logs/$name.log" 2>&1 &
  pid=$!
  echo "$pid" >"$RUN/pids/$name.pid"
  printf '  %s: starting' "$name"
  for ((i = 0; i < wait; i++)); do
    if up "$url"; then
      printf ' ... ready\n'
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      printf ' ... FAILED\n'
      say "last lines of $RUN/logs/$name.log:"
      tail -n 15 "$RUN/logs/$name.log" | sed 's/^/    /'
      return 1
    fi
    printf '.'
    sleep 1
  done
  printf ' ... did not answer within %ss (still starting?)\n' "$wait"
  say "see: ./dev.sh logs $name"
  return 1
}

need() { # need FILE HINT
  if [ ! -e "$1" ]; then
    echo "Missing: $1" >&2
    echo "  $2" >&2
    exit 1
  fi
}

start() {
  local auth=on store=fuseki open=no a
  for a in "$@"; do
    case "$a" in
      --no-auth) auth=off ;;
      --memory) store=memory ;;
      --open) open=yes ;;
      *) echo "Unknown option: $a (see ./dev.sh help)" >&2; exit 2 ;;
    esac
  done

  need "$ROOT/backend/.venv/bin/uvicorn" "Set up the backend first: cd backend && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'"
  if [ ! -d "$ROOT/frontend/node_modules" ]; then
    bold "Installing frontend dependencies (first run)"
    (cd "$ROOT/frontend" && npm install) || exit 1
  fi
  if [ "$store" = fuseki ] || [ "$auth" = on ]; then
    command -v java >/dev/null 2>&1 || {
      echo "Java not found. Install a JRE 21, or set JAVA_HOME (the JRE under ~/fuseki is used when present)." >&2
      exit 1
    }
  fi

  echo "$auth $store" >"$RUN/mode"
  bold "Starting (login: $auth, data: $store)"

  if [ "$store" = fuseki ]; then
    need "$FUSEKI_HOME/fuseki-server" "Fuseki not found in $FUSEKI_HOME (set FUSEKI_HOME). See README: 'Fuseki without Docker'."
    mkdir -p "$FUSEKI_HOME/databases"
    launch fuseki "$FUSEKI_HOME" 60 env FUSEKI_BASE="$FUSEKI_HOME" ./fuseki-server --config="$ROOT/deploy/fuseki/config.ttl" || exit 1
  fi

  if [ "$auth" = on ]; then
    need "$KEYCLOAK_HOME/bin/kc.sh" "Keycloak not found in $KEYCLOAK_HOME (set KEYCLOAK_HOME), or start with --no-auth. See README: 'Login and roles'."
    mkdir -p "$KEYCLOAK_HOME/data/import"
    cp "$ROOT/deploy/keycloak/easy-realm.json" "$KEYCLOAK_HOME/data/import/easy-realm.json"
    launch keycloak "$KEYCLOAK_HOME" 180 env KC_BOOTSTRAP_ADMIN_USERNAME=admin KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
      bin/kc.sh start-dev --import-realm || exit 1
  fi

  local backend_env frontend_env
  if [ "$auth" = on ]; then
    backend_env="EASY_AUTH=oidc EASY_OIDC_ISSUER=http://localhost:8080/realms/easy"
    frontend_env="VITE_AUTH=on"
  else
    backend_env="EASY_AUTH=off"
    frontend_env="VITE_AUTH=off"
  fi
  if [ "$store" = fuseki ]; then
    backend_env="$backend_env EASY_STORE=fuseki FUSEKI_URL=http://localhost:3030/easy"
  else
    backend_env="$backend_env EASY_STORE=memory"
  fi

  # shellcheck disable=SC2086  # the env assignments are meant to be split into words
  launch backend "$ROOT/backend" 40 env $backend_env .venv/bin/uvicorn app.main:app --reload --port 8000 || exit 1
  # shellcheck disable=SC2086
  launch frontend "$ROOT/frontend" 40 env $frontend_env npm run dev -- --port 5173 --strictPort || exit 1

  echo
  bold "Ready"
  say "App:        http://localhost:5173"
  say "API docs:   http://localhost:8000/docs"
  [ "$store" = fuseki ] && say "Fuseki:     http://localhost:3030"
  if [ "$auth" = on ]; then
    say "Keycloak:   http://localhost:8080  (admin console: admin / admin)"
    say "Sign in as: admin/admin (ontology admin), editor/editor (data editor), viewer/viewer"
  else
    say "Login is OFF: everybody is a dev admin."
  fi
  [ "$store" = memory ] && say "Data is in memory only and is lost when the backend stops."
  say "Stop with:  ./dev.sh stop     Logs: ./dev.sh logs"
  [ "$open" = yes ] && open "http://localhost:5173"
  return 0
}

stop() {
  local reverse="frontend backend keycloak fuseki" name pid i
  bold "Stopping"
  for name in $reverse; do
    if alive "$name"; then
      pid="$(pid_of "$name")"
      kill_tree "$pid" -TERM
      for ((i = 0; i < 30; i++)); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
      done
      if kill -0 "$pid" 2>/dev/null; then
        kill_tree "$pid" -KILL
        say "$name: stopped (had to be forced)"
      else
        say "$name: stopped"
      fi
    elif up "$(health_url "$name")"; then
      say "$name: running, but not started by this script (left alone)"
    else
      say "$name: not running"
    fi
    rm -f "$RUN/pids/$name.pid"
  done
}

status() {
  local name state who mode
  mode="$(cat "$RUN/mode" 2>/dev/null || echo '-')"
  bold "Status (last start: $mode)"
  for name in $SERVICES; do
    if up "$(health_url "$name")"; then
      state="up"
    else
      state="down"
    fi
    if alive "$name"; then who="started here, pid $(pid_of "$name")"; else who="-"; fi
    printf '  %-9s %-5s %s\n' "$name" "$state" "$who"
  done
}

logs() {
  local name="${1:-}"
  if [ -n "$name" ]; then
    [ -f "$RUN/logs/$name.log" ] || { echo "No log for '$name'. Services: $SERVICES" >&2; exit 1; }
    tail -n 50 -f "$RUN/logs/$name.log"
  else
    tail -n 20 -f "$RUN"/logs/*.log
  fi
}

usage() { sed -n '2,/^[^#]/p' "$0" | grep '^#' | sed 's/^# \{0,1\}//'; }

cmd="${1:-help}"
[ $# -gt 0 ] && shift
case "$cmd" in
  start) start "$@" ;;
  stop) stop ;;
  restart) stop; start "$@" ;;
  status) status ;;
  logs) logs "$@" ;;
  help | -h | --help) usage ;;
  *) echo "Unknown command: $cmd" >&2; usage >&2; exit 2 ;;
esac
