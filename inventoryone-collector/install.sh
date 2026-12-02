#!/usr/bin/env bash
# Installa la VM collector (Debian 12 o successiva), quella esposta su Internet che riceve i rapporti degli agent:
#
#   Caddy :443 (self-signed) → Tornado Webhook Collector → Tornado Engine → archivio → forwarder → InventoryOne
#
#   sudo ./collector/install.sh
#
# Tornado non ha pacchetti pronti: si compila dal sorgente (Rust), una volta sola (15-30 minuti con 2 core).
# In alternativa si usano binari già compilati altrove (stessa versione di Debian):
#   sudo TORNADO_BIN_DIR=/percorso/con/i/binari ./collector/install.sh
#   (la cartella deve contenere tornado_engine e tornado_webhook_collector; così sulla VM non servono Rust né compilatore)
# Si può rilanciare: aggiorna file e configurazione; webhook dei clienti, archivio e certificato restano.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TORNADO_REF=${TORNADO_REF:-64a562f324beda1fc6b0ab14b4ba06e286b63008}   # versione di Tornado provata
RUST_TOOLCHAIN=${RUST_TOOLCHAIN:-1.100.0}   # versione di Rust con cui è stata provata la compilazione
TORNADO_BIN_DIR=${TORNADO_BIN_DIR:-}        # binari già compilati (facoltativo, vedi sopra)
BUILD_DIR=/opt/tornado-build
APP_DIR=/opt/inventoryone-collector
CONF_DIR=/etc/inventoryone-collector
CONF=$CONF_DIR/collector.conf
DATA_DIR=/var/lib/inventoryone-collector
ENGINE_DIR=/etc/tornado
COLLECTOR_DIR=/etc/tornado_webhook_collector

if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=; G=; Y=; R=; N=; fi
say()  { printf '%s\n' "$*"; }
ok()   { printf '%s✔%s %s\n' "$G" "$N" "$*"; }
warn() { printf '%s!%s %s\n' "$Y" "$N" "$*"; }
die()  { printf '%s✘ %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
step() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }
conf_get() { [ -f "$CONF" ] && grep -E "^$1=" "$CONF" | head -1 | cut -d= -f2- || true; }
# Prima di ogni domanda si scarta quello che è stato incollato nel frattempo (comandi lanciati mentre lo script lavorava
# verrebbero letti come risposte). Solo da terminale: con le risposte da file o pipe non si tocca niente.
drain() { if [ -t 0 ]; then while read -r -t 0.2 -n 10000 _; do :; done; fi; return 0; }
ask() { local v; drain; read -r -p "$2${3:+ [$3]}: " v || die "Input interrotto."; printf -v "$1" '%s' "${v:-$3}"; }

[ "$(id -u)" -eq 0 ] || die "Lancia lo script con sudo."
. /etc/os-release; case "${ID:-}" in debian|ubuntu) ;; *) die "Sistema non supportato ($ID): serve Debian o Ubuntu." ;; esac
export DEBIAN_FRONTEND=noninteractive

# ---------------------------------------------------------------- domande
step "Configurazione"
say "Questa VM riceve i rapporti degli agent, li archivia e li consegna al database di InventoryOne (VM ToolsCloud)."
ask SITE "Nome o IP con cui gli agent raggiungono questa VM" "$(conf_get PUBLIC_NAME)"
[[ "$SITE" =~ ^[A-Za-z0-9.-]+$ ]] || die "Nome o IP non valido."

