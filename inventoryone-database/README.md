# inventoryone-database

La parte di database condivisa tra il **collector** (che scrive i rapporti) e **InventoryOne** (che li elabora): la
tabella dei rapporti, l'utente del collector e i suoi permessi. Il database è il PostgreSQL di InventoryOne, sulla VM
ToolsCloud.

```
VM collector ──INSERT──►  collector_reports  ──legge e segna "elaborato"──►  InventoryOne
      ▲                                                                          │
      └──────── SELECT ──── collector_clients (vista: clienti attivi + token) ◄──┘
```

## Cosa crea `sql/collector-reports.sql`

| Oggetto | A cosa serve |
|---|---|
| tabella `collector_reports` | un rapporto per riga (`report` in JSON), con il codice e il nome del cliente dati dal webhook; `source` è unico: lo stesso rapporto non entra due volte |
| utente `inventoryone_collector` | l'utente della VM collector; massimo 5 connessioni |
| permessi del collector | **solo `INSERT`** su `collector_reports` e `SELECT` sulla vista `collector_clients`; non legge e non modifica nient'altro |
| permessi di InventoryOne | la tabella passa all'utente `inventoryone`, che legge i rapporti e li segna come elaborati (`processed_at`, `process_error`) |

La vista `collector_clients` (codice, nome e token dei clienti **attivi** con un token) non è in questo repository: la
crea la migrazione 0005 di `inventoryone-app`, perché dipende dalla tabella `clients` dell'applicazione. Se la vista
c'è già, lo script dà il permesso di lettura al collector; se manca, lo dà la migrazione.

## Uso

Una volta, sulla VM ToolsCloud, come amministratore di PostgreSQL. Il file va in `/tmp`: l'utente `postgres` non
legge la tua cartella personale.

```bash
sudo cp ~/collector-reports.sql /tmp/ && sudo chmod 644 /tmp/collector-reports.sql
cd /tmp && sudo -u postgres psql -d inventoryone -v ON_ERROR_STOP=1 -v pw="PASSWORD-DEL-COLLECTOR" -f /tmp/collector-reports.sql
```

La password è quella che poi va nel `collector.conf` della VM collector (`DB_PASSWORD`). Lo script si può rilanciare:
non cancella niente (con una password nuova, la cambia).

Per far arrivare il collector al database serve anche una riga in `pg_hba.conf` (`hostssl`, solo per
`inventoryone_collector` e solo dall'indirizzo della VM) e la porta 5432 aperta verso quella VM: i dettagli e i
controlli sono nel `README.md` di `inventoryone-collector`.

## Ordine di messa in servizio

1. questo script (tabella, utente, permessi);
2. `inventoryone-app`: migrazioni (la 0004 e la 0005 lavorano su questa tabella e creano la vista);
3. `inventoryone-collector`: `install.sh`, poi collector-sync.

I primi due passi vanno bene in qualunque ordine: se la vista nasce prima dell'utente del collector, il permesso di
lettura lo dà questo script; se nasce dopo, lo dà la migrazione.

## Dove sono le migrazioni

Le migrazioni delle tabelle dell'applicazione (clienti, macchine, utenti…) sono in
`inventoryone-app/backend/alembic/`: seguono i modelli dell'applicazione e viaggiano con lei. Qui c'è solo ciò che
**non** appartiene all'applicazione: quello che il collector usa direttamente.
