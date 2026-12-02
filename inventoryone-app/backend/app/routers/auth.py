"""Modalità admin: niente login, solo «Abilita admin» con la password di un amministratore.

- POST /api/auth/admin      {"password": "..."}: se è la password di un amministratore attivo, apre la sessione admin
- POST /api/auth/logout     «Disabilita admin»: chiude la sessione (anche lato server)
- GET  /api/auth/me         chi sei: {"isAdmin": false} senza sessione admin
- POST /api/auth/password   cambia la password dell'amministratore della sessione
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import current_user, session_user
from ..models import User
from ..security import (check_password_policy, csrf_ok, hash_password, limiter, make_csrf, make_session, read_session,
                        verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Hash fittizio: si verifica comunque una password anche se non c'è nessun amministratore (tempi di risposta uguali)
_DUMMY = hash_password("Dummy-password-0")
ANON = {"id": None, "email": "", "name": "", "role": "", "canEdit": False, "isAdmin": False}


class AdminIn(BaseModel):
    password: str = Field(max_length=200)


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "canEdit": True, "isAdmin": True}


def _set_cookies(resp: Response, u: User) -> None:
    kw = {"httponly": True, "samesite": "lax", "secure": settings.cookie_secure, "max_age": settings.session_hours * 3600, "path": "/"}
    resp.set_cookie("session", make_session(u.id, u.token_version), **kw)
    resp.set_cookie("csrf", make_csrf(u.id), **{**kw, "httponly": False})


@router.post("/admin")
def enable_admin(body: AdminIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """«Abilita admin»: la password di uno degli amministratori attivi (di solito ce n'è uno)."""
    ip = request.client.host if request.client else ""
    key = f"admin|{ip}"
    if limiter.blocked(key):
        raise HTTPException(429, "Troppi tentativi: riprova tra qualche minuto")
    admins = list(db.scalars(select(User).where(User.role == "admin", User.active.is_(True), User.auth_provider == "local",
                                                User.password_hash.is_not(None)).order_by(User.id)))
    found = None
    for u in admins:   # si provano tutti: il tempo di risposta non dice quale amministratore
        if verify_password(u.password_hash, body.password) and found is None:
            found = u
    if not admins:
        verify_password(_DUMMY, body.password)
    if not found:
        limiter.fail(key)
        raise HTTPException(401, "Password non corretta")
    limiter.clear(key)
    found.last_login = datetime.now(timezone.utc)
    db.commit()
    _set_cookies(response, found)
    return user_out(found)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """«Disabilita admin»: con una sessione valida (e il token CSRF giusto) la invalida anche lato server, alzando
    token_version, così un cookie copiato prima non vale più (si chiudono tutte le sessioni di quell'amministratore).
    I cookie si cancellano sempre."""
    tok = request.cookies.get("session")
    data = read_session(tok) if tok else None
    user = db.get(User, data["u"]) if data else None
    if (user and user.token_version == data["v"]
            and csrf_ok(request.headers.get("x-csrf-token", ""), request.cookies.get("csrf", ""), user.id)):
        user.token_version += 1
        db.commit()
    response.delete_cookie("session", path="/")
    response.delete_cookie("csrf", path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    u = session_user(request, db)
    return user_out(u) if u else ANON


@router.post("/password")
def change_password(body: PasswordIn, response: Response, u: User = Depends(current_user), db: Session = Depends(get_db)):
    if not verify_password(u.password_hash, body.current):
        raise HTTPException(403, "La password attuale non è corretta")
    err = check_password_policy(body.new)
    if err:
        raise HTTPException(422, err)
    u.password_hash = hash_password(body.new)
    u.token_version += 1  # chiude le altre sessioni
    db.commit()
    _set_cookies(response, u)
    return {"ok": True}
