import pytest
from conftest import Api
from fastapi.testclient import TestClient

from app.main import app


def make_user(admin, email, role="tecnico", pw="Password-Valida-1", name=None):
    """Un utente nuovo. Un amministratore può «abilitare admin» con la sua password; un tecnico è solo un nome."""
    r = admin.post("/api/users", {"email": email, "name": name or email.split("@")[0].replace(".", " ").title(), "role": role, "password": pw})
    assert r.status_code == 201, r.text
    a = Api(TestClient(app))
    if role == "admin":
        assert a.login(password=pw).status_code == 200
    a.id = r.json()["id"]
    a.name = r.json()["name"]
    return a


def clear_limiter():
    from app.security import limiter
    limiter.hits.clear()


# ---------- accesso: niente login, «Abilita admin» per modificare ----------
def test_read_without_login_write_needs_admin(anon):
    assert anon.get("/api/datasets/inventory").status_code == 200
    assert anon.get("/api/clients").status_code == 200
    assert anon.get("/api/technicians").status_code == 200
    assert anon.get("/api/auth/me").json()["isAdmin"] is False
    assert anon.get("/healthz").json() == {"ok": True}
    assert anon.post("/api/clients", {"code": "ANON01", "name": "x", "technician": "Admin"}).status_code == 401
    assert anon.get("/api/users").status_code == 401
    assert anon.get("/api/collector/status").status_code == 401
    assert anon.get("/login", follow_redirects=False).status_code == 307   # la vecchia pagina di accesso non c'è più


def test_enable_admin_wrong_password_and_limit(anon):
    clear_limiter()
    for _ in range(5):
        assert anon.login(password="sbagliata").status_code == 401
    assert anon.login().status_code == 429   # bloccato dopo 5 errori dallo stesso indirizzo
    clear_limiter()
    assert anon.login(password="p" * 5000).status_code == 422
    r = anon.login()
    assert r.status_code == 200 and r.json()["isAdmin"] is True
    assert anon.get("/api/auth/me").json()["isAdmin"] is True
    clear_limiter()


def test_csrf_required(admin):
    body = {"email": "csrf@example.com", "name": "Prova Csrf", "role": "tecnico", "password": "Password-Valida-1"}
    assert admin.tc.post("/api/users", json=body).status_code == 403   # senza il token di sicurezza
    assert admin.post("/api/users", body).status_code == 201


def test_cookie_flags(client_app):
    r = TestClient(app).post("/api/auth/admin", json={"password": "Admin-Password-1"})
    sc = r.headers.get_list("set-cookie")
    assert any("session=" in c and "HttpOnly" in c and "SameSite=lax" in c for c in sc)


# ---------- ruoli ----------
def test_roles(admin):
    make_user(admin, "tecnico@example.com")
    # la password di un tecnico non abilita admin: modifica solo l'amministratore
    t = Api(TestClient(app))
    assert t.login(password="Password-Valida-1").status_code == 401
    clear_limiter()
    assert admin.get("/api/audit").status_code == 200
    # esistono solo due ruoli: tecnico e amministratore
    assert admin.post("/api/users", {"email": "l@example.com", "name": "Lettore", "role": "lettura", "password": "Password-Valida-1"}).status_code == 422


def test_last_admin_protected(admin):
    users = admin.get("/api/users").json()
    me = next(u for u in users if u["email"] == "admin@example.com")
    assert admin.patch(f"/api/users/{me['id']}", {"role": "tecnico"}).status_code == 409
    assert admin.delete(f"/api/users/{me['id']}").status_code == 409
    assert admin.patch(f"/api/users/{me['id']}", {"active": False}).status_code == 409


def test_password_policy_and_session_revocation(admin):
    assert admin.post("/api/users", {"email": "debole@example.com", "name": "Debole", "role": "admin", "password": "corta"}).status_code == 422
    assert admin.post("/api/users", {"email": "senzanome@example.com", "name": " ", "role": "tecnico", "password": "Password-Valida-1"}).status_code == 422
    u = make_user(admin, "rev@example.com", role="admin", pw="Prima-Password-1")
    assert admin.patch(f"/api/users/{u.id}", {"password": "Seconda-Password-2"}).status_code == 200
    assert u.get("/api/auth/me").json()["isAdmin"] is False   # la vecchia sessione admin non vale più
    assert u.login(password="Seconda-Password-2").status_code == 200
    assert admin.patch(f"/api/users/{u.id}", {"active": False}).status_code == 200
    assert u.get("/api/auth/me").json()["isAdmin"] is False

