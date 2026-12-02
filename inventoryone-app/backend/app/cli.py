"""Comandi di servizio:  python -m app.cli create-admin EMAIL | reset-password EMAIL | seed-demo | process-collector |
                       reprocess-collector [--since AAAA-MM-GG] [--id N] |
                       client-token CODICE [--import]"""
import datetime
import getpass
import os
import sys

from sqlalchemy import func, select

from .db import SessionLocal
from .models import User
from .security import check_password_policy, hash_password
from .seed import seed_demo


def _ask_password() -> str:
    # usata dall'installazione guidata: la password arriva da una variabile d'ambiente invece che dalla tastiera
    preset = os.environ.get("INVENTORYONE_NEW_PASSWORD")
    if preset is not None:
        err = check_password_policy(preset)
        if err:
            raise SystemExit(err)
        return preset
    while True:
        p = getpass.getpass("Password: ")
        err = check_password_policy(p)
        if err:
            print(err)
            continue
        if p != getpass.getpass("Ripeti la password: "):
            print("Le due password non coincidono.")
            continue
        return p


def free_name(db, email: str) -> str:
    """Un nome non ancora usato per il nuovo amministratore (poi si cambia dalla pagina Utenti)."""
    base = "Admin"
    if not db.scalar(select(User.id).where(func.lower(User.name) == base.lower())):
        return base
    base = email.split("@")[0][:100]
    name, n = base, 2
    while db.scalar(select(User.id).where(func.lower(User.name) == name.lower())):
        name, n = f"{base} {n}", n + 1
    return name


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]
    with SessionLocal() as db:
        if cmd == "create-admin" and len(argv) == 3:
            email = argv[2].strip().lower()
            if db.scalar(select(User).where(User.email == email)):
                print("Utente già esistente (usa reset-password).")
                return 1
            db.add(User(email=email, name=free_name(db, email), role="admin", password_hash=hash_password(_ask_password())))
            db.commit()
            print("Amministratore creato.")
        elif cmd == "reset-password" and len(argv) == 3:
            u = db.scalar(select(User).where(User.email == argv[2].strip().lower()))
            if not u:
                print("Utente non trovato.")
                return 1
            u.password_hash = hash_password(_ask_password())
            u.token_version += 1
            u.active = True
            db.commit()
            print("Password aggiornata.")
        elif cmd == "seed-demo":
            print(seed_demo(db))
        elif cmd == "process-collector":
            from .collector import process_pending
            print(process_pending(db))
        elif cmd == "reprocess-collector":
            # reprocess-collector [--since AAAA-MM-GG] [--id N]: rimette in coda i rapporti finiti in errore
            from .collector import reprocess
            opts = dict(zip(argv[2::2], argv[3::2]))
            if len(argv[2:]) % 2 or set(opts) - {"--since", "--id"}:
                print("Uso: python -m app.cli reprocess-collector [--since AAAA-MM-GG] [--id N]")
                return 1
            try:
                since = opts.get("--since")
                if since:
                    datetime.date.fromisoformat(since)
                rid = int(opts["--id"]) if "--id" in opts else None
            except ValueError:
                print("Data (AAAA-MM-GG) o id non validi.")
                return 1
            n = reprocess(db, since=since, report_id=rid)
            print(f"Rapporti in errore rimessi in coda: {n} (li elabora il prossimo giro, oppure: process-collector)")
        elif cmd == "client-token" and len(argv) in (3, 4) and argv[3:] in ([], ["--import"]):
            return client_token(db, argv[2], importing=len(argv) == 4)
        else:
            print(__doc__)
            return 1
    return 0


def client_token(db, code: str, importing: bool) -> int:
    """Token del satellite di un cliente, senza passare dall'interfaccia:
    client-token CODICE            ne crea uno nuovo e lo stampa (il vecchio smette di valere)
    client-token CODICE --import   legge da stdin il token che il satellite usa già (es. creato prima con
                                   collector-client sulla VM collector), così il satellite non va toccato"""
    import re
    from types import SimpleNamespace

    from .deps import audit
    from .models import Client
    from .routers.data import _new_token

    c = db.scalar(select(Client).where(func.lower(Client.code) == code.strip().lower()))
    if not c:
        print(f"Cliente {code} non trovato: crealo prima dall'interfaccia.")
        return 1
    if importing:
        token = (getpass.getpass("Token attuale del satellite: ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", token):
            print("Token non valido: da 24 a 64 caratteri, solo lettere, numeri, - e _.")
            return 1
        c.collector_token = token
        c.token_created_at = datetime.datetime.now(datetime.timezone.utc)
        audit(db, SimpleNamespace(email="cli"), "importa token", "client", c.code, c.full)
        db.commit()
        print(f"Token importato per {c.full}: la VM collector lo usa dal prossimo giro (entro un minuto).")
    else:
        token = _new_token(c)
        audit(db, SimpleNamespace(email="cli"), "nuovo token", "client", c.code, c.full + " (il token precedente non vale più)")
        db.commit()
        print(f"Nuovo token per {c.full} (non viene mostrato di nuovo; sul satellite: .\\agent.ps1 -AddSecret tornado -Token):")
        print(token)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
