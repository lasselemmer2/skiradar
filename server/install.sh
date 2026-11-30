#!/bin/bash
# Einmalige Einrichtung auf dem Server (als root): Datenordner, Timer für Updates, Caddy-Eintrag
set -e
DOMAIN=${1:-metasnow.dach-auktionen.de}
mkdir -p /srv/metasnow/data && chown 1000:1000 /srv/metasnow/data
chmod +x /srv/metasnow/src/server/deploy.sh
cat > /etc/systemd/system/metasnow-deploy.service <<UNIT
[Unit]
Description=MetaSnow-Freunde: Update von GitHub
[Service]
Type=oneshot
ExecStart=/srv/metasnow/src/server/deploy.sh
UNIT
cat > /etc/systemd/system/metasnow-deploy.timer <<UNIT
[Unit]
Description=MetaSnow-Freunde: alle 10 Minuten nach Updates schauen
[Timer]
OnBootSec=2min
OnUnitActiveSec=10min
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now metasnow-deploy.timer
if ! grep -q "$DOMAIN" /etc/caddy/Caddyfile; then
  cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.vor-metasnow
  printf '\n%s {\n    reverse_proxy 127.0.0.1:8787\n    encode gzip zstd\n}\n' "$DOMAIN" >> /etc/caddy/Caddyfile
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && systemctl reload caddy
fi
/srv/metasnow/src/server/deploy.sh --force
sleep 3
curl -fsS http://127.0.0.1:8787/v1/health && echo && echo "MetaSnow-Freunde läuft."
