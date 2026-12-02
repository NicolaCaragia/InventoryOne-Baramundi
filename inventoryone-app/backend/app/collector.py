"""Elaborazione dei rapporti degli agent (tabella collector_reports, riempita dalla VM collector).

Per ogni rapporto non ancora elaborato:
- il cliente si cerca per codice (quello del webhook, cioè del token del satellite); se non esiste il rapporto va in
  errore: i clienti li crea solo un amministratore, l'elaborazione non crea né toglie clienti;
- ogni macchina si riconosce dal numero di serie nello stesso cliente (o, se manca, da vendor e nome): nuova → si crea,
  esistente → si aggiornano versione, modello, ultimo contatto…; ogni cambio di versione va nello storico;
- un Windows Server diventa anche un'installazione «Windows Server» (versione «2025 · 26100.4349», tipo VM/HW),
  così compare nella scheda del cliente e nella Panoramica; una riga inserita a mano con lo stesso nome si aggiorna;
- un nodo hypervisor (Proxmox, Broadcom ESXi, Hyper-V) diventa l'installazione «Host» del suo vendor, con la versione
  completa (es. Proxmox 9.2.2), tipo HW e cluster: la dashboard mostra solo le installazioni;
- un rapporto più vecchio dell'ultimo già visto per quella macchina non sovrascrive i dati più recenti;
- il rapporto si segna come elaborato (processed_at); eventuali problemi finiscono in process_error, senza bloccare gli altri.

Un problema temporaneo del database (connessione persa, server fermo) non segna il rapporto: resta da elaborare e
si riprova al giro successivo. I rapporti finiti in errore si rimettono in coda con «reprocess-collector».

Gira da solo dentro InventoryOne (thread avviato in main.py, ogni COLLECTOR_POLL_SECONDS) oppure a mano:
    python -m app.cli process-collector
    python -m app.cli reprocess-collector [--since AAAA-MM-GG] [--id N]
"""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import func, select, update
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session

from .deps import audit
from .models import MACHINE_KINDS, Client, CollectorReport, Installation, Machine, MachineVersion

log = logging.getLogger("inventoryone.collector")
CODE_RE = re.compile(r"^[A-Za-z0-9]{3,12}$")


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite restituisce date senza fuso: si considerano UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _txt(v, n: int) -> str:
    return str(v if v is not None else "").strip()[:n]


def _client(db: Session, r: CollectorReport) -> Client:
    """Il cliente del rapporto. Lo crea solo un amministratore, in InventoryOne: qui non si crea mai.
    Il codice viene dal webhook della VM collector, cioè dal token del satellite, non da ciò che scrive il satellite."""
    code = _txt(r.client_code, 12)
    if not CODE_RE.match(code):
        raise ValueError(f"codice cliente non valido: {code!r}")
    c = db.scalar(select(Client).where(Client.code == code)) or \
        db.scalar(select(Client).where(func.lower(Client.code) == code.lower()))
    if not c:
        raise ValueError(f"il cliente {code} non esiste in InventoryOne (i clienti li crea un amministratore)")
    return c


def _find(db: Session, client: Client, vendor: str, name: str, serial: str) -> Machine | None:
    if serial:
        return db.scalar(select(Machine).where(Machine.client_id == client.id, func.lower(Machine.serial) == serial.lower()))
    return db.scalar(select(Machine).where(Machine.client_id == client.id, Machine.serial == "",
                                         Machine.vendor == vendor, func.lower(Machine.name) == name.lower()))


# Windows Server: numero di build → anno, come lo scrive l'inventario
SERVER_BUILDS = {14393: "2016", 17763: "2019", 20348: "2022", 26100: "2025"}


def windows_server_version(version: str, extra: dict) -> str | None:
    """«2025 · 24H2 · 26100.4349» da «10.0.26100.4349» e rilascio «24H2» (senza rilascio: «2025 · 26100.4349»);
    None se non è un Windows Server riconoscibile."""
    parts = version.split(".")
    if len(parts) < 3 or parts[0] != "10" or not parts[2].isdigit():   # formato di Windows: 10.0.<build>.<patch>
        return None
    build = int(parts[2])
    year = SERVER_BUILDS.get(build)
    if not year:   # build che non conosciamo: l'anno dal nome del sistema operativo («Windows Server 2028 …»)
        m = re.search(r"Server (20\d\d)\b", str(extra.get("os", "")))
        year = m.group(1) if m else None
    if not year:
        return None
    patch = f"{build}.{parts[3]}" if len(parts) > 3 and parts[3].isdigit() else str(build)
    # rilascio letto dall'agent: «24H2», «21H2» (DisplayVersion) o «1809», «1607» (ReleaseId); altro si ignora
    release = str(extra.get("release") or "").strip().upper()
    if re.fullmatch(r"\d{2}H[12]|\d{4}", release):
        return f"{year} · {release} · {patch}"
    return f"{year} · {patch}"


