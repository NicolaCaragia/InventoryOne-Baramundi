#!/usr/bin/env python3
"""collector-sync: i webhook dei clienti sulla VM collector, presi da InventoryOne.

I clienti li crea un amministratore in InventoryOne, che per ognuno genera il token del satellite. Questo programma
legge dal PostgreSQL di InventoryOne la vista collector_clients (codice, nome e token dei clienti ATTIVI con un token)
e tiene allineati i webhook di Tornado:
- cliente nuovo, token nuovo o nome cambiato → il suo webhook si scrive (o si riscrive);
- cliente dismesso, eliminato o senza token → il suo webhook si toglie: i suoi invii vengono rifiutati;
- se qualcosa è cambiato si riavvia tornado-webhook-collector (si ferma se non resta nessun cliente).
Il codice e il nome che finiscono nei rapporti sono quelli del webhook, cioè del token: non quelli che scrive il satellite.

Lo lancia ogni minuto il timer collector-sync.timer (come root: scrive i webhook e riavvia il servizio).

    collector-sync.py              un giro
    collector-sync.py --dry-run    dice cosa cambierebbe, senza toccare niente

Se il database non risponde non si tocca niente: i webhook restano quelli dell'ultimo giro riuscito.
Se la vista è vuota ma sulla VM ci sono webhook, non si tolgono (probabile errore di configurazione o database
sbagliato): per toglierli davvero tutti, --allow-empty.

Configurazione: le stesse chiavi DB_* del forwarder in /etc/inventoryone-collector/collector.conf (o COLLECTOR_CONF).
Senza DB_HOST (laboratorio senza InventoryOne) non fa niente: i webhook si gestiscono a mano con collector-client.
"""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from forwarder import load_conf  # noqa: E402  (stesso file di configurazione del forwarder)

CONF = os.environ.get("COLLECTOR_CONF", "/etc/inventoryone-collector/collector.conf")
WEBHOOKS = Path(os.environ.get("WEBHOOKS", "/etc/tornado_webhook_collector/webhooks"))
TEMPLATE = Path(os.environ.get("TEMPLATE", "/opt/inventoryone-collector/webhook.json.template"))
TEST = bool(os.environ.get("COLLECTOR_TEST"))     # nelle prove: niente chown né systemctl
CODE_RE = re.compile(r"^[A-Za-z0-9]{3,12}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{24,64}$")
log = logging.getLogger("collector-sync")


def fetch_clients(conf: dict) -> list[tuple[str, str, str]]:
    import psycopg
    params = dict(host=conf["DB_HOST"], port=int(conf["DB_PORT"]), dbname=conf["DB_NAME"], user=conf["DB_USER"],
                  password=conf.get("DB_PASSWORD", ""), sslmode=conf["DB_SSLMODE"], connect_timeout=10,
                  application_name="inventoryone-collector-sync")
    with psycopg.connect(**params) as conn, conn.cursor() as cur:
        cur.execute("SELECT code, name, token FROM collector_clients ORDER BY code")
        return [(str(c), str(n or ""), str(t)) for c, n, t in cur.fetchall()]


def render(template: str, code: str, name: str, token: str) -> str:
    """Il webhook dal modello: i valori passano come stringhe JSON, quindi virgolette o & nel nome non rompono il file."""
    text = template
    for k, v in (("@CODE@", code), ("@NAME@", name), ("@TOKEN@", token)):
        text = text.replace(k, json.dumps(v)[1:-1])
    json.loads(text)   # deve restare JSON valido
    return text


def desired(rows, template: str) -> dict[str, str]:
    """nome del file → contenuto, solo per righe valide (le altre si segnalano e si saltano)."""
    out = {}
    for code, name, token in rows:
        if not CODE_RE.match(code):
            log.warning("cliente %r: codice non valido, saltato", code)
            continue
        if not TOKEN_RE.match(token):
            log.warning("cliente %s: token non valido (servono 24-64 caratteri: lettere, numeri, - e _), saltato", code)
            continue
        out[f"inv-{code}.json"] = render(template, code, name.strip()[:80] or code, token)
    return out


def current() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(WEBHOOKS.glob("inv-*.json"))}


def write(name: str, text: str) -> None:
    path, tmp = WEBHOOKS / name, WEBHOOKS / (name + ".tmp")
    old = os.umask(0o077)
    try:
        tmp.write_text(text, encoding="utf-8")
    finally:
        os.umask(old)
    if not TEST:
        import grp
        os.chown(tmp, 0, grp.getgrnam("tornado").gr_gid)
        os.chmod(tmp, 0o640)
    tmp.replace(path)


def apply_service(any_left: bool) -> None:
    if TEST:
        return
    cmd = ["systemctl", "restart" if any_left else "stop", "tornado-webhook-collector"]
    subprocess.run(cmd, check=True)


def sync(conf: dict, dry_run: bool = False, allow_empty: bool = False) -> int:
    if not conf.get("DB_HOST"):
        log.info("DB_HOST vuoto: nessun InventoryOne da cui leggere i clienti, webhook lasciati come sono")
        return 0
    try:
        rows = fetch_clients(conf)
    except Exception as e:   # database fermo, permessi, vista mancante: non si tocca niente
        log.error("clienti non letti da InventoryOne, webhook lasciati come sono: %s: %s", type(e).__name__,
                  str(e).splitlines()[0] if str(e) else "")
        return 1
    want = desired(rows, TEMPLATE.read_text(encoding="utf-8"))
    have = current()
    if not want and have and not allow_empty:
        log.warning("InventoryOne non ha nessun cliente attivo con token, ma qui ci sono %d webhook: non li tolgo "
                    "(controlla DB_NAME e la vista collector_clients; per toglierli davvero: --allow-empty)", len(have))
        return 1
    add = [n for n in want if n not in have]
    upd = [n for n in want if n in have and have[n] != want[n]]
    rem = [n for n in have if n not in want]
    if not (add or upd or rem):
        return 0
    code = lambda n: n[4:-5]   # noqa: E731  inv-CODICE.json → CODICE
    log.info("%snuovi: %s · aggiornati: %s · tolti: %s", "(prova) " if dry_run else "",
             ", ".join(map(code, add)) or "—", ", ".join(map(code, upd)) or "—", ", ".join(map(code, rem)) or "—")
    if dry_run:
        return 0
    for n in add + upd:
        write(n, want[n])
    for n in rem:
        (WEBHOOKS / n).unlink(missing_ok=True)
    apply_service(bool(want))
    log.info("tornado-webhook-collector %s", "riavviato" if want else "fermato: nessun cliente")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Webhook dei clienti presi da InventoryOne")
    ap.add_argument("--dry-run", action="store_true", help="dice cosa cambierebbe, senza toccare niente")
    ap.add_argument("--allow-empty", action="store_true", help="toglie tutti i webhook se InventoryOne non ha clienti")
    a = ap.parse_args()
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(levelname)s %(message)s")
    return sync(load_conf(CONF), dry_run=a.dry_run, allow_empty=a.allow_empty)


if __name__ == "__main__":
    sys.exit(main())