# ---------- dati demo e dataset ----------
def test_seed_and_datasets(admin):
    inv = admin.get("/api/datasets/inventory").json()
    hosts = admin.get("/api/datasets/hosts").json()
    clients = admin.get("/api/clients").json()
    # due clienti dimostrativi: il primo dell'amministratore, il secondo di un collega finto (tecnico senza password)
    assert len(clients) == 2 and len(inv) == 35 and len(hosts) == 8
    by = {c["client"]: c for c in clients}
    assert by["301245-BERTOLI MECCANICA"]["collega"] == "Admin" and by["410872-ROSSI LOGISTICA"]["collega"] == "Chiara Ferri"
    assert next(t for t in admin.get("/api/technicians").json() if t["name"] == "Chiara Ferri")
    assert {r["vendor"] for r in inv} == {"Fortinet", "Palo Alto", "SonicWall", "Windows Server", "Linux", "Citrix", "Veeam", "Broadcom ESXi", "Proxmox", "Hyper-V"}
    row = inv[0]
    assert {"id", "client", "vendor", "product", "version", "server", "tipo", "host", "runs_on", "cluster", "collega", "link_mon", "dismessa"} <= set(row)
    assert row["id"].startswith("i") and hosts[0]["id"].startswith("h")
    # esempio di «Manuale»: i vendor che nessun check legge non hanno la data di aggiornamento, gli altri sì
    assert all(not r["aggiornato"] for r in inv if r["vendor"] == "Fortinet") and all(r["aggiornato"] for r in inv if r["vendor"] == "Proxmox")
    assert hosts[0]["ilo"].startswith("iLO ")


# ---------- clienti / installazioni / host ----------
def test_client_lifecycle(admin):
    r = admin.post("/api/clients", {"code": "TST001", "name": "azienda prova", "technician": "Andrea Greco"})
    assert r.status_code == 201 and r.json()["client"] == "TST001-AZIENDA PROVA"
    assert admin.post("/api/clients", {"code": "tst001", "name": "x", "technician": "Andrea Greco"}).status_code == 409
    assert admin.post("/api/clients", {"code": "a!", "name": "x", "technician": "Andrea Greco"}).status_code == 422
    assert admin.post("/api/clients", {"code": "TST002", "name": "x", "technician": "Inesistente"}).status_code == 422
    full = "TST001-AZIENDA PROVA"
    i = admin.post("/api/installations", {"client": full, "vendor": "Palo Alto", "product": "PA-440", "version": "11.2.3", "server": "FW-01", "tipo": "HW", "host": "FW-01"})
    assert i.status_code == 201, i.text
    iid = i.json()["id"]
    assert admin.post("/api/installations", {"client": full, "vendor": "Palo Alto", "product": "PA-440", "version": "11.2.3", "server": "FW-01"}).status_code == 409
    assert admin.post("/api/installations", {"client": full, "vendor": "Altro", "product": "x", "version": "1", "server": "s"}).status_code == 422
    # il modello serve sempre, tranne per Windows Server; per Linux è la distribuzione
    assert admin.post("/api/installations", {"client": full, "vendor": "Fortinet", "version": "7.4.5", "server": "FW-09"}).status_code == 422
    w = admin.post("/api/installations", {"client": full, "vendor": "Windows Server", "version": "2025", "server": "SRV-01", "tipo": "VM"})
    assert w.status_code == 201 and w.json()["product"] == "Windows Server"
    assert admin.patch(f"/api/installations/{w.json()['id']}", {"product": "", "version": "2022"}).json()["product"] == "Windows Server"
    lx = admin.post("/api/installations", {"client": full, "vendor": "Linux", "product": "Debian", "version": "12", "server": "SRV-LNX01", "tipo": "VM"})
    assert lx.status_code == 201 and lx.json()["vendor"] == "Linux" and lx.json()["product"] == "Debian"
    for x in (w, lx):
        admin.post(f"/api/installations/{x.json()['id']}/dismiss")
        assert admin.delete(f"/api/installations/{x.json()['id']}").status_code == 204
    # modifica
    p = admin.patch(f"/api/installations/{iid}", {"version": "11.2.5", "server": "FW-02"})
    assert p.json()["version"] == "11.2.5" and p.json()["server"] == "FW-02"
    # eliminare senza dismettere non si può
    assert admin.delete(f"/api/installations/{iid}").status_code == 409
    assert admin.post(f"/api/installations/{iid}/dismiss").json()["dismessa"] is True
    assert admin.post(f"/api/installations/{iid}/restore").json()["dismessa"] is False
    admin.post(f"/api/installations/{iid}/dismiss")
    assert admin.delete(f"/api/installations/{iid}").status_code == 204
    assert not [x for x in admin.get("/api/datasets/inventory").json() if x["id"] == iid]
    # host
    h = admin.post("/api/hosts", {"client": full, "host": "HOST-01", "ilo": "iLO 6 1.64"})
    assert h.status_code == 201 and h.json()["ilo"] == "iLO 6 1.64"
    assert admin.post("/api/hosts", {"client": full, "host": "HOST-02", "ilo": "iLO 9 1.0"}).status_code == 422
    assert admin.post("/api/hosts", {"client": full, "host": "host-01", "ilo": "iLO 5 2.96"}).status_code == 409
    hid = h.json()["id"]
    assert admin.patch(f"/api/hosts/{hid}", {"ilo": "iLO 7 1.12"}).json()["ilo"] == "iLO 7 1.12"
    admin.post(f"/api/hosts/{hid}/dismiss")
    assert admin.delete(f"/api/hosts/{hid}").status_code == 204
    # attività
    a = admin.post("/api/activities", {"client": full, "first": "Mario", "last": "Rossi", "desc": "Prova", "date": "2026-11-05", "link": "https://t.example/1"})
    assert a.status_code == 201
    assert admin.post("/api/activities", {"client": full, "first": "M", "last": "R", "desc": "x", "date": "5/11/2026"}).status_code == 422
    assert admin.post("/api/activities", {"client": full, "first": "M", "last": "R", "desc": "x", "date": "2026-11-05", "link": "javascript:alert(1)"}).status_code == 422
    assert len(admin.get("/api/activities", params={"client": full}).json()) == 1
    # cliente vuoto → si elimina; con dati → prima dismettere
    assert admin.delete("/api/clients/TST001").status_code == 409      # ha un'attività: prima si dismette (B3)
    admin.post("/api/clients/TST001/dismiss")
    assert admin.delete("/api/clients/TST001").status_code == 204
    assert admin.get("/api/clients").json().__len__() == 2   # i due clienti di esempio


