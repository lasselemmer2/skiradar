#!/bin/bash
# Holt neue Versionen des Freunde-Dienstes von GitHub und baut neu (läuft alle 10 min per systemd-Timer)
set -e
cd /srv/metasnow/src
git fetch -q --depth 1 origin main
if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ] || [ "$1" = "--force" ]; then
  git reset -q --hard origin/main
  cd server && docker compose up -d --build --remove-orphans
  docker image prune -f >/dev/null
  echo "$(date -u) aktualisiert auf $(git rev-parse --short HEAD)"
fi
