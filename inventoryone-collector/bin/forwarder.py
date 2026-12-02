#!/usr/bin/env python3
"""Forwarder della VM collector: consegna i rapporti che Tornado ha archiviato.

Tornado scrive ogni rapporto ricevuto in  ARCHIVE_DIR/<CLIENTE>/<AAAA-MM-GG>.jsonl  (un evento per riga).
Il forwarder legge questi file, consegna ogni rapporto e ricorda fin dove è arrivato (STATE_FILE): se la
destinazione non risponde, riprova al giro successivo, anche dopo giorni. Nessun rapporto si perde.

    forwarder.py            gira sempre (servizio inventoryone-forwarder), un giro ogni INTERVAL secondi
    forwarder.py --once     un solo giro (per le prove)
    forwarder.py --status   destinazione e cosa aspetta di essere consegnato
    forwarder.py --check    prova la connessione alla destinazione

Configurazione (righe CHIAVE=valore) in /etc/inventoryone-collector/collector.conf, o nel file in COLLECTOR_CONF.
Destinazione: il PostgreSQL di InventoryOne (VM ToolsCloud), tabella collector_reports, una riga per rapporto.
    DB_HOST (vuoto = nessuna consegna, si archivia soltanto), DB_PORT (5432), DB_NAME (inventoryone),
    DB_USER (inventoryone_collector), DB_PASSWORD, DB_SSLMODE (prefer; require per obbligare la cifratura)
La tabella e l'utente si creano con il repository inventoryone-database, sql/collector-reports.sql: l'utente può solo inserire lì.
Ogni riga ha una chiave (file e posizione nell'archivio): se un rapporto viene riconsegnato, non si duplica.

Altre chiavi: RETENTION_DAYS (30) giorni di archivio già consegnato e di rapporti rifiutati; ARCHIVE_DIR, STATE_FILE, REJECTED_DIR,
INTERVAL (30 secondi) cambiano solo per le prove.

Ogni rapporto consegnato porta con sé codice e nome del cliente presi dal webhook (VM), non dall'agent; se l'agent
si dichiara un altro cliente lo si segnala nel log. Esito di una consegna: riuscita · rifiutata per sempre (dati non
validi: la riga va in REJECTED_DIR) · da ripetere (destinazione ferma o irraggiungibile: ci si ferma e si riprova).
"""
import argparse
import datetime as dt
import json
import logging
import os
import re
import signal
import sys
import time
from pathlib import Path

CONF = os.environ.get("COLLECTOR_CONF", "/etc/inventoryone-collector/collector.conf")
FILE_RE = re.compile(r"^(?P<client>[A-Za-z0-9]{3,12})/(?P<day>\d{4}-\d{2}-\d{2})\.jsonl$")
OK, REJECT, RETRY = "riuscita", "rifiutata", "riprova"
log = logging.getLogger("forwarder")
stop = False


def load_conf(path: str) -> dict:
    conf = {"ARCHIVE_DIR": "/var/lib/inventoryone-collector/archive",
            "STATE_FILE": "/var/lib/inventoryone-collector/forwarder/state.json",
            "REJECTED_DIR": "/var/lib/inventoryone-collector/forwarder/rejected",
            "RETENTION_DAYS": "30", "INTERVAL": "30",
            "DB_PORT": "5432", "DB_NAME": "inventoryone", "DB_USER": "inventoryone_collector", "DB_SSLMODE": "prefer"}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    conf[k.strip()] = v.strip()
    return conf


