"""Script di esempio in Python: non interroga niente, mostra solo come si scrive un check.

    --host        indirizzo dell'apparato (qui viene solo ripetuto nel risultato)
    --errore      simula un apparato che non risponde
Per un vero check: copia questo file, interroga l'apparato in check() e restituisci le macchine trovate.
"""
from inventory_agent import CheckError, credentials, machine, parser, run


def check(a):
    if a.errore:
        raise CheckError(f"{a.host}: connessione rifiutata (errore simulato)")
    cred = credentials()
    return [machine(kind="firewall", vendor="Esempio", name="FW-ESEMPIO", model="Modello finto", serial="ESEMPIO0001",
                    version="1.2.3", extra={"host": a.host, "utente_ricevuto": bool(cred["user"])})]


p = parser("Check di esempio (Python)")
p.add_argument("--host", required=True)
p.add_argument("--errore", action="store_true")
run(check, p)
