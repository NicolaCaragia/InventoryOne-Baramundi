"""Clienti, installazioni, host e attività."""
import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..common import FIXED_PRODUCT, VENDORS, clean, clean_url, get_client, host_row, install_row, num_id, parse_ilo
from ..config import settings
from ..db import get_db
from ..deps import admin, audit, own, writer
from ..models import Activity, Client, CollectorReport, Host, Installation, Machine, User

router = APIRouter(prefix="/api", tags=["dati"])


# ---------------- dataset per la dashboard ----------------
@router.get("/datasets/inventory")
def ds_inventory(db: Session = Depends(get_db)):
    rows = db.scalars(select(Installation).options(joinedload(Installation.client).joinedload(Client.technician)).order_by(Installation.id))
    return [install_row(i) for i in rows]


@router.get("/datasets/hosts")
def ds_hosts(db: Session = Depends(get_db)):
    rows = db.scalars(select(Host).options(joinedload(Host.client)).order_by(Host.id))
    return [host_row(h) for h in rows]


def _iso(d: datetime | None) -> str:
    if d is None:
        return ""
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


def _client_out(c: Client, last_report: datetime | None = None) -> dict:
    # il token non esce mai da qui: solo se c'è e quando è stato creato
    return {"code": c.code, "name": c.name, "client": c.full, "collega": c.technician.name if c.technician else "", "technician_id": c.technician_id, "status": c.status,
            "link_mon": c.link_mon, "link_sp": c.link_sp, "link_pw": c.link_pw,
            "token_set": bool(c.collector_token), "token_created": _iso(c.token_created_at), "last_report": _iso(last_report)}


def _last_reports(db: Session) -> dict:
    """Ultimo rapporto ricevuto dalla VM collector, per codice cliente (una sola query per tutto l'elenco)."""
    q = select(CollectorReport.client_code, func.max(CollectorReport.received_at)).group_by(CollectorReport.client_code)
    return {code.lower(): at for code, at in db.execute(q)}


def _new_token(c: Client) -> str:
    """Token nuovo per il satellite del cliente: il vecchio smette di valere al prossimo giro di collector-sync."""
    c.collector_token = secrets.token_urlsafe(36)   # 48 caratteri: lettere, numeri, - e _
    c.token_created_at = datetime.now(timezone.utc)
    return c.collector_token


def _with_token(c: Client, token: str) -> dict:
    """Risposta che contiene il token (solo alla creazione e al rinnovo) e cosa scrivere nel satellite."""
    base = settings.collector_url or "https://<VM collector>"
    return {**_client_out(c), "token": token, "send_url": f"{base}/event/inv-{c.code}"}


@router.get("/clients")
def list_clients(db: Session = Depends(get_db)):
    last = _last_reports(db)
    return [_client_out(c, last.get(c.code.lower())) for c in db.scalars(select(Client).options(joinedload(Client.technician)).order_by(Client.code))]


class ClientIn(BaseModel):
    code: str
    name: str
    technician: str
    link_mon: str = ""
    link_sp: str = ""
    link_pw: str = ""


def _tech(db: Session, name: str) -> User:
    """L'utente (attivo) a cui assegnare un cliente, cercato per nome."""
    t = db.scalar(select(User).where(func.lower(User.name) == str(name or "").strip().lower(), User.active.is_(True)))
    if not t:
        raise HTTPException(422, "Tecnico non valido")
    return t


@router.post("/clients", status_code=201)
def create_client(b: ClientIn, me: User = Depends(admin), db: Session = Depends(get_db)):
    code = clean(b.code, 12, "codice")
    if not re.fullmatch(r"[A-Za-z0-9]{3,12}", code):
        raise HTTPException(422, "Il codice cliente deve avere da 3 a 12 caratteri, solo lettere e numeri")
    name = clean(b.name, 80, "nome").upper()
    t = _tech(db, b.technician)
    if db.scalar(select(Client).where(func.lower(Client.code) == code.lower())):
        raise HTTPException(409, "Esiste già un cliente con questo codice")
    c = Client(code=code, name=name, technician=t, link_mon=clean_url(b.link_mon, "monitoraggio"), link_sp=clean_url(b.link_sp, "SharePoint"), link_pw=clean_url(b.link_pw, "password"))
    token = _new_token(c)
    db.add(c)
    db.flush()
    audit(db, me, "crea", "client", c.code, c.full + " (con token per il satellite)")
    db.commit()
    return _with_token(c, token)