# hypervisor che la dashboard ha come vendor (scheda vendor, pie, elenco): un nodo visto dall'agent diventa un'installazione
HYPERVISOR_VENDORS = ("Proxmox", "Broadcom ESXi", "Hyper-V")


def _sync_hypervisor(db: Session, client: Client, mac: Machine, who) -> None:
    """Un nodo hypervisor (es. Proxmox VE) diventa l'installazione «Host» del suo vendor: versione completa con la patch
    (es. 9.2.2), tipo HW, cluster se c'è. Una riga inserita a mano con lo stesso nome si aggiorna; dismessa, resta com'è."""
    version = _txt(mac.version, 60)
    if not version:
        return
    server = _txt(mac.name, 60)
    product = _txt(mac.model, 80) or mac.vendor
    inst = db.scalar(select(Installation).where(Installation.client_id == client.id, Installation.vendor == mac.vendor,
                                                func.upper(Installation.server) == server.upper()))
    cluster = _txt(mac.cluster, 60)
    if inst is None:
        inst = Installation(client=client, vendor=mac.vendor, product=product, version=version, server=server, tipo="HW",
                            host=server, runs_on=server, cluster=cluster, last_seen=mac.last_seen)
        db.add(inst)
        db.flush()
        audit(db, who, "crea", "installation", inst.id, f"{client.full} · {mac.vendor} {version} su {server} (dall'agent)")
        return
    if inst.status == "dismesso":
        return
    inst.last_seen = mac.last_seen   # il check l'ha riconfermato adesso, anche se non è cambiato niente
    changes = []
    if inst.version != version:
        changes.append(f"versione {inst.version} → {version}")
        inst.version = version
    if cluster and inst.cluster != cluster:
        changes.append(f"cluster {inst.cluster or '—'} → {cluster}")
        inst.cluster = cluster
    if changes:
        audit(db, who, "modifica", "installation", inst.id, f"{client.full} · {mac.vendor} su {server}: " + ", ".join(changes) + " (dall'agent)")


def _sync_installation(db: Session, client: Client, mac: Machine, who) -> None:
    """Un Windows Server visto dall'agent diventa (o aggiorna) l'installazione «Windows Server» con lo stesso nome:
    così compare nella scheda del cliente e nella Panoramica come le installazioni inserite a mano."""
    if mac.kind == "hypervisor" and mac.vendor in HYPERVISOR_VENDORS:
        return _sync_hypervisor(db, client, mac, who)
    if mac.vendor != "Microsoft" or mac.kind != "server":
        return
    version = windows_server_version(mac.version, mac.extra or {})
    if not version:
        return
    server = mac.name.upper()[:60]
    tipo = "VM" if (mac.extra or {}).get("virtual") else "HW"
    inst = db.scalar(select(Installation).where(Installation.client_id == client.id, Installation.vendor == "Windows Server",
                                                Installation.product == "Windows Server", func.upper(Installation.server) == server))
    if inst is None:
        inst = Installation(client=client, vendor="Windows Server", product="Windows Server", version=version, server=server, tipo=tipo,
                            last_seen=mac.last_seen)
        db.add(inst)
        db.flush()
        audit(db, who, "crea", "installation", inst.id, f"{client.full} · Windows Server {version} su {server} (dall'agent)")
        return
    if inst.status == "dismesso":
        return
    inst.last_seen = mac.last_seen   # il check l'ha riconfermato adesso, anche se non è cambiato niente
    changes = []
    if inst.version != version:
        changes.append(f"versione {inst.version} → {version}")
        inst.version = version
    if inst.tipo != tipo:
        changes.append(f"tipo {inst.tipo} → {tipo}")
        inst.tipo = tipo
    if changes:
        audit(db, who, "modifica", "installation", inst.id, f"{client.full} · Windows Server su {server}: " + ", ".join(changes) + " (dall'agent)")


