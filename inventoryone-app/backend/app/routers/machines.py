"""Macchine viste dagli agent e stato della ricezione dei rapporti (VM collector)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..common import get_client
from ..db import get_db
from ..deps import admin
from ..models import CollectorReport, Machine, MachineVersion, User

router = APIRouter(prefix="/api", tags=["macchine"])


def machine_row(m: Machine) -> dict:
    return {"id": f"m{m.id}", "client": m.client.full, "kind": m.kind, "vendor": m.vendor, "name": m.name, "model": m.model,
            "serial": m.serial, "version": m.version, "cluster": m.cluster, "runs_on": m.runs_on, "extra": m.extra or {},
            "check": m.check_name, "agent_host": m.agent_host, "first_seen": m.first_seen.isoformat(),
            "last_seen": m.last_seen.isoformat(), "dismessa": m.status == "dismesso"}


@router.get("/machines")
def list_machines(client: str | None = None, db: Session = Depends(get_db)):
    """Tutte le macchine, o quelle di un cliente (?client=CODICE)."""
    q = select(Machine).options(joinedload(Machine.client)).order_by(Machine.client_id, Machine.kind, Machine.name)
    if client:
        q = q.where(Machine.client_id == get_client(db, client).id)
    return [machine_row(m) for m in db.scalars(q)]


@router.get("/machines/{mid}/versions")
def machine_versions(mid: str, db: Session = Depends(get_db)):
    """Storico delle versioni di una macchina, dalla più recente."""
    n = mid[1:] if mid.startswith("m") else mid
    if not n.isdigit() or not db.get(Machine, int(n)):
        raise HTTPException(404, "Macchina non trovata")
    rows = db.scalars(select(MachineVersion).where(MachineVersion.machine_id == int(n)).order_by(MachineVersion.at.desc(), MachineVersion.id.desc()))
    return [{"at": v.at.isoformat(), "old": v.old_version, "new": v.new_version} for v in rows]


@router.get("/collector/status")
def collector_status(_: User = Depends(admin), db: Session = Depends(get_db)):
    """Per gli amministratori: rapporti ricevuti, in attesa e con problemi (gli ultimi 20).
    kind = «errore» (rapporto non applicato: si rimette in coda con «reprocess-collector») o «avviso» (applicato,
    con qualche riga ignorata)."""
    total = db.scalar(select(func.count()).select_from(CollectorReport)) or 0
    pending = db.scalar(select(func.count()).select_from(CollectorReport).where(CollectorReport.processed_at.is_(None))) or 0
    errors = db.scalar(select(func.count()).select_from(CollectorReport).where(CollectorReport.process_error.like("errore:%"))) or 0
    last = db.scalar(select(func.max(CollectorReport.received_at)))
    problems = db.scalars(select(CollectorReport).where(CollectorReport.process_error.is_not(None))
                          .order_by(CollectorReport.id.desc()).limit(20))
    return {"total": total, "pending": pending, "errors": errors, "last_received": last.isoformat() if last else None,
            "problems": [{"id": r.id, "client": r.client_code, "agent_host": r.agent_host, "received": r.received_at.isoformat(),
                          "kind": "errore" if (r.process_error or "").startswith("errore:") else "avviso",
                          "error": r.process_error} for r in problems]}
