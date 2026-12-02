"""Versione di Proxmox VE e livello di patch, in sola lettura, tramite l'API REST di Proxmox.

    --host          indirizzo di un nodo Proxmox (con un cluster basta uno: i nodi si leggono tutti)
    --port          porta dell'API (predefinita 8006)
    --fingerprint   impronta SHA-256 del certificato del nodo (per il certificato self-signed di Proxmox);
                    in alternativa --ca-file con il certificato dell'autorità. Senza nessuno dei due si usa
                    il controllo normale del sistema (va bene con un certificato pubblico, es. Let's Encrypt)
    --insecure      non controlla il certificato: SOLO per il laboratorio (il token va a un server non verificato);
                    il rapporto riporta extra.tls = «NON verificato»

Credenziale (secret del check): utente = «utente@realm!nometoken», password = il secret del token API.
Il token deve avere solo il permesso Sys.Audit (vedi README.md).

Per ogni nodo restituisce una macchina `hypervisor`: version = versione di Proxmox VE (es. 8.2.4, l'ultimo numero è la
patch), extra = kernel, rilascio, build, pacchetti principali. Usa solo richieste GET.
"""
import hashlib
import socket
import ssl
import sys
from urllib.parse import quote

import requests
from inventory_agent import CheckError, credentials, machine, parser, run

TIMEOUT = 20
# pacchetti che interessano per capire a che punto è l'aggiornamento del nodo
PACKAGES = ("pve-manager", "proxmox-ve", "pve-qemu-kvm", "qemu-server", "pve-container", "libpve-common-perl",
            "proxmox-backup-client", "pve-firmware", "openssl", "openssh-server", "libc6", "systemd")


def cert_fingerprint(host: str, port: int) -> str:
    """Impronta SHA-256 (esadecimale, maiuscola) del certificato presentato dal nodo."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT) as s, ctx.wrap_socket(s, server_hostname=host) as t:
            der = t.getpeercert(binary_form=True)
    except OSError as e:
        raise CheckError(f"{host}:{port} non raggiungibile: {e}")
    return hashlib.sha256(der).hexdigest().upper()


def norm_fp(s: str) -> str:
    return "".join(c for c in s if c in "0123456789abcdefABCDEF").upper()


class Api:
    def __init__(self, host: str, port: int, user: str, secret: str, verify):
        self.base = f"https://{host}:{port}/api2/json"
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"PVEAPIToken={user}={secret}"
        self.s.verify = verify

    def get(self, path: str):
        try:
            r = self.s.get(self.base + path, timeout=TIMEOUT)
        except requests.exceptions.SSLError as e:
            raise CheckError(f"certificato non accettato: {str(e).splitlines()[0][:200]} (usa --fingerprint o --ca-file)")
        except requests.exceptions.RequestException as e:
            raise CheckError(f"API Proxmox non raggiungibile: {type(e).__name__}")
        if r.status_code == 401:
            raise CheckError("credenziali rifiutate dall'API Proxmox (utente!token o secret sbagliati)")
        if r.status_code == 403:
            raise CheckError(f"permesso negato su {path}: al token serve il ruolo con Sys.Audit su /")
        if r.status_code != 200:
            raise CheckError(f"{path}: risposta HTTP {r.status_code}")
        return r.json().get("data")


def check(a):
    cred = credentials()
    if not cred["user"] or not cred["password"]:
        raise CheckError("manca la credenziale: utente «utente@realm!nometoken» e password = secret del token")
    if "!" not in cred["user"] or "@" not in cred["user"]:
        raise CheckError("l'utente deve essere nel formato utente@realm!nometoken (per esempio inventory@pve!inventoryone)")

    tls = "verificato"
    if a.insecure:
        # solo laboratorio: il token viaggia verso un server di cui non si controlla l'identità
        verify = False
        tls = "NON verificato (--insecure)"
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    elif a.fingerprint:
        got = cert_fingerprint(a.host, a.port)
        if got != norm_fp(a.fingerprint):
            raise CheckError(f"il certificato di {a.host} non ha l'impronta attesa (trovata {got}): non mi fido")
        verify = False                      # certificato già verificato con l'impronta
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    elif a.ca_file:
        verify = a.ca_file
    else:
        verify = True

    api = Api(a.host, a.port, cred["user"], cred["password"], verify)
    ver = api.get("/version") or {}
    cluster_name = ""
    try:
        for item in api.get("/cluster/status") or []:
            if item.get("type") == "cluster":
                cluster_name = item.get("name", "")
    except CheckError:
        pass                                 # nodo singolo: nessun cluster

    nodes = sorted(n["node"] for n in (api.get("/nodes") or []) if n.get("node"))
    if not nodes:
        raise CheckError("l'API non elenca nessun nodo (il token ha il permesso Sys.Audit su /?)")

    out = []
    for node in nodes:
        n = quote(node, safe="")
        extra = {"release": ver.get("release", ""), "repoid": ver.get("repoid", ""), "api_host": a.host, "tls": tls}
        version = ver.get("version", "") if node == nodes[0] and len(nodes) == 1 else ""
        online = True
        try:
            st = api.get(f"/nodes/{n}/status") or {}
            pv = st.get("pveversion", "")            # es. pve-manager/8.2.4/faa83925c9641325
            parts = pv.split("/")
            if len(parts) >= 2:
                version = parts[1]
            extra["kernel"] = st.get("current-kernel", {}).get("release") or st.get("kversion", "")
            if st.get("boot-info"):
                extra["boot"] = st["boot-info"].get("mode", "")
            extra["cpu_modello"] = (st.get("cpuinfo") or {}).get("model", "")
            extra["ram_totale_gb"] = round((st.get("memory") or {}).get("total", 0) / 1024 ** 3, 1)
            extra["uptime_s"] = st.get("uptime", 0)
        except CheckError as e:
            if "HTTP 5" in str(e) or "non raggiungibile" in str(e):
                online = False
                extra["errore"] = str(e)
            else:
                raise
        if online:
            try:
                pk = {p.get("Package"): p.get("OldVersion") or p.get("Version") for p in (api.get(f"/nodes/{n}/apt/versions") or [])}
                extra["pacchetti"] = {k: pk[k] for k in PACKAGES if k in pk}
                if not version and pk.get("pve-manager"):
                    version = pk["pve-manager"]
            except CheckError as e:
                extra["pacchetti_errore"] = str(e)
        if not version:
            version = ver.get("version", "")
        out.append(machine(kind="hypervisor", vendor="Proxmox", name=node, model="Proxmox VE", version=version,
                           cluster=cluster_name, extra=extra))
    return out


p = parser("Versione e patch di Proxmox VE (API in sola lettura)")
p.add_argument("--host", required=True)
p.add_argument("--port", type=int, default=8006)
p.add_argument("--fingerprint", default="")
p.add_argument("--ca-file", dest="ca_file", default="")
p.add_argument("--insecure", action="store_true", help="non controllare il certificato (solo laboratorio)")
run(check, p)
