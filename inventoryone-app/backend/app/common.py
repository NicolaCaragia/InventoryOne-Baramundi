import re
from datetime import timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Client, Host, Installation

VENDORS = ["Fortinet", "Palo Alto", "SonicWall", "Windows Server", "Linux", "Citrix", "Veeam", "Broadcom ESXi", "Proxmox", "Hyper-V"]
# vendor per cui il modello non si chiede: vale il nome del prodotto
FIXED_PRODUCT = {"Windows Server": "Windows Server"}
ILO_RE = re.compile(r"^iLO ([4-8]) (\S.{0,38})$")


def clean(v, maxlen: int, field: str, required: bool = True) -> str:
    s = str(v if v is not None else "").strip()
    if required and not s:
        raise HTTPException(422, f"Campo obbligatorio: {field}")
    if len(s) > maxlen:
        raise HTTPException(422, f"{field}: massimo {maxlen} caratteri")
    return s


def clean_url(v, field: str = "link") -> str:
    s = clean(v, 300, field, required=False)
    if s and not re.match(r"^https?://", s, re.I):
        raise HTTPException(422, f"{field}: deve iniziare con http:// o https://")
    return s


def num_id(raw: str | int, prefix: str = "") -> int:
    s = str(raw)
    if prefix and s.startswith(prefix):
        s = s[len(prefix):]
    if not s.isdigit():
        raise HTTPException(404, "Elemento non trovato")
    return int(s)


def get_client(db: Session, ref: str) -> Client:
    code = str(ref or "").split("-")[0].strip()
    c = db.scalar(select(Client).where(Client.code == code))
    if not c:
        raise HTTPException(404, "Cliente non trovato")
    return c


def install_row(i: Installation) -> dict:
    c = i.client
    return {"id": f"i{i.id}", "client": c.full, "vendor": i.vendor, "product": i.product, "version": i.version, "server": i.server,
            "tipo": i.tipo, "host": i.host, "runs_on": i.runs_on, "cluster": i.cluster,
            "collega": c.technician.name if c.technician else "",
            "link_mon": c.link_mon, "link_sp": c.link_sp, "link_pw": c.link_pw, "dismessa": i.status == "dismesso",
            "aggiornato": (i.last_seen if i.last_seen.tzinfo else i.last_seen.replace(tzinfo=timezone.utc)).isoformat() if i.last_seen else ""}


def host_row(h: Host) -> dict:
    return {"id": f"h{h.id}", "client": h.client.full, "host": h.name, "ilo": h.ilo, "dismessa": h.status == "dismesso"}


def parse_ilo(s: str) -> tuple[int, str]:
    m = ILO_RE.match(str(s or "").strip())
    if not m:
        raise HTTPException(422, "iLO non valido: usa il formato «iLO 5 2.96» (generazione 4-8 e release)")
    return int(m.group(1)), m.group(2).strip()