# --- database di InventoryOne (PostgreSQL sulla VM ToolsCloud). Vuoto = per ora si archivia soltanto.
say ""
say "Database di InventoryOne (PostgreSQL sulla VM ToolsCloud). Prima, su quella VM: repository inventoryone-database, sql/collector-reports.sql"
ask DB_HOST "Indirizzo del database (Invio = nessuno: per ora si archivia soltanto)" "$(conf_get DB_HOST)"
DB_PORT="$(conf_get DB_PORT)"; DB_NAME="$(conf_get DB_NAME)"; DB_USER="$(conf_get DB_USER)"
DB_PASSWORD="$(conf_get DB_PASSWORD)"; DB_SSLMODE="$(conf_get DB_SSLMODE)"
if [ -n "$DB_HOST" ]; then
  [[ "$DB_HOST" =~ ^[A-Za-z0-9.-]+$ ]] || die "Indirizzo del database non valido."
  ask DB_PORT "Porta" "${DB_PORT:-5432}"; [[ "$DB_PORT" =~ ^[0-9]+$ ]] || die "Porta non valida."
  ask DB_NAME "Nome del database" "${DB_NAME:-inventoryone}"
  ask DB_USER "Utente del collector" "${DB_USER:-inventoryone_collector}"
  drain; read -r -s -p "Password dell'utente ${DB_USER}${DB_PASSWORD:+ [Invio = lascia quella attuale]}: " t; echo
  DB_PASSWORD="${t:-$DB_PASSWORD}"; [ -n "$DB_PASSWORD" ] || die "Password mancante."
  ask DB_SSLMODE "Cifratura verso il database: prefer (se disponibile) o require (obbligatoria)" "${DB_SSLMODE:-prefer}"
  [[ "$DB_SSLMODE" =~ ^(disable|prefer|require|verify-ca|verify-full)$ ]] || die "Valore non valido."
fi
ask RETENTION "Giorni per cui tenere l'archivio dei rapporti" "$(conf_get RETENTION_DAYS)"
RETENTION=${RETENTION:-30}; [[ "$RETENTION" =~ ^[0-9]+$ ]] || die "Numero di giorni non valido."

# ---------------------------------------------------------------- pacchetti
step "Pacchetti"
apt-get update -q >/dev/null
apt-get install -y -q curl ca-certificates openssl python3 python3-psycopg caddy >/dev/null
ok "openssl, python3 (con psycopg per PostgreSQL), caddy"

# ---------------------------------------------------------------- Tornado
INSTALLED_REF=/usr/local/share/inventoryone-collector/tornado-ref   # quale Tornado è installato in /usr/local/bin
install -d -m 755 "$(dirname $INSTALLED_REF)"
if [ -n "$TORNADO_BIN_DIR" ]; then
  step "Tornado (binari già compilati da $TORNADO_BIN_DIR)"
  for b in tornado_engine tornado_webhook_collector; do
    [ -f "$TORNADO_BIN_DIR/$b" ] || die "Manca $TORNADO_BIN_DIR/$b"
  done
  "$TORNADO_BIN_DIR/tornado_engine" --help >/dev/null 2>&1 \
    || die "$TORNADO_BIN_DIR/tornado_engine non parte su questa VM (compilato per un'altra versione di Debian?)"
  systemctl stop tornado-webhook-collector tornado-engine 2>/dev/null || true
  install -m 755 "$TORNADO_BIN_DIR/tornado_engine" "$TORNADO_BIN_DIR/tornado_webhook_collector" /usr/local/bin/
  echo "binari: $(sha256sum /usr/local/bin/tornado_engine | cut -c1-16)" > $INSTALLED_REF
  ok "Installati in /usr/local/bin (nessuna compilazione)"