def process_report(db: Session, r: CollectorReport) -> list[str]:
    """Applica un rapporto all'inventario. Restituisce gli avvisi (righe ignorate e simili)."""
    who = SimpleNamespace(email=f"agent:{_txt(r.client_code, 12)}")
    warnings: list[str] = []
    client = _client(db, r)
    if client.status == "dismesso":
        return [f"cliente {client.full} dismesso: macchine non aggiornate"]
    seen = _utc(r.received_at) or datetime.now(timezone.utc)
    report = r.report if isinstance(r.report, dict) else {}
    machines = report.get("machines") or []
    if not isinstance(machines, list):
        raise ValueError("nel rapporto «machines» non è un elenco")

    for i, m in enumerate(machines):
        if not isinstance(m, dict):
            warnings.append(f"macchina {i}: non è un oggetto")
            continue
        kind, vendor, name = _txt(m.get("kind"), 20), _txt(m.get("vendor"), 40), _txt(m.get("name"), 80)
        if kind not in MACHINE_KINDS or not vendor or not name:
            warnings.append(f"macchina {i} ({name or '?'}): tipo, vendor o nome mancanti o non validi")
            continue
        serial, version = _txt(m.get("serial"), 80), _txt(m.get("version"), 80)
        fields = dict(kind=kind, vendor=vendor, name=name, model=_txt(m.get("model"), 120), serial=serial, version=version,
                      cluster=_txt(m.get("cluster"), 60), runs_on=_txt(m.get("runs_on"), 60),
                      extra=m.get("extra") if isinstance(m.get("extra"), dict) else {},
                      check_name=_txt(m.get("check"), 64), agent_host=_txt(r.agent_host, 64))
        mac = _find(db, client, vendor, name, serial)
        if mac is None:
            mac = Machine(client=client, first_seen=seen, last_seen=seen, **fields)
            db.add(mac)
            db.flush()
            db.add(MachineVersion(machine_id=mac.id, at=seen, old_version="", new_version=version, report_id=r.id))
            audit(db, who, "crea", "machine", mac.id, f"{client.full} · {vendor} {name} {version} (dall'agent)")
            _sync_installation(db, client, mac, who)
            continue
        if seen < _utc(mac.last_seen):
            continue  # rapporto più vecchio di quello già applicato: non si torna indietro
        old = mac.version
        for k, v in fields.items():
            setattr(mac, k, v)
        mac.last_seen = seen
        if mac.status == "dismesso":
            warnings.append(f"{name}: macchina dismessa, aggiornata ma resta dismessa")
        if version != old:
            db.add(MachineVersion(machine_id=mac.id, at=seen, old_version=old, new_version=version, report_id=r.id))
            audit(db, who, "modifica", "machine", mac.id, f"{client.full} · {vendor} {name}: versione {old or '—'} → {version or '—'}")
        if mac.status != "dismesso":
            _sync_installation(db, client, mac, who)
    return warnings


def process_pending(db: Session, limit: int = 200) -> dict:
    """Elabora i rapporti in attesa, in ordine di arrivo. Ognuno nella sua transazione."""
    q = select(CollectorReport.id).where(CollectorReport.processed_at.is_(None)).order_by(CollectorReport.id).limit(limit)
    ids = list(db.scalars(q))
    out = {"elaborati": 0, "con_avvisi": 0, "errori": 0, "rimandati": 0}
    for rid in ids:
        r = db.get(CollectorReport, rid, with_for_update={"skip_locked": True} if db.bind.dialect.name == "postgresql" else None)
        if r is None or r.processed_at is not None:
            db.rollback()
            continue
        try:
            warnings = process_report(db, r)
            r.processed_at = datetime.now(timezone.utc)
            r.process_error = "; ".join(warnings)[:2000] or None
            db.commit()
            out["con_avvisi" if warnings else "elaborati"] += 1
        except Exception as e:
            db.rollback()
            if is_temporary_db_error(e):
                # database fermo o connessione persa: il rapporto resta da elaborare e si riprova al prossimo giro
                out["rimandati"] += 1
                log.warning("rapporto %s rimandato, problema temporaneo del database: %s", rid, e)
                break
            # un rapporto sbagliato non deve fermare gli altri: si segna con il motivo
            r = db.get(CollectorReport, rid)
            r.processed_at = datetime.now(timezone.utc)
            r.process_error = f"errore: {type(e).__name__}: {e}"[:2000]
            db.commit()
            out["errori"] += 1
            log.warning("rapporto %s non elaborato: %s", rid, e)
    return out


def is_temporary_db_error(e: Exception) -> bool:
    """Problemi del database che passano da soli (connessione persa, server fermo), non dei dati del rapporto."""
    return isinstance(e, (OperationalError, InterfaceError)) or bool(getattr(e, "connection_invalidated", False))


def reprocess(db: Session, since: str | None = None, report_id: int | None = None, who: str = "cli") -> int:
    """Rimette in coda i rapporti finiti in errore (process_error che inizia con «errore:»). Restituisce quanti."""
    q = update(CollectorReport).where(CollectorReport.process_error.like("errore:%"))
    if since:
        q = q.where(CollectorReport.received_at >= datetime.fromisoformat(since).replace(tzinfo=timezone.utc))
    if report_id is not None:
        q = q.where(CollectorReport.id == report_id)
    n = db.execute(q.values(processed_at=None, process_error=None)).rowcount or 0
    detail = "rapporti in errore rimessi in coda: " + str(n) + (f" (dal {since})" if since else "") + (f" (id {report_id})" if report_id is not None else "")
    audit(db, SimpleNamespace(email=who), "rielabora", "collector_report", report_id or "", detail)
    db.commit()
    return n


# ------------------------------------------------------------------ elaborazione periodica dentro InventoryOne
class Poller:
    def __init__(self, session_factory, seconds: int):
        self.session_factory, self.seconds = session_factory, seconds
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="collector-poller", daemon=True)

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                with self.session_factory() as db:
                    out = process_pending(db)
                    if any(out.values()):
                        log.info("rapporti degli agent: %s", out)
            except Exception:
                log.exception("elaborazione dei rapporti degli agent non riuscita (riprovo)")
            self.stop.wait(self.seconds)

    def start(self) -> "Poller":
        self.thread.start()
        return self

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=10)
