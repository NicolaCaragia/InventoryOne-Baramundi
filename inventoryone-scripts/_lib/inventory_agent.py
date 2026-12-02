"""Aiuti comuni per gli script Python dell'agent di InventoryOne.

Servono a far rispettare a tutti gli script lo stesso contratto (vedi README.md), senza riscriverlo ogni volta:

    from inventory_agent import parser, credentials, machine, run

    def check(a):
        cred = credentials()                       # INV_USER, INV_PASSWORD, INV_TOKEN
        ...interroga l'apparato su a.host...
        return [machine(kind="firewall", vendor="Fortinet", name="FW-01", model="FortiGate 200F",
                        serial="FG200F...", version="7.4.5")]

    p = parser("Stato di un FortiGate")
    p.add_argument("--host", required=True)
    run(check, p)

run() stampa su stdout {"machines": [...]} ed esce con 0; se check() solleva un'eccezione scrive il messaggio
su stderr ed esce con 2. L'agent si occupa di tutto il resto.
"""
import argparse
import json
import os
import sys

# tipi di macchina che InventoryOne conosce
KINDS = ("firewall", "hypervisor", "server", "workstation", "host", "switch", "storage", "appliance")


class CheckError(Exception):
    """Errore previsto (apparato non raggiungibile, credenziali sbagliate...): il messaggio va nel rapporto così com'è."""


def parser(description: str) -> argparse.ArgumentParser:
    return argparse.ArgumentParser(description=description)


def credentials() -> dict:
    """Le credenziali che l'agent ha passato allo script (vuote se il check non ha "secret")."""
    return {"user": os.environ.get("INV_USER", ""), "password": os.environ.get("INV_PASSWORD", ""),
            "token": os.environ.get("INV_TOKEN", "")}


def machine(*, kind: str, vendor: str, name: str, model: str = "", serial: str = "", version: str = "",
            cluster: str = "", runs_on: str = "", extra: dict | None = None) -> dict:
    """Una macchina nel formato del contratto. kind, vendor e name sono obbligatori."""
    if kind not in KINDS:
        raise CheckError(f"tipo di macchina non valido: {kind!r} (ammessi: {', '.join(KINDS)})")
    if not vendor or not name:
        raise CheckError("vendor e name sono obbligatori")
    m = {"kind": kind, "vendor": vendor, "name": name, "model": model, "serial": serial, "version": version,
         "cluster": cluster, "runs_on": runs_on}
    if extra:
        m["extra"] = extra
    return m


def run(check, p: argparse.ArgumentParser) -> None:
    args = p.parse_args()
    try:
        machines = check(args)
    except CheckError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    except Exception as e:  # errore imprevisto: tipo e messaggio, senza la traccia completa
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)
    json.dump({"machines": list(machines or [])}, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    sys.exit(0)
