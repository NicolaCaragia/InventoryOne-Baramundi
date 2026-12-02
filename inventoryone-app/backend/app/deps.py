"""Chi può fare cosa.

Non c'è un login: la dashboard si legge senza accedere (InventoryOne sta solo in rete interna). Per modificare si
preme «Abilita admin» e si scrive la password di un amministratore: da lì si ha una sessione admin (cookie firmato,
con token CSRF per ogni modifica) finché non si preme «Disabilita admin» o la sessione scade (SESSION_HOURS).
"""
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .db import get_db
from .models import User
from .security import csrf_ok, read_session

SAFE = {"GET", "HEAD", "OPTIONS"}


def session_user(request: Request, db: Session) -> User | None:
    """L'amministratore della sessione, se c'è e vale ancora (altrimenti None)."""
    tok = request.cookies.get("session")
    data = read_session(tok) if tok else None
    user = db.get(User, data["u"]) if data else None
    if not user or not user.active or user.token_version != data["v"] or user.role != "admin":
        return None
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Serve la modalità admin: senza, 401 («Abilita admin»). Per le modifiche serve anche il token CSRF."""
    user = session_user(request, db)
    if not user:
        raise HTTPException(401, "Per modificare premi «Abilita admin» e inserisci la password")
    if request.method not in SAFE:
        if not csrf_ok(request.headers.get("x-csrf-token", ""), request.cookies.get("csrf", ""), user.id):
            raise HTTPException(403, "Token di sicurezza non valido: ricarica la pagina")
    return user


# Le modifiche le fa solo chi ha abilitato la modalità admin: writer e admin sono la stessa cosa
writer = admin = current_user


def own(user: User, client) -> None:
    """Prima i tecnici modificavano solo i loro clienti; ora modifica solo l'amministratore, che può tutto."""
    if user.role != "admin":
        raise HTTPException(403, "Serve la modalità admin")


def audit(db: Session, user, action: str, entity: str, entity_id: str | int = "", detail: str = "") -> None:
    """Registro delle modifiche: per ora spento (scelta dell'utente). La tabella audit_log e lo storico restano."""
    return None