def test_delete_client_with_data_needs_dismiss(admin):
    code = "166094"
    c = next(x for x in admin.get("/api/clients").json() if x["code"] == code) if any(x["code"] == code for x in admin.get("/api/clients").json()) else admin.get("/api/clients").json()[0]
    assert admin.delete(f"/api/clients/{c['code']}").status_code in (409,)


def test_security_headers(client_app):
    r = client_app.get("/healthz")
    assert r.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in r.headers["content-security-policy"]


# ---------- correzioni della revisione ----------
def test_client_can_be_edited(admin):
    admin.post("/api/clients", {"code": "EDT001", "name": "prima", "technician": "Andrea Greco"})
    r = admin.patch("/api/clients/EDT001", {"name": "dopo", "technician": "Chiara Fontana", "link_mon": "https://mon.example/1"})
    assert r.status_code == 200 and r.json()["client"] == "EDT001-DOPO" and r.json()["collega"] == "Chiara Fontana" and r.json()["link_mon"] == "https://mon.example/1"
    assert admin.patch("/api/clients/EDT001", {"link_sp": "javascript:alert(1)"}).status_code == 422
    assert admin.patch("/api/clients/EDT001", {"technician": "Nessuno"}).status_code == 422
    assert admin.delete("/api/clients/EDT001").status_code == 204


def test_cli_creates_admin_without_prompt(admin, monkeypatch):
    # l'installazione guidata passa la password in una variabile d'ambiente, senza chiederla da tastiera
    from app import cli
    monkeypatch.setenv("INVENTORYONE_NEW_PASSWORD", "Da-Installazione-1")
    assert cli.main(["cli", "create-admin", "installato@example.com"]) == 0
    assert cli.main(["cli", "create-admin", "installato@example.com"]) == 1          # esiste già: non lo tocca
    a = Api(TestClient(app))
    assert a.login(password="Da-Installazione-1").status_code == 200   # la sua password abilita admin
    monkeypatch.setenv("INVENTORYONE_NEW_PASSWORD", "debole")
    with pytest.raises(SystemExit):
        cli.main(["cli", "create-admin", "altro@example.com"])


def test_asset_and_catalog_sections_are_gone(admin):
    # le sezioni «Asset» e «Catalogo asset» sono state tolte: le loro pagine e API non esistono più
    for url in ("/api/assets", "/api/assets/summary", "/api/catalog", "/asset/AST-000001", "/api/assets/labels?ids=1"):
        assert admin.get(url).status_code == 404, url


