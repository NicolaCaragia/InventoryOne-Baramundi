"""Utenti: ogni utente è un tecnico oppure un amministratore. I clienti si assegnano agli utenti."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import admin, audit
from ..models import ROLES, AuditLog, Client, User
from ..security import check_password_policy, hash_password

router = APIRouter(prefix="/api", tags=["utenti"])


class UserIn(BaseModel):
    email: str
    name: str
    role: str = "tecnico"
    password: str = Field(default="", max_length=200)


class UserPatch(BaseModel):
    email: str | None = None
    name: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


def _out(u: User, clients: int = 0) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "active": u.active, "provider": u.auth_provider,
            "hasPassword": bool(u.password_hash), "clients": clients,
            "lastLogin": u.last_login.isoformat() if u.last_login else None}


def _other_admins(db: Session, exclude_id: int) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True), User.id != exclude_id)) or 0


def _client_count(db: Session, uid: int) -> int:
    return db.scalar(select(func.count()).select_from(Client).where(Client.technician_id == uid)) or 0


def _email(db: Session, raw: str, skip: int | None = None) -> str:
    email = str(raw or "").strip().lower()
    if "@" not in email or " " in email or len(email) > 200:
        raise HTTPException(422, "Email non valida")
    q = select(User.id).where(User.email == email)
    if skip:
        q = q.where(User.id != skip)
    if db.scalar(q):
        raise HTTPException(409, "Esiste già un utente con questa email")
    return email


def _name(db: Session, raw: str, skip: int | None = None) -> str:
    """Il nome identifica il tecnico nelle liste e nell'assegnazione dei clienti: obbligatorio e senza doppioni."""
    name = " ".join(str(raw or "").split())
    if not name:
        raise HTTPException(422, "Il nome è obbligatorio")
    if len(name) > 120:
        raise HTTPException(422, "Nome: massimo 120 caratteri")
    q = select(User.id).where(func.lower(User.name) == name.lower())
    if skip:
        q = q.where(User.id != skip)
    if db.scalar(q):
        raise HTTPException(409, "Esiste già un utente con questo nome")
    return name


@router.get("/users")
def list_users(_: User = Depends(admin), db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Client.technician_id, func.count()).group_by(Client.technician_id)).all())
    return [_out(u, counts.get(u.id, 0)) for u in db.scalars(select(User).order_by(func.lower(User.name)))]


@router.post("/users", status_code=201)
def create_user(body: UserIn, me: User = Depends(admin), db: Session = Depends(get_db)):
    if body.role not in ROLES:
        raise HTTPException(422, "Ruolo non valido: tecnico oppure amministratore")
    email = _email(db, body.email)
    name = _name(db, body.name)
    # la password serve solo agli amministratori (abilita la modalità admin); un tecnico è un nome da assegnare ai clienti
    pw_hash = None
    if body.role == "admin":
        err = check_password_policy(body.password)
        if err:
            raise HTTPException(422, err)
        pw_hash = hash_password(body.password)
    u = User(email=email, name=name, role=body.role, password_hash=pw_hash)
    db.add(u)
    db.flush()
    audit(db, me, "crea", "user", u.id, f"{name} · {email} ({body.role})")
    db.commit()
    return _out(u)


@router.patch("/users/{uid}")
def patch_user(uid: int, body: UserPatch, me: User = Depends(admin), db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "Utente non trovato")
    if body.role is not None:
        if body.role not in ROLES:
            raise HTTPException(422, "Ruolo non valido: tecnico oppure amministratore")
        if u.role == "admin" and body.role != "admin" and _other_admins(db, u.id) == 0:
            raise HTTPException(409, "Deve restare almeno un amministratore attivo")
        if body.role == "admin" and not u.password_hash and not body.password:
            raise HTTPException(422, "Un amministratore ha bisogno di una password (è quella che abilita la modalità admin)")
        u.role = body.role
    if body.active is not None:
        if not body.active and u.role == "admin" and _other_admins(db, u.id) == 0:
            raise HTTPException(409, "Deve restare almeno un amministratore attivo")
        u.active = body.active
        if not body.active:
            u.token_version += 1
    if body.name is not None:
        u.name = _name(db, body.name, skip=u.id)
    if body.email is not None:
        u.email = _email(db, body.email, skip=u.id)
    if body.password:
        err = check_password_policy(body.password)
        if err:
            raise HTTPException(422, err)
        u.password_hash = hash_password(body.password)
        u.token_version += 1
    audit(db, me, "modifica", "user", u.id, f"{u.name} · {u.email} · ruolo={u.role} attivo={u.active}")
    db.commit()
    return _out(u, _client_count(db, u.id))


@router.delete("/users/{uid}", status_code=204)
def delete_user(uid: int, me: User = Depends(admin), db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "Utente non trovato")
    if u.id == me.id:
        raise HTTPException(409, "Non puoi eliminare il tuo utente")
    if u.role == "admin" and u.active and _other_admins(db, u.id) == 0:
        raise HTTPException(409, "Deve restare almeno un amministratore attivo")
    n = _client_count(db, u.id)
    if n:
        raise HTTPException(409, f"Ha {n} clienti assegnati: assegnali prima a un altro tecnico")
    audit(db, me, "elimina", "user", u.id, f"{u.name} · {u.email}")
    db.delete(u)
    db.commit()


@router.get("/technicians")
def technicians(db: Session = Depends(get_db)):
    """Le persone a cui si può assegnare un cliente: tutti gli utenti attivi."""
    return [{"id": u.id, "name": u.name} for u in db.scalars(select(User).where(User.active.is_(True)).order_by(func.lower(User.name)))]


@router.get("/audit")
def audit_log(limit: int = 200, _: User = Depends(admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(max(1, min(limit, 1000))))
    return [{"at": r.at.isoformat(), "user": r.user_email, "action": r.action, "entity": r.entity, "id": r.entity_id, "detail": r.detail} for r in rows]
