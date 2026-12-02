from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text

from . import models  # noqa: F401  (registra le tabelle)
from .collector import Poller
from .config import settings
from .db import Base, SessionLocal, engine
from .models import User
from .routers import auth, data, machines, users
from .security import hash_password
from .seed import seed_demo

STATIC = Path(__file__).parent / "static"


def bootstrap() -> None:
    if settings.auto_create_tables:
        Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if settings.admin_email and settings.admin_password and not db.scalar(select(User.id).limit(1)):
            db.add(User(email=settings.admin_email, name="Admin", role="admin", password_hash=hash_password(settings.admin_password)))
            db.commit()
        if settings.seed_demo:
            seed_demo(db)


@asynccontextmanager
async def lifespan(_: FastAPI):
    bootstrap()
    # rapporti degli agent: elaborati in sottofondo (gira un solo processo di InventoryOne, vedi README)
    poller = Poller(SessionLocal, settings.collector_poll_seconds).start() if settings.collector_poll_seconds > 0 else None
    yield
    if poller:
        poller.close()


app = FastAPI(title="InventoryOne", version="1.0", lifespan=lifespan, docs_url="/api/docs" if settings.enable_docs else None, redoc_url=None, openapi_url="/api/openapi.json" if settings.enable_docs else None)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(data.router)
app.include_router(machines.router)

CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"


@app.middleware("http")
async def headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Content-Security-Policy", CSP)
    if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.get("/healthz", include_in_schema=False)
def healthz():
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
        return {"ok": True}
    except Exception:
        return JSONResponse({"ok": False}, status_code=503)


@app.get("/login", include_in_schema=False)
def login_page():
    # non c'è più una pagina di accesso (si legge senza login, si modifica con «Abilita admin»): vecchi segnalibri → dashboard
    return RedirectResponse("./", status_code=307)


@app.get("/", include_in_schema=False)
def spa():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/director", include_in_schema=False)
def spa_director():
    # stessa applicazione: aprendo questo indirizzo compaiono le funzioni di amministrazione (Abilita admin, clienti, token,
    # colleghi). Sulla pagina normale l'interfaccia è in sola lettura. Non è un segreto: la password admin resta obbligatoria.
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/director/", include_in_schema=False)
def spa_director_slash():
    return RedirectResponse("/director", status_code=307)   # i percorsi dell'interfaccia sono relativi: serve senza barra finale


app.mount("/static", StaticFiles(directory=STATIC), name="static")