# ---------- tecnici = nomi assegnati ai clienti ----------
def test_only_admin_writes_technicians_too(admin):
    t = make_user(admin, "mario.verdi@example.com")                      # un tecnico: è un nome, non modifica niente
    assert admin.post("/api/clients", {"code": "OWN001", "name": "suo cliente", "technician": t.name}).status_code == 201
    mine = "OWN001-SUO CLIENTE"
    inst = {"vendor": "Fortinet", "product": "FortiGate 60F", "version": "7.4.5", "server": "FW-01", "tipo": "HW"}
    # anche sul SUO cliente, senza modalità admin non si scrive niente
    assert t.post("/api/installations", {"client": mine, **inst}).status_code == 401
    assert t.post("/api/hosts", {"client": mine, "host": "HOST-01", "ilo": "iLO 5 2.96"}).status_code == 401
    assert t.post("/api/activities", {"client": mine, "first": "M", "last": "V", "desc": "x", "date": "2026-11-10"}).status_code == 401
    assert t.patch("/api/clients/OWN001", {"link_mon": "https://mon.example/own"}).status_code == 401
    # l'amministratore sì
    i = admin.post("/api/installations", {"client": mine, **inst})
    assert i.status_code == 201
    assert admin.patch(f"/api/installations/{i.json()['id']}", {"version": "7.4.8"}).status_code == 200
    admin.post(f"/api/installations/{i.json()['id']}/dismiss")
    admin.delete(f"/api/installations/{i.json()['id']}")
    admin.post("/api/clients/OWN001/dismiss")
    assert admin.delete("/api/clients/OWN001").status_code == 204


def test_admin_manages_technicians(admin):
    t = make_user(admin, "anna.neri@example.com")
    names = [x["name"] for x in admin.get("/api/technicians").json()]
    assert "Anna Neri" in names and "Andrea Greco" in names           # ogni utente attivo è assegnabile
    # nome ed email senza doppioni
    assert admin.post("/api/users", {"email": "altra@example.com", "name": "anna  NERI", "role": "tecnico", "password": "Password-Valida-1"}).status_code == 409
    assert admin.post("/api/users", {"email": "anna.neri@example.com", "name": "Altra", "role": "tecnico", "password": "Password-Valida-1"}).status_code == 409
    # modifica di nome ed email
    r = admin.patch(f"/api/users/{t.id}", {"name": "Anna Neri Rossi", "email": "anna@example.com"})
    assert r.status_code == 200 and r.json()["name"] == "Anna Neri Rossi" and r.json()["email"] == "anna@example.com"
    assert admin.patch(f"/api/users/{t.id}", {"name": "Andrea Greco"}).status_code == 409
    # il nome nuovo compare subito sui suoi clienti
    admin.post("/api/clients", {"code": "ADM001", "name": "cliente di anna", "technician": "Anna Neri Rossi"})
    assert next(c for c in admin.get("/api/clients").json() if c["code"] == "ADM001")["collega"] == "Anna Neri Rossi"
    assert next(u for u in admin.get("/api/users").json() if u["id"] == t.id)["clients"] == 1
    admin.post("/api/activities", {"client": "ADM001", "first": "Anna", "last": "Neri", "desc": "fatto", "date": "2026-11-10"})
    # non si elimina un tecnico che ha clienti: prima si riassegnano
    assert admin.delete(f"/api/users/{t.id}").status_code == 409
    assert admin.patch("/api/clients/ADM001", {"technician": "Andrea Greco"}).status_code == 200
    assert admin.delete(f"/api/users/{t.id}").status_code == 204
    assert all(x["id"] != t.id for x in admin.get("/api/users").json())
    assert "Anna Neri Rossi" not in [x["name"] for x in admin.get("/api/technicians").json()]
    assert len(admin.get("/api/activities", params={"client": "ADM001"}).json()) == 1   # le sue attività restano
    # un tecnico disattivato non è più assegnabile
    d = make_user(admin, "disattivato@example.com")
    admin.patch(f"/api/users/{d.id}", {"active": False})
    assert admin.post("/api/clients", {"code": "ADM002", "name": "x", "technician": d.name}).status_code == 422
    admin.post("/api/clients/ADM001/dismiss")
    assert admin.delete("/api/clients/ADM001").status_code == 204


