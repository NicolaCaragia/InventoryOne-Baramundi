#!/usr/bin/env bash
# Copia di sicurezza del database in /var/backups/inventoryone/inventoryone-AAAA-MM-GG.sql.gz (tiene le ultime 14).
#   sudo /opt/inventoryone/scripts/backup.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Esegui come root (sudo)."; exit 1; }
DIR=/var/backups/inventoryone
mkdir -p "$DIR" && chmod 700 "$DIR"
out="$DIR/inventoryone-$(date +%F).sql.gz"
cd /
runuser -u postgres -- pg_dump --clean --if-exists inventoryone | gzip > "$out.tmp"
mv "$out.tmp" "$out"
ls -1t "$DIR"/inventoryone-*.sql.gz | tail -n +15 | xargs -r rm -f
echo "$(date '+%F %T') backup ok: $out ($(du -h "$out" | cut -f1))"