class ClientPatch(BaseModel):
    name: str | None = None
    technician: str | None = None
    link_mon: str | None = None
    link_sp: str | None = None
    link_pw: str | None = None


@router.patch("/clients/{ref}")
def patch_client(ref: str, b: ClientPatch, me: User = Depends(writer), db: Session = Depends(get_db)):
    c = get_client(db, ref)
    own(me, c)
    if b.name is not None:
        c.name = clean(b.name, 80, "nome").upper()
    if b.technician is not None:
        t = _tech(db, b.technician)
        if t.id != c.technician_id:
            if me.role != "admin":
                raise HTTPException(403, "Solo un amministratore può assegnare il cliente a un altro tecnico")
            c.technician = t
    for f, label in (("link_mon", "monitoraggio"), ("link_sp", "SharePoint"), ("link_pw", "password")):
        v = getattr(b, f)
        if v is not None:
            setattr(c, f, clean_url(v, label))
    audit(db, me, "modifica", "client", c.code, c.full)
    db.commit()
    return _client_out(c)


def _status(db: Session, me: User, obj, entity: str, ident, action: str) -> None:
    if action == "dismiss":
        obj.status = "dismesso"
    elif action == "restore":
        obj.status = "attivo"
    audit(db, me, "dismetti" if action == "dismiss" else "ripristina", entity, ident)


def _delete(db: Session, me: User, obj, entity: str, ident, label: str) -> None:
    if obj.status != "dismesso":
        raise HTTPException(409, "Si può eliminare solo ciò che è stato dismesso")
    audit(db, me, "elimina", entity, ident, label)
    db.delete(obj)


@router.post("/clients/{ref}/token")
def client_new_token(ref: str, me: User = Depends(admin), db: Session = Depends(get_db)):
    """Nuovo token per il satellite del cliente (perso, o da cambiare): si vede solo in questa risposta."""
    c = get_client(db, ref)
    token = _new_token(c)
    audit(db, me, "nuovo token", "client", c.code, c.full + " (il token precedente non vale più)")
    db.commit()
    return _with_token(c, token)


@router.post("/clients/{ref}/{action}")
def client_action(ref: str, action: str, me: User = Depends(admin), db: Session = Depends(get_db)):
    if action not in ("dismiss", "restore"):
        raise HTTPException(404, "Azione sconosciuta")
    c = get_client(db, ref)
    _status(db, me, c, "client", c.code, action)
    db.commit()
    return _client_out(c)


@router.delete("/clients/{ref}", status_code=204)
def client_delete(ref: str, me: User = Depends(admin), db: Session = Depends(get_db)):
    """L'amministratore può eliminare un cliente con tutto quello che ha (scelta dell'utente, B3): installazioni, host,
    macchine con lo storico delle versioni e attività spariscono con lui (ON DELETE CASCADE), i rapporti del collector
    col suo codice anche; il token non vale più e collector-sync toglie il webhook al giro successivo.
    Unica protezione: se ha dati va prima dismesso, così un clic sbagliato non cancella tutto."""
    c = get_client(db, ref)
    counts = {
        "installazioni": db.scalar(select(func.count()).select_from(Installation).where(Installation.client_id == c.id)),
        "host": db.scalar(select(func.count()).select_from(Host).where(Host.client_id == c.id)),
        "macchine": db.scalar(select(func.count()).select_from(Machine).where(Machine.client_id == c.id)),
        "attività": db.scalar(select(func.count()).select_from(Activity).where(Activity.client_id == c.id)),
        "rapporti": db.scalar(select(func.count()).select_from(CollectorReport).where(CollectorReport.client_code == c.code)),
    }
    if any(counts.values()) and c.status != "dismesso":
        raise HTTPException(409, "Il cliente ha dei dati: prima dismettilo, poi eliminalo")
    audit(db, me, "elimina", "client", c.code, c.full + " · " + ", ".join(f"{v} {k}" for k, v in counts.items() if v))
    db.execute(CollectorReport.__table__.delete().where(CollectorReport.client_code == c.code))
    db.delete(c)
    db.commit()