else
  step "Tornado ($TORNADO_REF, Rust $RUST_TOOLCHAIN)"
  # compatibilità: le installazioni precedenti segnavano la versione in $BUILD_DIR/built-ref
  [ -f $INSTALLED_REF ] || [ ! -f $BUILD_DIR/built-ref ] || cp $BUILD_DIR/built-ref $INSTALLED_REF
  if [ "$(cat $INSTALLED_REF 2>/dev/null)" != "$TORNADO_REF" ] || [ ! -x /usr/local/bin/tornado_engine ]; then
    apt-get install -y -q build-essential pkg-config libssl-dev git >/dev/null
    export RUSTUP_HOME=$BUILD_DIR/rustup CARGO_HOME=$BUILD_DIR/cargo
    if [ ! -x $CARGO_HOME/bin/cargo ]; then
      mkdir -p $BUILD_DIR
      curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --no-modify-path --default-toolchain "$RUST_TOOLCHAIN" >/dev/null
      ok "Rust $RUST_TOOLCHAIN installato in $BUILD_DIR (serve solo per compilare)"
    fi
    # versione di Rust fissata: una nuova versione «stable» potrebbe non compilare più questo Tornado
    # niente «-q»: con rustup 1.29 «-q» esce con errore anche quando la versione c'è già, e lo script si fermava senza dire perché
    $CARGO_HOME/bin/rustup toolchain install --profile minimal "$RUST_TOOLCHAIN" >/dev/null 2>&1 \
      || die "rustup non riesce a installare Rust $RUST_TOOLCHAIN (prova a mano: $CARGO_HOME/bin/rustup toolchain install $RUST_TOOLCHAIN)"
    [ -d $BUILD_DIR/src/.git ] || git clone -q https://github.com/WuerthPhoenix/tornado.git $BUILD_DIR/src
    git -C $BUILD_DIR/src fetch -q origin && git -C $BUILD_DIR/src checkout -q "$TORNADO_REF"
    say "Compilo engine e webhook collector (servono almeno 4 GB di RAM, o swap)..."
    # gli avvisi del compilatore (sul codice di Tornado, innocui) vanno nel log, non a schermo
    ( cd $BUILD_DIR/src && $CARGO_HOME/bin/cargo "+$RUST_TOOLCHAIN" build -q --release -p tornado_engine -p tornado_webhook_collector ) \
      2> $BUILD_DIR/build.log || { tail -n 30 $BUILD_DIR/build.log; die "Compilazione non riuscita (log completo: $BUILD_DIR/build.log)"; }
    systemctl stop tornado-webhook-collector tornado-engine 2>/dev/null || true
    install -s -m 755 $BUILD_DIR/src/target/release/tornado_engine /usr/local/bin/
    install -s -m 755 $BUILD_DIR/src/target/release/tornado_webhook_collector /usr/local/bin/
    echo "$TORNADO_REF" > $INSTALLED_REF
    ok "Compilato e installato in /usr/local/bin"
    # sorgenti, Rust e file intermedi occupano parecchi GB e non servono più per funzionare
    say "  $BUILD_DIR occupa $(du -sh $BUILD_DIR 2>/dev/null | cut -f1): serve solo per ricompilare (nuova versione di Tornado)."
    if [ -t 0 ]; then
      ask DEL_BUILD "  Lo cancello? (s/n; se lo cancelli, un aggiornamento ricompila da zero)" "n"
      case "${DEL_BUILD,,}" in s|si|sì|y|yes) rm -rf "$BUILD_DIR"; ok "Cancellato $BUILD_DIR" ;; *) say "  Lasciato $BUILD_DIR" ;; esac
    fi
  else
    ok "Già compilato a questa versione"
  fi
fi