# ==================================================================== destinazioni
class Database:
    """PostgreSQL di InventoryOne: una riga per rapporto in collector_reports."""
    SQL = ("INSERT INTO collector_reports (source, client_code, client_name, agent_client, agent_id, agent_host, received_at, report) "
           "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING")

    def __init__(self, conf: dict):
        import psycopg  # solo se serve: in modalità api o archivio non è richiesto
        from psycopg.types.json import Jsonb
        self.Jsonb = Jsonb
        self.psycopg = psycopg
        self.params = dict(host=conf["DB_HOST"], port=int(conf["DB_PORT"]), dbname=conf["DB_NAME"], user=conf["DB_USER"],
                           password=conf.get("DB_PASSWORD", ""), sslmode=conf["DB_SSLMODE"], connect_timeout=10,
                           application_name="inventoryone-collector")
        self.conn = None
        self.name = f"database {conf['DB_USER']}@{conf['DB_HOST']}:{conf['DB_PORT']}/{conf['DB_NAME']}"

    def _connect(self):
        if self.conn is None or self.conn.closed:
            self.conn = self.psycopg.connect(**self.params, autocommit=True)
        return self.conn

    def deliver(self, item: dict) -> tuple[str, str]:
        pg = self.psycopg
        try:
            with self._connect().cursor() as cur:
                cur.execute(self.SQL, (item["source"], item["client_code"], item["client_name"], item["agent_client"],
                                       item["agent_id"], item["agent_host"], item["received_at"],
                                       self.Jsonb(item["report"])))
                return OK, "inserito" if cur.rowcount else "già presente"
        except (pg.DataError, pg.errors.NotNullViolation, pg.errors.CheckViolation) as e:
            return REJECT, f"{type(e).__name__}: {str(e).splitlines()[0]}"
        except pg.Error as e:
            # connessione, permessi, tabella mancante...: i dati sono buoni, si riprova più tardi
            if self.conn is not None:
                try:
                    self.conn.close()
                except pg.Error:
                    pass
            self.conn = None
            return RETRY, f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"

    def check(self) -> str:
        with self._connect().cursor() as cur:
            cur.execute("SELECT current_user, version()")
            user, ver = cur.fetchone()
            cur.execute("SELECT has_table_privilege('collector_reports', 'INSERT'), has_table_privilege('collector_reports', 'SELECT')")
            ins, sel = cur.fetchone()
        return (f"connesso come {user} ({ver.split(',')[0]}); collector_reports: inserire={'sì' if ins else 'NO'}, "
                f"leggere={'sì (troppi permessi)' if sel else 'no (giusto)'}")



def destination(conf: dict):
    return Database(conf) if conf.get("DB_HOST") else None