# ---------------- installazioni ----------------
class InstallIn(BaseModel):
    client: str
    vendor: str
    product: str = ""
    version: str
    server: str
    tipo: str = "HW"
    host: str = ""
    runs_on: str = ""
    cluster: str = ""


class InstallPatch(BaseModel):
    server: str | None = None
    tipo: str | None = None
    product: str | None = None
    version: str | None = None


def _inst(db: Session, raw: str) -> Installation:
    i = db.get(Installation, num_id(raw, "i"))
    if not i:
        raise HTTPException(404, "Installazione non trovata")
    return i


def _dup(db: Session, i_client: int, vendor: str, server: str, product: str, skip: int | None = None) -> bool:
    q = select(Installation.id).where(Installation.client_id == i_client, Installation.vendor == vendor, Installation.server == server, Installation.product == product)
    if skip:
        q = q.where(Installation.id != skip)
    return db.scalar(q) is not None


@router.post("/installations", status_code=201)
def create_install(b: InstallIn, me: User = Depends(writer), db: Session = Depends(get_db)):
    c = get_client(db, b.client)
    own(me, c)
    if b.vendor not in VENDORS:
        raise HTTPException(422, "Vendor non valido")
    if b.tipo not in ("HW", "VM"):
        raise HTTPException(422, "Tipo non valido (HW o VM)")
    server, version = clean(b.server, 60, "nome"), clean(b.version, 60, "versione")
    product = clean(b.product or FIXED_PRODUCT.get(b.vendor, ""), 80, "modello")
    if _dup(db, c.id, b.vendor, server, product):
        raise HTTPException(409, "Questa installazione esiste già")
    i = Installation(client=c, vendor=b.vendor, product=product, version=version, server=server, tipo=b.tipo,
                     host=clean(b.host, 60, "host", False), runs_on=clean(b.runs_on, 60, "runs_on", False), cluster=clean(b.cluster, 60, "cluster", False))
    db.add(i)
    db.flush()
    audit(db, me, "crea", "installation", i.id, f"{c.full} · {b.vendor} {product} {version} su {server}")
    db.commit()
    return install_row(i)


@router.patch("/installations/{raw}")
def patch_install(raw: str, b: InstallPatch, me: User = Depends(writer), db: Session = Depends(get_db)):
    i = _inst(db, raw)
    own(me, i.client)
    if i.last_seen is not None:
        raise HTTPException(409, "Questo dato arriva da un check automatico: non si modifica a mano (si può dismettere)")
    server = clean(b.server, 60, "nome") if b.server is not None else i.server
    product = clean(b.product or FIXED_PRODUCT.get(i.vendor, ""), 80, "modello") if b.product is not None else i.product
    if b.tipo is not None:
        if b.tipo not in ("HW", "VM"):
            raise HTTPException(422, "Tipo non valido (HW o VM)")
        i.tipo = b.tipo
    if _dup(db, i.client_id, i.vendor, server, product, skip=i.id):
        raise HTTPException(409, "Questa installazione esiste già")
    i.server, i.product = server, product
    if b.version is not None:
        i.version = clean(b.version, 60, "versione")
    if i.vendor in ("Veeam", "Citrix"):
        i.runs_on = i.server
    audit(db, me, "modifica", "installation", i.id, f"{i.client.full} · {i.vendor} {i.product} {i.version} su {i.server}")
    db.commit()
    return install_row(i)


@router.post("/installations/{raw}/{action}")
def install_action(raw: str, action: str, me: User = Depends(writer), db: Session = Depends(get_db)):
    if action not in ("dismiss", "restore"):
        raise HTTPException(404, "Azione sconosciuta")
    i = _inst(db, raw)
    own(me, i.client)
    _status(db, me, i, "installation", i.id, action)
    db.commit()
    return install_row(i)


@router.delete("/installations/{raw}", status_code=204)
def install_delete(raw: str, me: User = Depends(writer), db: Session = Depends(get_db)):
    i = _inst(db, raw)
    own(me, i.client)
    _delete(db, me, i, "installation", i.id, f"{i.client.full} · {i.vendor} {i.server}")
    db.commit()