# ---------------------------------------------------------------- utente, cartelle, file
step "File e configurazione"
id tornado >/dev/null 2>&1 || useradd --system --home-dir $DATA_DIR --shell /usr/sbin/nologin tornado
install -d -o tornado -g tornado -m 750 $DATA_DIR $DATA_DIR/archive $DATA_DIR/forwarder
install -d -m 755 $APP_DIR $ENGINE_DIR $COLLECTOR_DIR
install -d -o root -g tornado -m 750 $COLLECTOR_DIR/webhooks
# 751: Caddy (utente caddy) deve attraversare la cartella per leggere tls/, ma non può elencarla;
# collector.conf (password del database) resta 640 root:tornado
install -d -o root -g tornado -m 751 $CONF_DIR
install -m 755 "$HERE/bin/forwarder.py" $APP_DIR/forwarder.py
install -m 755 "$HERE/bin/collector-sync.py" $APP_DIR/collector-sync.py
install -m 644 "$HERE/config/webhook_collector/webhook.json.template" $APP_DIR/
install -m 755 "$HERE/bin/collector-client" /usr/local/sbin/collector-client
for f in "$HERE"/config/engine/*.toml; do install -m 644 "$f" $ENGINE_DIR/; done
rm -rf $ENGINE_DIR/rules.d && cp -r "$HERE/config/engine/rules.d" $ENGINE_DIR/rules.d && chmod -R a+rX $ENGINE_DIR
install -m 644 "$HERE/config/webhook_collector/webhook_collector.toml" $COLLECTOR_DIR/
/usr/local/bin/tornado_engine --config-dir=$ENGINE_DIR check >/dev/null || die "Configurazione di Tornado non valida"

# ---------------------------------------------------------------- certificato HTTPS
# Il certificato sta in $CONF_DIR/tls: collector.crt (con la catena) e collector.key.
# - se c'è già (per esempio quello fornito da te per il nome DNS pubblico) NON si tocca mai, anche se cambia il nome;
# - se manca se ne crea uno self-signed (5 anni), per il laboratorio.
TLS=$CONF_DIR/tls
install -d -o root -g caddy -m 750 $TLS
if [ -f $TLS/collector.crt ] && [ -f $TLS/collector.key ]; then
  ok "Certificato già presente in $TLS: lo uso così com'è"
else
  if [[ "$SITE" =~ ^[0-9.]+$ ]]; then SAN="IP:$SITE"; else SAN="DNS:$SITE"; fi
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1825 \
    -keyout $TLS/collector.key -out $TLS/collector.crt -subj "/CN=$SITE" -addext "subjectAltName=$SAN" 2>/dev/null
  ok "Nessun certificato in $TLS: creato un self-signed per $SITE, valido 5 anni"
fi
chown root:caddy $TLS/collector.key $TLS/collector.crt; chmod 640 $TLS/collector.key; chmod 644 $TLS/collector.crt
# controlli: il certificato vale per il nome della VM? la chiave è la sua? quando scade?
if [[ "$SITE" =~ ^[0-9.]+$ ]]; then CHK=(-checkip "$SITE"); else CHK=(-checkhost "$SITE"); fi
openssl x509 -in $TLS/collector.crt -noout "${CHK[@]}" | grep -q 'does match' \
  || warn "Il certificato in $TLS/collector.crt NON vale per «$SITE»: i satelliti lo rifiuteranno"
[ "$(openssl x509 -in $TLS/collector.crt -noout -pubkey | openssl sha256)" = "$(openssl pkey -in $TLS/collector.key -pubout | openssl sha256)" ] \
  || die "collector.crt e collector.key non sono della stessa coppia: controlla i file in $TLS"
openssl x509 -in $TLS/collector.crt -noout -checkend $((30*86400)) >/dev/null \
  || warn "Il certificato scade entro 30 giorni ($(openssl x509 -in $TLS/collector.crt -noout -enddate | cut -d= -f2))"
CERT_SUBJ=$(openssl x509 -in $TLS/collector.crt -noout -subject -nameopt RFC2253 | sed 's/^subject=//')
CERT_ISS=$(openssl x509 -in $TLS/collector.crt -noout -issuer -nameopt RFC2253 | sed 's/^issuer=//')
if [ "$CERT_SUBJ" = "$CERT_ISS" ]; then
  CERT_KIND="self-signed: sui satelliti va importato (README del satellite)"
else
  CERT_KIND="emesso da $CERT_ISS (se è un'autorità pubblica, i satelliti lo riconoscono da soli)"
fi
FP=$(openssl x509 -in $TLS/collector.crt -noout -fingerprint -sha256 | cut -d= -f2 | tr -d ':')
# copia della sola parte pubblica, leggibile da tutti: serve per portarla sul satellite con scp (tls/ è riservata a Caddy)
install -m 644 $TLS/collector.crt $CONF_DIR/collector-public.crt

( umask 077; cat > $CONF <<CONF
# VM collector (scritto da collector/install.sh). Dopo una modifica:  sudo systemctl restart inventoryone-forwarder

# --- questa VM
PUBLIC_NAME=$SITE
TLS_FINGERPRINT=$FP
RETENTION_DAYS=$RETENTION

# --- database di InventoryOne (PostgreSQL sulla VM ToolsCloud): qui il forwarder consegna i rapporti
#     DB_HOST vuoto = nessuna consegna, si archivia soltanto. Tabella e utente: repository inventoryone-database, sql/collector-reports.sql
DB_HOST=$DB_HOST
DB_PORT=${DB_PORT:-5432}
DB_NAME=${DB_NAME:-inventoryone}
DB_USER=${DB_USER:-inventoryone_collector}
DB_PASSWORD=$DB_PASSWORD
DB_SSLMODE=${DB_SSLMODE:-prefer}
CONF
)
chown root:tornado $CONF; chmod 640 $CONF
ok "Configurazione in $CONF"

# ---------------------------------------------------------------- servizi
step "Servizi"
install -m 644 "$HERE"/systemd/*.service "$HERE"/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q tornado-engine tornado-webhook-collector inventoryone-forwarder
systemctl restart tornado-engine inventoryone-forwarder
# webhook dei clienti: con InventoryOne (DB_HOST) li tiene allineati collector-sync, ogni minuto; senza, collector-client
if [ -n "$DB_HOST" ]; then systemctl enable -q --now collector-sync.timer; else systemctl disable -q --now collector-sync.timer 2>/dev/null || true; fi
if ls $COLLECTOR_DIR/webhooks/inv-*.json >/dev/null 2>&1; then systemctl restart tornado-webhook-collector
else systemctl stop tornado-webhook-collector 2>/dev/null || true; fi
sed -e "s|@SITE@|$SITE|g" "$HERE/config/Caddyfile.template" > /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 || die "Caddyfile non valido"
systemctl enable -q caddy && systemctl restart caddy
sleep 2
ss -ltn | grep -q ':443 ' || { journalctl -u caddy -n 15 --no-pager; die "Caddy non è in ascolto sulla 443 (messaggi sopra)"; }
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow 443/tcp >/dev/null; ok "ufw: aperta la 443"; fi
ok "tornado-engine, inventoryone-forwarder e caddy attivi (il collector parte con il primo cliente)"

if [ -n "$DB_HOST" ]; then
  out=$(sudo -u tornado python3 $APP_DIR/forwarder.py --check 2>&1) && rc=0 || rc=$?
  # password sbagliata: si può riscrivere subito, senza rilanciare tutto lo script (il forwarder rilegge il file da solo)
  tries=0
  while [ $rc -ne 0 ] && echo "$out" | grep -qi "password authentication failed" && [ $tries -lt 3 ] && [ -t 0 ]; do
    tries=$((tries+1))
    warn "$out"
    drain; read -r -s -p "La password di ${DB_USER} è stata rifiutata. Riscrivila (Invio = rinuncio): " t; echo
    [ -n "$t" ] || break
    DB_PASSWORD="$t" awk '/^DB_PASSWORD=/ { print "DB_PASSWORD=" ENVIRON["DB_PASSWORD"]; next } { print }' "$CONF" > "$CONF.new" \
      && cat "$CONF.new" > "$CONF" && rm -f "$CONF.new"
    systemctl restart inventoryone-forwarder
    out=$(sudo -u tornado python3 $APP_DIR/forwarder.py --check 2>&1) && rc=0 || rc=$?
  done
  if [ $rc -eq 0 ]; then ok "$out"
  else warn "$out"; warn "Controlla su ToolsCloud: collector-reports.sql (repository inventoryone-database), listen_addresses, pg_hba.conf e firewall (vedi collector/README.md)"; fi
  if out=$(python3 $APP_DIR/collector-sync.py --dry-run 2>&1); then ok "collector-sync: clienti letti da InventoryOne ${out:+($(echo "$out" | tail -1))}"
  else warn "collector-sync: $(echo "$out" | tail -1)"; fi
fi

step "Fatto"
say "Indirizzo per i satelliti: https://$SITE/event/inv-CODICE"
say "Certificato:               $CERT_KIND"
say "Impronta del certificato:  $FP  (per confrontarla a mano; il satellite oggi non la controlla)"
say "Certificato per il satellite (self-signed): scp $(logname 2>/dev/null || echo UTENTE)@$SITE:$CONF_DIR/collector-public.crt .   poi importarlo sul satellite (README del satellite)"
if [ -n "$DB_HOST" ]; then
say "Clienti:                   si creano in InventoryOne (con il token); qui arrivano entro un minuto (collector-sync)"
else
say "Primo cliente:             sudo collector-client add CODICE \"Nome\"   (senza InventoryOne, solo laboratorio)"
fi
say "Stato della consegna:      sudo -u tornado python3 $APP_DIR/forwarder.py --status   (e --check)"
say "Archivio:                  $DATA_DIR/archive/<CLIENTE>/<giorno>.jsonl"
