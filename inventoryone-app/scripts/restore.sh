#!/usr/bin/env bash
# Ripristina il database da una copia:
#   sudo /opt/inventoryone/scripts/restore.sh /var/backups/inventoryone/inventoryone-2026-11-06.sql.gz
# ATTENZIONE: sostituisce tutti i dati attuali.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Esegui come root (sudo)."; exit 1; }
[ $# -eq 1 ] && [ -f "$1" ] || { echo "Uso: $0 FILE.sql.gz"; exit 1; }
FILE="$(readlink -f "$1")"
read -r -p "Questo sostituisce i dati attuali con $FILE. Scrivi SI per continuare: " ok
[ "$ok" = "SI" ] || { echo "Annullato."; exit 1; }
systemctl stop inventoryone
cd /
if gunzip -c "$FILE" | runuser -u postgres -- psql -q -d inventoryone -v ON_ERROR_STOP=1 >/dev/null; then
  systemctl start inventoryone
  echo "Ripristino completato."
else
  systemctl start inventoryone
  echo "Ripristino NON riuscito: i messaggi qui sopra spiegano il motivo." >&2
  exit 1
fi