# ---------------- host ----------------
class HostIn(BaseModel):
    client: str
    host: str
    ilo: str


class HostPatch(BaseModel):
    host: str | None = None
    ilo: str | None = None


def _host(db: Session, raw: str) -> Host:
    h = db.get(Host, num_id(raw, "h"))
    if not h:
        raise HTTPException(404, "Host non trovato")
    return h


@router.post("/hosts", status_code=201)
def create_host(b: HostIn, me: User = Depends(writer), db: Session = Depends(get_db)):
    c = get_client(db, b.client)
    own(me, c)
    name = clean(b.host, 30, "host")
    gen, rel = parse_ilo(b.ilo)
    if db.scalar(select(Host.id).where(Host.client_id == c.id, func.lower(Host.name) == name.lower())):
        raise HTTPException(409, "Esiste già un host con questo nome")
    h = Host(client=c, name=name, ilo_gen=gen, ilo_release=rel)
    db.add(h)
    db.flush()
    audit(db, me, "crea", "host", h.id, f"{c.full} · {name} ({h.ilo})")
    db.commit()
    return host_row(h)


@router.patch("/hosts/{raw}")
def patch_host(raw: str, b: HostPatch, me: User = Depends(writer), db: Session = Depends(get_db)):
    h = _host(db, raw)
    own(me, h.client)
    if b.host is not None:
        name = clean(b.host, 30, "host")
        if db.scalar(select(Host.id).where(Host.client_id == h.client_id, func.lower(Host.name) == name.lower(), Host.id != h.id)):
            raise HTTPException(409, "Esiste già un host con questo nome")
        h.name = name
    if b.ilo is not None:
        h.ilo_gen, h.ilo_release = parse_ilo(b.ilo)
    audit(db, me, "modifica", "host", h.id, f"{h.client.full} · {h.name} ({h.ilo})")
    db.commit()
    return host_row(h)


@router.post("/hosts/{raw}/{action}")
def host_action(raw: str, action: str, me: User = Depends(writer), db: Session = Depends(get_db)):
    if action not in ("dismiss", "restore"):
        raise HTTPException(404, "Azione sconosciuta")
    h = _host(db, raw)
    own(me, h.client)
    _status(db, me, h, "host", h.id, action)
    db.commit()
    return host_row(h)


@router.delete("/hosts/{raw}", status_code=204)
def host_delete(raw: str, me: User = Depends(writer), db: Session = Depends(get_db)):
    h = _host(db, raw)
    own(me, h.client)
    _delete(db, me, h, "host", h.id, f"{h.client.full} · {h.name}")
    db.commit()


# ---------------- attività ----------------
class ActivityIn(BaseModel):
    client: str
    first: str
    last: str
    desc: str
    date: str
    link: str = ""


def _act_out(a: Activity) -> dict:
    return {"id": f"a{a.id}", "client": a.client.full, "first": a.first, "last": a.last, "desc": a.desc, "date": a.day, "link": a.link,
            "createdAt": int(a.created_at.timestamp() * 1000)}


@router.get("/activities")
def list_activities(client: str, db: Session = Depends(get_db)):
    c = get_client(db, client)
    rows = db.scalars(select(Activity).where(Activity.client_id == c.id).options(joinedload(Activity.client)).order_by(Activity.day.desc(), Activity.id.desc()).limit(300))
    return [_act_out(a) for a in rows]


@router.post("/activities", status_code=201)
def create_activity(b: ActivityIn, me: User = Depends(writer), db: Session = Depends(get_db)):
    c = get_client(db, b.client)
    own(me, c)
    day = clean(b.date, 10, "data")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(422, "Data non valida (AAAA-MM-GG)")
    a = Activity(client=c, first=clean(b.first, 60, "nome"), last=clean(b.last, 60, "cognome"), desc=clean(b.desc, 2000, "descrizione"), day=day, link=clean_url(b.link, "ticket"), created_by=me.id)
    db.add(a)
    db.flush()
    audit(db, me, "crea", "activity", a.id, c.full)
    db.commit()
    return _act_out(a)