# ==================================================================== stato e archivio
class State:
    """Per ogni file dell'archivio: quanti byte sono già stati consegnati."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.offsets = json.loads(path.read_text(encoding="utf-8")).get("files", {})
        except (OSError, ValueError):
            self.offsets = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"files": self.offsets}, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)  # scrittura atomica: lo stato non resta mai a metà


def cut(v, n: int) -> str:
    return str(v or "")[:n]


class Forwarder:
    def __init__(self, conf: dict):
        self.archive = Path(conf["ARCHIVE_DIR"])
        self.state = State(Path(conf["STATE_FILE"]))
        self.rejected = Path(conf["REJECTED_DIR"])
        self.retention = int(conf["RETENTION_DAYS"])
        self.dest = destination(conf)

    def files(self) -> list[tuple[str, Path]]:
        out = []
        if self.archive.is_dir():
            for p in sorted(self.archive.glob("*/*.jsonl")):
                rel = p.relative_to(self.archive).as_posix()
                if FILE_RE.match(rel):
                    out.append((rel, p))
        return out

    def pending(self) -> dict:
        return {rel: p.stat().st_size - self.state.offsets.get(rel, 0) for rel, p in self.files()
                if p.stat().st_size > self.state.offsets.get(rel, 0)}

    def reject(self, client: str, line: bytes, why: str) -> None:
        self.rejected.mkdir(parents=True, exist_ok=True)
        with open(self.rejected / f"{client}.jsonl", "ab") as f:
            f.write(json.dumps({"motivo": why, "riga": line.decode(errors="replace")}, ensure_ascii=False).encode() + b"\n")

    @staticmethod
    def item(rel: str, offset: int, line: bytes) -> dict:
        """Dalla riga dell'archivio al rapporto da consegnare. Cliente (codice e nome) dal webhook, non dall'agent."""
        ev = json.loads(line)
        p = ev["payload"]
        report = json.loads(p["report"])
        if not isinstance(report, dict):
            raise ValueError("il rapporto non è un oggetto JSON")
        agent = report.get("agent") or {}
        declared = cut(p.get("agent_client") or (report.get("client") or {}).get("code", ""), 12)
        if declared and declared.upper() != str(p["client"]).upper():
            log.warning("[%s] l'agent si dichiara cliente %r ma usa il webhook di %s: controlla il suo config.json",
                        rel, declared, p["client"])
        received = dt.datetime.fromtimestamp(int(ev["created_ms"]) / 1000, tz=dt.timezone.utc)
        return {"source": f"{rel}:{offset}", "client_code": cut(p["client"], 12), "client_name": cut(p.get("client_name"), 80),
                "agent_client": declared, "agent_id": cut(agent.get("id"), 64), "agent_host": cut(agent.get("host"), 64),
                "received_at": received, "report": report}

    def forward_file(self, rel: str, path: Path) -> bool:
        """Consegna le righe nuove di un file. False = destinazione non disponibile: fermarsi qui per questo giro."""
        client = FILE_RE.match(rel).group("client")
        offset = self.state.offsets.get(rel, 0)
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
        for line in data.split(b"\n")[:-1]:  # solo righe complete: l'ultima potrebbe essere ancora in scrittura
            if stop:
                return False
            if line.strip():
                try:
                    it = self.item(rel, offset, line)
                except (ValueError, KeyError, TypeError, AttributeError) as e:
                    log.error("[%s] riga non valida, scartata: %s", rel, e)
                    self.reject(client, line, f"riga non valida: {e}")
                else:
                    esito, detail = self.dest.deliver(it)
                    if esito == RETRY:
                        log.warning("[%s] %s non disponibile (%s): riprovo al prossimo giro", rel, self.dest.name, detail)
                        return False
                    if esito == REJECT:
                        log.error("[%s] rapporto rifiutato (%s): messo in rejected/", rel, detail)
                        self.reject(client, line, detail)
                    else:
                        log.info("[%s] rapporto di %s consegnato: %s", rel, it["agent_host"] or "?", detail)
            offset += len(line) + 1
            self.state.offsets[rel] = offset
            self.state.save()
        return True

    def _move_to_rejected(self, client: str, p: Path) -> Path:
        """Sposta un intero file dell'archivio in REJECTED_DIR/<cliente>/ (senza sovrascrivere niente)."""
        dest_dir = self.rejected / client
        dest_dir.mkdir(parents=True, exist_ok=True)
        target, n = dest_dir / p.name, 1
        while target.exists():
            target, n = dest_dir / f"{p.stem}.{n}{p.suffix}", n + 1
        os.replace(p, target)
        return target

    def cleanup(self) -> None:
        """Toglie i file più vecchi di RETENTION_DAYS, ma solo se già consegnati (o se non c'è destinazione).

        Il giorno nel nome del file arriva dall'agent: un giorno impossibile (es. 2026-19-39) o nel futuro non deve
        bloccare la pulizia degli altri file. Un file con giorno impossibile, una volta consegnato, si sposta in
        REJECTED_DIR/<cliente>/; uno con giorno futuro si consegna normalmente e si segnala nel log.
        """
        today = dt.date.today()
        limit = today - dt.timedelta(days=self.retention)
        tomorrow = today + dt.timedelta(days=1)   # un giorno di tolleranza per i fusi orari
        future = []
        for rel, p in self.files():
            try:
                m = FILE_RE.match(rel)
                done = self.dest is None or self.state.offsets.get(rel, 0) >= p.stat().st_size
                try:
                    day = dt.date.fromisoformat(m.group("day"))
                except ValueError:
                    if done:
                        target = self._move_to_rejected(m.group("client"), p)
                        self.state.offsets.pop(rel, None)
                        log.warning("[%s] giorno non valido nel nome del file: spostato in %s", rel, target)
                    else:
                        log.warning("[%s] giorno non valido nel nome del file: lo sposto dopo la consegna", rel)
                    continue
                if day > tomorrow:
                    future.append(rel)
                    continue
                if day < limit and done:
                    p.unlink()
                    self.state.offsets.pop(rel, None)
                    log.info("[%s] più vecchio di %d giorni: tolto dall'archivio", rel, self.retention)
            except OSError as e:   # un file che non si riesce a leggere o spostare non ferma gli altri
                log.error("[%s] pulizia non riuscita: %s", rel, e)
        if future:
            log.warning("file con giorno nel futuro (controlla l'orologio dei server dei clienti): %s", ", ".join(future))
        self.cleanup_rejected()
        known = {rel for rel, _ in self.files()}
        for rel in [r for r in self.state.offsets if r not in known]:
            self.state.offsets.pop(rel)
        self.state.save()

    def rejected_files(self) -> list[Path]:
        return sorted(self.rejected.rglob("*.jsonl")) if self.rejected.is_dir() else []

    def rejected_count(self) -> int:
        """Rapporti rifiutati ancora conservati (righe dei file in REJECTED_DIR)."""
        n = 0
        for p in self.rejected_files():
            try:
                with open(p, "rb") as f:
                    n += sum(1 for line in f if line.strip())
            except OSError:
                pass
        return n

    def cleanup_rejected(self) -> None:
        """Anche i rapporti rifiutati si tengono RETENTION_DAYS giorni (dall'ultima modifica del file)."""
        limit = time.time() - self.retention * 86400
        for p in self.rejected_files():
            try:
                if p.stat().st_mtime < limit:
                    p.unlink()
                    log.info("[rejected/%s] più vecchio di %d giorni: tolto", p.relative_to(self.rejected).as_posix(), self.retention)
            except OSError as e:
                log.error("[rejected/%s] pulizia non riuscita: %s", p.name, e)

    def cycle(self) -> None:
        if self.dest:
            for rel, path in self.files():
                if not self.forward_file(rel, path):
                    break
        self.cleanup()


