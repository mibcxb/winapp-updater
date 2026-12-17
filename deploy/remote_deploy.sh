#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -f deploy/.env ]; then
    echo "缺少 deploy/.env：请先按 docs/发布手册.md 填写生产配置。" >&2
    exit 1
fi

mkdir -p build/public
install -m 0644 deploy/home/index.html build/public/index.html
install -m 0644 deploy/home/robots.txt build/public/robots.txt
install -m 0644 deploy/home/favicon.svg deploy/home/favicon.ico build/public/
mkdir -p build/public/WinappUpdater
install -m 0644 deploy/home/winapp-updater/index.html build/public/WinappUpdater/index.html
install -m 0644 deploy/home/winapp-updater/favicon.svg deploy/home/winapp-updater/favicon.ico build/public/WinappUpdater/

COMPOSE=(docker compose --env-file deploy/.env -f deploy/docker-compose.yml)
if [ "${1:-}" = "--tls" ]; then
    COMPOSE+=(-f deploy/docker-compose.tls.yml)
fi

"${COMPOSE[@]}" config --quiet
"${COMPOSE[@]}" up -d --build
"${COMPOSE[@]}" ps

if command -v curl >/dev/null 2>&1; then
    curl -fsS http://127.0.0.1:8000/healthz
else
    "${COMPOSE[@]}" exec -T api python -c \
        "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/healthz').read().decode())"
fi