def test_logout_invalidates_old_session_cookie(client_app):
    a = Api(TestClient(app))
    assert a.login().status_code == 200
    old = a.tc.cookies.get("session")
    assert a.get("/api/auth/me").json()["isAdmin"] is True
    assert a.post("/api/auth/logout").json() == {"ok": True}
    # il cookie copiato prima dell'uscita non vale più
    other = TestClient(app)
    other.cookies.set("session", old)
    assert other.get("/api/auth/me").json()["isAdmin"] is False
    # uscire con una sessione già scaduta o assente non dà errore
    assert TestClient(app).post("/api/auth/logout").status_code == 200
    # si rientra normalmente
    assert a.login().status_code == 200 and a.get("/api/auth/me").json()["isAdmin"] is True


def test_pages_have_no_inline_scripts_and_strict_csp(anon):
    import re
    r = anon.get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "app" / "static"
    for name in ("index.html",):
        html = (static / name).read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), name
        assert not re.search(r"\son[a-z]+\s*=", html), name


def test_client_token_created_shown_once_and_renewed(admin, monkeypatch):
    from sqlalchemy import select
    from app.config import settings
    from app.db import SessionLocal
    from app.models import Client
    monkeypatch.setattr(settings, "collector_url", "https://collector.esempio.it")
    r = admin.post("/api/clients", {"code": "TOK001", "name": "token prova", "technician": "Andrea Greco"})
    assert r.status_code == 201
    j = r.json()
    t1 = j["token"]
    assert len(t1) == 48 and j["token_set"] is True and j["token_created"]
    assert j["send_url"] == "https://collector.esempio.it/event/inv-TOK001"
    # negli elenchi il token non c'è mai, solo se esiste
    listed = next(c for c in admin.get("/api/clients").json() if c["code"] == "TOK001")
    assert "token" not in listed and listed["token_set"] is True and listed["last_report"] == ""
    assert t1 not in admin.get("/api/clients").text
    # nuovo token: diverso, il vecchio non vale più (nel database c'è solo il nuovo)
    t2 = admin.post("/api/clients/TOK001/token").json()["token"]
    assert t2 != t1
    with SessionLocal() as db:
        assert db.scalar(select(Client.collector_token).where(Client.code == "TOK001")) == t2
    # solo un amministratore
    tecnico = make_user(admin, "tok.tecnico@example.com")
    assert tecnico.post("/api/clients/TOK001/token").status_code == 401


def test_cli_client_token_new_and_import(admin, monkeypatch, capsys):
    from sqlalchemy import select
    import io
    from app import cli
    from app.db import SessionLocal
    from app.models import Client
    admin.post("/api/clients", {"code": "TOK002", "name": "import", "technician": "Andrea Greco"})
    assert cli.main(["cli", "client-token", "TOK002"]) == 0
    new = capsys.readouterr().out.strip().splitlines()[-1]
    with SessionLocal() as db:
        assert db.scalar(select(Client.collector_token).where(Client.code == "TOK002")) == new
    old = "Vecchio_Token-dalla-VM-collector-0123456789"
    monkeypatch.setattr("sys.stdin", io.StringIO(old + "\n"))
    assert cli.main(["cli", "client-token", "tok002", "--import"]) == 0
    with SessionLocal() as db:
        assert db.scalar(select(Client.collector_token).where(Client.code == "TOK002")) == old
    monkeypatch.setattr("sys.stdin", io.StringIO("corto\n"))
    assert cli.main(["cli", "client-token", "TOK002", "--import"]) == 1
    assert cli.main(["cli", "client-token", "NONCE1"]) == 1


def test_technician_needs_no_password_admin_does(admin):
    r = admin.post("/api/users", {"email": "solo.nome@example.com", "name": "Solo Nome", "role": "tecnico"})
    assert r.status_code == 201 and r.json()["hasPassword"] is False
    assert admin.post("/api/users", {"email": "adm.senza@example.com", "name": "Adm Senza", "role": "admin"}).status_code == 422
    uid = r.json()["id"]
    assert admin.patch(f"/api/users/{uid}", {"role": "admin"}).status_code == 422          # un admin senza password no
    assert admin.patch(f"/api/users/{uid}", {"role": "admin", "password": "Nuovo-Admin-12"}).status_code == 200
    a = Api(TestClient(app))
    assert a.login(password="Nuovo-Admin-12").status_code == 200 and a.get("/api/auth/me").json()["name"] == "Solo Nome"


def test_director_page_serves_the_app_and_redirects_trailing_slash(client_app):
    """Le funzioni di amministrazione compaiono solo su /director: stessa applicazione, la barra finale rimanda."""
    r = client_app.get("/director")
    assert r.status_code == 200 and "InventoryOne" in r.text and r.headers["cache-control"] == "no-store"
    assert r.text == client_app.get("/").text
    r = client_app.get("/director/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/director"