def main() -> int:
    ap = argparse.ArgumentParser(description="Consegna i rapporti archiviati da Tornado")
    ap.add_argument("--once", action="store_true", help="un solo giro")
    ap.add_argument("--status", action="store_true", help="destinazione e cosa aspetta di essere consegnato")
    ap.add_argument("--check", action="store_true", help="prova la connessione alla destinazione")
    a = ap.parse_args()
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(levelname)s %(message)s")
    conf = load_conf(CONF)
    fw = Forwarder(conf)
    where = fw.dest.name if fw.dest else "nessuna (si archivia soltanto)"

    if a.status:
        pend = fw.pending()
        print(f"Destinazione: {where}")
        print(f"File in archivio: {len(fw.files())}; da consegnare: {len(pend)}")
        for rel, n in pend.items():
            print(f"  {rel}: {n} byte")
        rej = fw.rejected_count()
        print(f"Rapporti rifiutati conservati: {rej}" + (f" (in {fw.rejected})" if rej else ""))
        return 0
    if a.check:
        if not fw.dest:
            print("Nessuna destinazione configurata (DB_HOST in collector.conf)")
            return 1
        try:
            print(f"{where}: {fw.dest.check()}")
            return 0
        except Exception as e:
            print(f"{where}: NON raggiungibile: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
            return 1

    log.info("destinazione: %s", where)

    def _stop(*_):
        global stop
        stop = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    interval = int(conf["INTERVAL"])

    def _mtime() -> float:
        try:
            return os.stat(CONF).st_mtime
        except OSError:
            return 0.0
    seen = _mtime()
    while True:
        # se collector.conf cambia (per esempio la password del database) lo si rilegge senza riavviare il servizio
        now = _mtime()
        if now != seen:
            seen = now
            try:
                conf = load_conf(CONF)
                fw = Forwarder(conf)
                interval = int(conf["INTERVAL"])
                log.info("collector.conf cambiato: configurazione riletta (destinazione: %s)", fw.dest.name if fw.dest else "nessuna")
            except Exception as e:
                log.error("collector.conf cambiato ma non valido (%s): continuo con la configurazione precedente", e)
        try:
            fw.cycle()
        except Exception:  # un errore imprevisto non deve fermare il servizio
            log.exception("errore nel giro di consegna")
        if a.once or stop:
            return 0
        for _ in range(interval):
            if stop:
                return 0
            time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
