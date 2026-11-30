#!/usr/bin/env bash
set -euo pipefail

compose=(docker compose --env-file .env.local)
primary_first='app:8000 app-standby:8000'
standby_first='app-standby:8000 app:8000'

app_ready() {
  "${compose[@]}" exec -T "$1" python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=4).close()"
}

start_app() {
  "${compose[@]}" up -d --no-deps --no-build --wait --wait-timeout 180 "$1"
}

prefer_upstreams() {
  # Load the checked-out file even if the running container still has the
  # previous file inode bind-mounted. Reloading keeps the listener open.
  "${compose[@]}" exec -T -e "CWB_UPSTREAMS=$1" caddy \
    caddy reload --config /dev/stdin --adapter caddyfile < caddy/Caddyfile
}

"${compose[@]}" build app app-standby worker
"${compose[@]}" up -d --no-recreate --wait --wait-timeout 90 db

if app_ready app; then
  "${compose[@]}" up -d --no-deps --no-recreate caddy
  prefer_upstreams "$primary_first"
elif app_ready app-standby; then
  # A failed previous rollout may have left the standby serving traffic.
  "${compose[@]}" up -d --no-deps --no-recreate caddy
  prefer_upstreams "$standby_first"
  start_app app
  prefer_upstreams "$primary_first"
else
  # Bootstrap when neither instance is serving yet.
  start_app app
  "${compose[@]}" up -d --no-deps --no-recreate caddy
  prefer_upstreams "$primary_first"
fi

start_app app-standby
prefer_upstreams "$standby_first"
start_app app
prefer_upstreams "$primary_first"
"${compose[@]}" up -d --no-deps --no-build --wait --wait-timeout 60 worker
