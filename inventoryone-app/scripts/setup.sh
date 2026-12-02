#!/usr/bin/env bash
# Installazione guidata di InventoryOne direttamente su Debian (12 o successiva) o Ubuntu (24.04 o successiva).
# Niente Docker: PostgreSQL e Caddy arrivano dai pacchetti del sistema, l'applicazione gira come servizio.
#
#   sudo ./scripts/setup.sh
#
# Fa le domande, installa i pacchetti, crea il database, configura il servizio e l'HTTPS, pianifica il backup.
# Si può rilanciare in qualsiasi momento: per aggiornare dopo un «git pull» o per rifare la configurazione.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"          # la cartella scaricata (dove sta questo script)
cd /                                              # dopo aver trovato SRC: da qui «sudo -u postgres» non protesta se la tua cartella è privata
APP_DIR=/opt/inventoryone                         # dove viene installata l'applicazione
ETC_DIR=/etc/inventoryone
ENV_FILE=$ETC_DIR/inventoryone.env
BACKUP_DIR=/var/backups/inventoryone
SVC_USER=inventoryone
DB_NAME=inventoryone
DB_USER=inventoryone
CA_ROOT=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt

# ---------- aspetto ----------
if [ -t 1 ]; then B=$'\033[1m'; D=$'\033[2m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=; D=; G=; Y=; R=; N=; fi
say()  { printf '%s\n' "$*"; }
ok()   { printf '%s✔%s %s\n' "$G" "$N" "$*"; }
warn() { printf '%s!%s %s\n' "$Y" "$N" "$*"; }
die()  { printf '%s✘ %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
step() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }

