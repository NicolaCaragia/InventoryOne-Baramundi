#!/usr/bin/env bash
# Comandi di servizio dalla riga di comando (per esempio se hai perso l'accesso):
#   sudo /opt/inventoryone/scripts/create-admin.sh create-admin nuovo@azienda.it
#   sudo /opt/inventoryone/scripts/create-admin.sh reset-password utente@azienda.it
#   sudo /opt/inventoryone/scripts/create-admin.sh client-token CODICE            nuovo token per il satellite del cliente
#   sudo /opt/inventoryone/scripts/create-admin.sh client-token CODICE --import   importa il token che il satellite usa già
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Esegui come root (sudo)."; exit 1; }
case "${1:-} $#" in
  "create-admin 2"|"reset-password 2"|"client-token 2"|"client-token 3") ;;
  *) echo "Uso: $0 create-admin|reset-password EMAIL  |  client-token CODICE [--import]"; exit 1 ;;
esac
set -a; . /etc/inventoryone/inventoryone.env; set +a
cd /opt/inventoryone/backend
exec runuser -u inventoryone --preserve-environment -- /opt/inventoryone/venv/bin/python -m app.cli "$@"