# ---------- domande ----------
ask() {  # ask VAR "domanda" "predefinito" [validatore]
  local __var="$1" __q="$2" __def="${3:-}" __val="${4:-}" __ans
  while true; do
    if [ -n "$__def" ]; then read -r -p "$__q [$__def]: " __ans || die "Input interrotto."; __ans="${__ans:-$__def}"
    else read -r -p "$__q: " __ans || die "Input interrotto."; fi
    if [ -z "$__ans" ]; then warn "Serve un valore."; continue; fi
    if [ -n "$__val" ] && ! "$__val" "$__ans"; then continue; fi
    printf -v "$__var" '%s' "$__ans"; return
  done
}
ask_yn() {  # ask_yn "domanda" s|n  -> 0 se sì
  local q="$1" def="${2:-n}" ans hint
  [ "$def" = "s" ] && hint="S/n" || hint="s/N"
  while true; do
    read -r -p "$q [$hint]: " ans || die "Input interrotto."
    ans="${ans:-$def}"
    case "${ans,,}" in s|si|sì|y|yes) return 0 ;; n|no) return 1 ;; *) warn "Rispondi s oppure n." ;; esac
  done
}
valid_host() {
  local h="$1"
  if [[ "$h" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || [[ "$h" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then return 0; fi
  warn "Nome o indirizzo non valido (solo lettere, numeri, punti e trattini)."; return 1
}
valid_email() { [[ "$1" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] && return 0; warn "Email non valida."; return 1; }
password_problem() {
  local p="$1"
  [ "${#p}" -ge 10 ] || { echo "almeno 10 caratteri"; return; }
  [[ "$p" =~ [a-z] ]] && [[ "$p" =~ [A-Z] ]] && [[ "$p" =~ [0-9] ]] || echo "servono maiuscole, minuscole e almeno un numero"
}
rand() { head -c 96 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "$1"; }
detect_host() {
  local ip; ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  if [ -n "$ip" ]; then echo "$ip"; else hostname -f 2>/dev/null || hostname; fi
}
env_get() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | head -1 | cut -d= -f2- || true; }
as_pg()  { runuser -u postgres -- "$@"; }
# esegue un comando dell'applicazione con il suo utente e la sua configurazione
app_run() { ( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR/backend" && runuser -u "$SVC_USER" --preserve-environment -- "$@" ); }

# ---------- controlli iniziali ----------
[ "$(id -u)" -eq 0 ] || die "Esegui come root:  sudo ./scripts/setup.sh"
[ -f "$SRC/backend/requirements.txt" ] || die "Non trovo la cartella backend: lancia lo script dalla cartella del progetto."
command -v apt-get >/dev/null 2>&1 || die "Questo script funziona su Debian e Ubuntu (serve apt)."
command -v systemctl >/dev/null 2>&1 || die "Serve systemd (Debian e Ubuntu lo hanno già)."

cat <<EOF
${B}InventoryOne — installazione su questa macchina${N}
Ti faccio alcune domande (premi Invio per accettare il valore tra parentesi quadre).
Alla fine vedi un riepilogo e confermi prima che io cambi qualcosa.
EOF

# ---------- installazione già presente? ----------
MODE=new ; KEEP_DB_PW="" ; KEEP_SECRET="" ; KEEP_COLLECTOR_URL="$(env_get COLLECTOR_URL)"
if [ -f "$ENV_FILE" ]; then
  step "InventoryOne è già installato su questa macchina"
  say "  1) Aggiorna: installa i file nuovi e riavvia (i dati e la configurazione restano) — da usare dopo «git pull»"
  say "  2) Rifai la configurazione: indirizzo, certificato, backup (i dati restano)"
  say "  3) Esci"
  while true; do
    read -r -p "Scelta [1]: " c || die "Input interrotto."
    case "${c:-1}" in
      1) MODE=update; break ;;
      2) MODE=reconfig; KEEP_DB_PW="$(env_get DB_PASSWORD)"; KEEP_SECRET="$(env_get SECRET_KEY)"; break ;;
      3) exit 0 ;;
      *) warn "Scegli 1, 2 o 3." ;;
    esac
  done
fi

ADMIN_EMAIL="" ; ADMIN_PASSWORD="" ; GENERATED=0 ; SEED_DEMO=0 ; BACKUP=keep ; BK_TIME="02:30"

# Un'installazione interrotta a metà (per esempio per un errore dopo la configurazione) lascia il file di
# configurazione ma niente HTTPS e nessun amministratore: «Aggiorna» non li rifarebbe mai. Lo si capisce e si ripara.
NO_ADMIN=0
if [ -f "$ENV_FILE" ]; then
  [ "$(as_pg psql -d "$DB_NAME" -tAc "select count(*) from users where role='admin'" 2>/dev/null | tr -d '[:space:]')" -ge 1 ] 2>/dev/null || NO_ADMIN=1
  if [ "$MODE" = update ] && { [ ! -f /etc/caddy/Caddyfile ] || ! grep -q "InventoryOne" /etc/caddy/Caddyfile || [ "$NO_ADMIN" -eq 1 ]; }; then
    warn "L'installazione precedente non era arrivata in fondo (manca l'HTTPS o l'amministratore): rifaccio anche la configurazione."
    MODE=reconfig; KEEP_DB_PW="$(env_get DB_PASSWORD)"; KEEP_SECRET="$(env_get SECRET_KEY)"
  fi
fi

if [ "$MODE" != update ]; then
  step "1/5  Indirizzo del sito"
  say "Il nome (es. inventario.lan) o l'IP con cui aprirai il sito dal browser."
  say "${D}Con un nome serve un record DNS (o una riga nel file hosts dei PC) che punti a questa macchina.${N}"
  ask HOST "Nome o IP" "$(env_get SITE_ADDRESS | grep . || detect_host)" valid_host

  step "2/5  Certificato HTTPS"
  say "  1) Rete interna: certificato emesso da questa macchina (il browser avvisa finché non installi il certificato radice)"
  say "  2) Dominio pubblico: certificato gratuito Let's Encrypt (la macchina deve essere raggiungibile da Internet sulle porte 80 e 443)"
  while true; do
    read -r -p "Scelta [1]: " c || die "Input interrotto."
    case "${c:-1}" in
      1) CADDY_TLS="internal"; break ;;
      2) if [[ "$HOST" =~ ^[0-9.]+$ ]]; then warn "Let's Encrypt non funziona con un indirizzo IP: serve un nome di dominio."; continue; fi
         ask LE_EMAIL "Email per gli avvisi di scadenza del certificato" "" valid_email; CADDY_TLS="$LE_EMAIL"; break ;;
      *) warn "Scegli 1 o 2." ;;
    esac
  done

  step "3/5  Amministratore"
  if [ "$MODE" = reconfig ]; then
    say "Gli utenti esistenti restano. ${D}(Password persa? Dopo: sudo ./scripts/create-admin.sh reset-password EMAIL)${N}"
    if [ "$NO_ADMIN" -eq 1 ]; then
      say "Non c'è ancora nessun amministratore: creiamolo ora."
      ask ADMIN_EMAIL "Email dell'amministratore" "" valid_email
    elif ask_yn "Vuoi creare un altro amministratore?" n; then ask ADMIN_EMAIL "Email del nuovo amministratore" "" valid_email; fi
  else
    ask ADMIN_EMAIL "Email dell'amministratore" "" valid_email
  fi
  if [ -n "$ADMIN_EMAIL" ]; then
    say "Password: scrivila (non si vede mentre digiti) oppure premi Invio per farla generare."
    while true; do
      read -r -s -p "Password: " P1 || die "Input interrotto."; echo
      if [ -z "$P1" ]; then ADMIN_PASSWORD="$(rand 14)Aa1"; GENERATED=1; ok "Password generata (te la mostro alla fine)."; break; fi
      prob="$(password_problem "$P1")"
      if [ -n "$prob" ]; then warn "Password troppo debole: $prob."; continue; fi
      read -r -s -p "Ripeti la password: " P2 || die "Input interrotto."; echo
      if [ "$P1" != "$P2" ]; then warn "Le due password non coincidono."; continue; fi
      ADMIN_PASSWORD="$P1"; break
    done
  fi

  step "4/5  Dati iniziali"
  if [ "$MODE" = new ]; then
    if ask_yn "Carico due clienti di esempio (con un collega finto) per provare? (se no, parti da un archivio vuoto)" n; then SEED_DEMO=1; fi
  else
    say "I dati presenti restano come sono."
  fi

  step "5/5  Copie di sicurezza"
  if ask_yn "Pianifico una copia giornaliera del database (si tengono le ultime 14)?" s; then
    BACKUP=yes
    while true; do
      ask BK_TIME "A che ora (HH:MM)" "02:30"
      if [[ "$BK_TIME" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]]; then break; fi
      warn "Scrivi l'ora come HH:MM, per esempio 02:30."
    done
  else
    BACKUP=no
  fi

  # indirizzo della VM collector: serve solo a mostrare l'URL del webhook quando si crea un cliente
  if [ -z "$KEEP_COLLECTOR_URL" ]; then
    while true; do
      read -r -p "Indirizzo della VM collector, es. https://10.0.0.5 (Invio = lo imposti dopo): " KEEP_COLLECTOR_URL || die "Input interrotto."
      KEEP_COLLECTOR_URL="${KEEP_COLLECTOR_URL%/}"
      [ -z "$KEEP_COLLECTOR_URL" ] && break
      [[ "$KEEP_COLLECTOR_URL" =~ ^https?://[A-Za-z0-9.:-]+$ ]] && break
      warn "Scrivilo come https://nome-o-ip"
    done
  fi

  step "Riepilogo"
  say "  Indirizzo del sito:    https://$HOST"
  [ "$CADDY_TLS" = "internal" ] && say "  Certificato:           emesso da questa macchina (rete interna)" || say "  Certificato:           Let's Encrypt ($CADDY_TLS)"
  if [ -n "$ADMIN_EMAIL" ]; then
    say "  Amministratore:        $ADMIN_EMAIL"
    [ "$GENERATED" -eq 1 ] && say "  Password:              generata automaticamente" || say "  Password:              quella che hai scritto"
  fi
  [ "$MODE" = new ] && { [ "$SEED_DEMO" -eq 1 ] && say "  Dati:                  due clienti di esempio" || say "  Dati:                  archivio vuoto"; }
  [ "$BACKUP" = yes ] && say "  Copia giornaliera:     ogni giorno alle $BK_TIME in $BACKUP_DIR" || say "  Copia giornaliera:     no"
  say "  Si installano:         PostgreSQL, Caddy e Python (dai pacchetti del sistema), l'applicazione in $APP_DIR"
  echo
  ask_yn "Procedo con l'installazione?" s || { say "Annullato: non ho cambiato nulla."; exit 0; }
else
  HOST="$(env_get SITE_ADDRESS)"
fi

# ---------- pacchetti ----------
step "Pacchetti del sistema"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv postgresql caddy cron curl ca-certificates >/dev/null
PYV="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || die "Serve Python 3.11 o successivo (qui c'è $PYV): usa Debian 12 o Ubuntu 24.04."
ok "PostgreSQL, Caddy e Python $PYV installati"

# ---------- utente e file dell'applicazione ----------
step "Applicazione"
id "$SVC_USER" >/dev/null 2>&1 || useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$SVC_USER"
systemctl stop inventoryone 2>/dev/null || true
mkdir -p "$APP_DIR" "$ETC_DIR"
rm -rf "$APP_DIR/backend" "$APP_DIR/scripts"
cp -a "$SRC/backend" "$APP_DIR/backend"
cp -a "$SRC/scripts" "$APP_DIR/scripts"
rm -rf "$APP_DIR/backend/tests"
find "$APP_DIR/backend" -name __pycache__ -type d -prune -exec rm -rf {} +
chmod +x "$APP_DIR"/scripts/*.sh
chown -R root:root "$APP_DIR/backend" "$APP_DIR/scripts"     # il servizio legge il codice ma non può modificarlo
# i file arrivati con scp, o da uno ZIP aperto su Windows, hanno cartelle chiuse (solo il proprietario): il servizio deve poterle leggere
chmod -R u=rwX,go=rX "$APP_DIR/backend" "$APP_DIR/scripts"
ok "File copiati in $APP_DIR"

[ -x "$APP_DIR/venv/bin/python" ] || python3 -m venv "$APP_DIR/venv"
# --require-hashes: ogni pacchetto scaricato deve avere l'hash scritto nel file, altrimenti l'installazione si ferma
"$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check --require-hashes -r "$APP_DIR/backend/requirements-pip.txt"
"$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check --require-hashes -r "$APP_DIR/backend/requirements.txt"
ok "Componenti Python installati"

# ---------- database ----------
if [ "$MODE" != update ]; then
  step "Database"
  systemctl enable --now postgresql >/dev/null 2>&1
  for _ in $(seq 1 30); do as_pg pg_isready -q && break; sleep 1; done
  as_pg pg_isready -q || die "PostgreSQL non risponde: controlla con  systemctl status postgresql"
  DB_PASSWORD="${KEEP_DB_PW:-$(rand 28)}"
  if [ "$(as_pg psql -Atc "select 1 from pg_roles where rolname='$DB_USER'")" = 1 ]; then verb=alter; else verb=create; fi
  # la password arriva a psql da una variabile d'ambiente (\getenv) e la quota psql stesso (:'pw'):
  # non compare nella riga di comando (ps) e un apice nella password non rompe il comando
  IO_DB_PW="$DB_PASSWORD" runuser -u postgres --whitelist-environment=IO_DB_PW -- psql -q -v ON_ERROR_STOP=1 <<SQL
\\getenv pw IO_DB_PW
$verb role $DB_USER with login password :'pw';
SQL
  [ "$(as_pg psql -Atc "select 1 from pg_database where datname='$DB_NAME'")" = 1 ] || as_pg createdb -O "$DB_USER" -E UTF8 "$DB_NAME"
  ok "Database «$DB_NAME» pronto (raggiungibile solo da questa macchina)"

  # ---------- configurazione ----------
  umask 077
  cat > "$ENV_FILE" <<ENV
# Configurazione di InventoryOne (scritta da scripts/setup.sh). Dopo una modifica:  sudo systemctl restart inventoryone
SITE_ADDRESS=$HOST
PUBLIC_URL=https://$HOST
CADDY_TLS=$CADDY_TLS
DB_PASSWORD=$DB_PASSWORD
DATABASE_URL=postgresql://$DB_USER:$DB_PASSWORD@127.0.0.1:5432/$DB_NAME
SECRET_KEY=${KEEP_SECRET:-$(rand 64)}
COOKIE_SECURE=1
SESSION_HOURS=12
ENABLE_DOCS=0
# indirizzo pubblico della VM collector (es. https://collector.esempio.it): mostrato alla creazione di un cliente
COLLECTOR_URL=$KEEP_COLLECTOR_URL
ENV
  umask 022
  chown root:"$SVC_USER" "$ENV_FILE"; chmod 640 "$ENV_FILE"
  ok "Configurazione scritta in $ENV_FILE"
fi

# comando di servizio:  sudo inventoryone-cli process-collector | reprocess-collector | create-admin EMAIL | ...
cat > /usr/local/sbin/inventoryone-cli <<CLI
#!/bin/bash
# scritto da scripts/setup.sh: lancia «python -m app.cli» con la configurazione del servizio
[ "\$(id -u)" -eq 0 ] || { echo "Lancialo con sudo." >&2; exit 1; }
exec sudo -u $SVC_USER bash -c 'set -a; . $ENV_FILE; set +a; cd $APP_DIR/backend; exec $APP_DIR/venv/bin/python -m app.cli "\$@"' _ "\$@"
CLI
chmod 755 /usr/local/sbin/inventoryone-cli

# ---------- tabelle, primo amministratore, dati di esempio ----------
app_run "$APP_DIR/venv/bin/alembic" upgrade head >/dev/null 2>&1 || app_run "$APP_DIR/venv/bin/alembic" upgrade head
ok "Database aggiornato all'ultima versione"
if [ -n "$ADMIN_EMAIL" ]; then
  if out="$(INVENTORYONE_NEW_PASSWORD="$ADMIN_PASSWORD" app_run "$APP_DIR/venv/bin/python" -m app.cli create-admin "$ADMIN_EMAIL" 2>&1)"; then
    ok "Amministratore $ADMIN_EMAIL creato"
  else
    warn "Amministratore non creato: $out"; GENERATED=0; ADMIN_PASSWORD=""
  fi
fi
if [ "$SEED_DEMO" -eq 1 ]; then app_run "$APP_DIR/venv/bin/python" -m app.cli seed-demo >/dev/null && ok "Clienti di esempio caricati"; fi

# ---------- servizio ----------
step "Servizio"
install -m 644 "$SRC/deploy/inventoryone.service" /etc/systemd/system/inventoryone.service
systemctl daemon-reload
systemctl enable inventoryone >/dev/null 2>&1
systemctl restart inventoryone
printf 'Attendo che il servizio risponda'
READY=0
for _ in $(seq 1 45); do
  if curl -fsS -m 3 --noproxy '*' http://127.0.0.1:8000/healthz >/dev/null 2>&1; then READY=1; break; fi
  printf '.'; sleep 1
done
echo
[ "$READY" -eq 1 ] || die "Il servizio non risponde. Guarda i messaggi con:  journalctl -u inventoryone -n 50"
ok "InventoryOne è attivo (riparte da solo all'avvio della macchina)"

# ---------- HTTPS ----------
if [ "$MODE" != update ]; then
  step "HTTPS"
  if [ -f /etc/caddy/Caddyfile ] && ! grep -q "InventoryOne" /etc/caddy/Caddyfile && [ ! -f /etc/caddy/Caddyfile.originale ]; then cp -p /etc/caddy/Caddyfile /etc/caddy/Caddyfile.originale; fi
  sed -e "s|@SITE@|$HOST|g" -e "s|@TLS@|$CADDY_TLS|g" "$SRC/deploy/Caddyfile.template" > /etc/caddy/Caddyfile
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 || die "Configurazione di Caddy non valida: controlla /etc/caddy/Caddyfile"
  systemctl enable caddy >/dev/null 2>&1
  systemctl restart caddy
  HTTPS_OK=0
  for _ in $(seq 1 30); do
    if curl -kfsS -m 3 --noproxy '*' --resolve "$HOST:443:127.0.0.1" "https://$HOST/healthz" >/dev/null 2>&1; then HTTPS_OK=1; break; fi
    sleep 1
  done
  if [ "$HTTPS_OK" -eq 1 ]; then ok "Il sito risponde in HTTPS"
  elif [ "$CADDY_TLS" = internal ]; then die "Caddy non risponde in HTTPS. Guarda i messaggi con:  journalctl -u caddy -n 50"
  else warn "Il certificato Let's Encrypt non è ancora pronto: controlla che il dominio punti a questa macchina e che le porte 80 e 443 siano aperte (journalctl -u caddy -n 50)."; fi
  if [ "$CADDY_TLS" = internal ]; then
    for _ in $(seq 1 10); do [ -f "$CA_ROOT" ] && break; sleep 1; done
    if [ -f "$CA_ROOT" ]; then install -m 644 "$CA_ROOT" "$SRC/inventoryone-root.crt" && ok "Certificato radice copiato in $SRC/inventoryone-root.crt"; fi
  fi

  # ---------- firewall ----------
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
    if ask_yn "Il firewall ufw è attivo: apro le porte 80 e 443?" s; then ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ok "Porte 80 e 443 aperte"; fi
  fi

  # ---------- backup ----------
  mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
  if [ "$BACKUP" = yes ]; then
    mm="${BK_TIME#*:}"; hh="${BK_TIME%:*}"
    echo "$((10#$mm)) $((10#$hh)) * * * root $APP_DIR/scripts/backup.sh >> $BACKUP_DIR/backup.log 2>&1" > /etc/cron.d/inventoryone-backup
    chmod 644 /etc/cron.d/inventoryone-backup
    systemctl enable --now cron >/dev/null 2>&1 || true
    ok "Copia giornaliera pianificata alle $BK_TIME in $BACKUP_DIR"
  elif [ "$BACKUP" = no ]; then
    rm -f /etc/cron.d/inventoryone-backup
  fi
fi

# ---------- conclusione ----------
step "Fatto!"
say "  Apri:       ${B}https://$HOST${N}"
say "  Admin:      ${B}https://$HOST/director${N}   ${D}(le funzioni di amministrazione compaiono solo qui)${N}"
if [ -n "$ADMIN_EMAIL" ] && [ -n "$ADMIN_PASSWORD" ]; then
  say "  Email:      $ADMIN_EMAIL"
  if [ "$GENERATED" -eq 1 ]; then say "  Password:   ${B}$ADMIN_PASSWORD${N}   ${D}(per «Abilita admin» su /director; annotala ora: non è salvata da nessuna parte. Cambiala subito)${N}"
  else say "  Password:   quella che hai scelto"; fi
fi
say
say "Comandi utili:"
say "  • Stato e messaggi:     sudo systemctl status inventoryone   ·   sudo journalctl -u inventoryone -n 50"
say "  • Elaborare i rapporti: sudo inventoryone-cli process-collector   ${D}(di norma lo fa il servizio da solo)${N}"
say "  • Copia di sicurezza:   sudo $APP_DIR/scripts/backup.sh"
say "  • Ripristino:           sudo $APP_DIR/scripts/restore.sh FILE"
say "  • Password persa:       sudo $APP_DIR/scripts/create-admin.sh reset-password EMAIL"
say "  • Aggiornare:           git pull, poi di nuovo  sudo ./scripts/setup.sh  e scegli 1"
if [ "$MODE" != update ] && [ "${CADDY_TLS:-}" = internal ]; then
  say "  • Avviso del browser sul certificato: installa sui dispositivi il file  $SRC/inventoryone-root.crt  (vedi README)"
fi
