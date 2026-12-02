# InventoryOne-Baramundi

Inventario tecnico dei clienti che **si aggiorna da solo**. Presso ogni cliente il **server Baramundi** fa da
**satellite**: distribuisce gli script ai client, raccoglie i loro risultati, fa i suoi check sull'infrastruttura
(firewall, iLO, hypervisor) e manda tutto con un webhook HTTPS al **collector**, in una DMZ in cloud. Il collector
scrive nel database; **InventoryOne** lo elabora e mostra, cliente per cliente, server e versioni.

![Architettura di InventoryOne-Baramundi](architettura.svg)

1. **Il job Baramundi** lancia lo script sul client; lo script manda il risultato al **satellite** (il server
   Baramundi) sulla porta 5660.
2. **Il satellite** aggiunge i suoi check e invia tutto al **collector** con un webhook HTTPS.
3. **Il collector** riconosce il cliente dal **token** e scrive nel **database**.
4. **InventoryOne** elabora i rapporti e aggiorna server e versioni. Non crea mai clienti: li crea un amministratore,
   e il token generato in quel momento è quello che il satellite del cliente deve usare.

Sui client non c'è niente di nostro: gli «agent» sono quelli di Baramundi, che eseguono gli script con i suoi job.

**In breve:** Baramundi fa già il lavoro pesante (job, agent, server presso il cliente). InventoryOne-Baramundi aggiunge gli script di lettura, un ricevitore sul server Baramundi, un collector sicuro in cloud e una dashboard che mostra versioni e patch di ogni cliente.

## Le cartelle

Il progetto è diviso in sei parti, una cartella ciascuna (nascono come sei repository). Restano **una accanto all'altra**: il satellite cerca gli script in
`..\inventoryone-scripts`.

![I repository di InventoryOne e il flusso dei dati](repository.svg)

| Cartella | Cos'è | Dove va |
|---|---|---|
| *(questa pagina)* | panoramica, architettura, come si collegano i pezzi | solo documentazione |
| `inventoryone-scripts` | **catalogo dei check**, per categoria (Windows, hypervisor, Linux, firewall…), e il loro contratto | nella cartella script di Baramundi (per i job sui client) e, con `Copy-Scripts.ps1`, nel satellite |
| `inventoryone-satellite` | ricevitore sulla porta 5660, check sull'infrastruttura, invio al collector | sul **server Baramundi** del cliente |
| `inventoryone-collector` | **VM collector**: Caddy (HTTPS), Tornado, archivio, forwarder, collector-sync | una VM Debian nella DMZ in cloud, con nome DNS pubblico |
| `inventoryone-database` | tabella `collector_reports`, utente del collector e permessi | PostgreSQL di ToolsCloud |
| `inventoryone-app` | **l'applicazione** (FastAPI + PostgreSQL): dashboard, elaborazione dei rapporti, migrazioni | su ToolsCloud |

Ognuno ha il suo `README.md` con installazione e dettagli.

## Come si mette in servizio

Una volta sola, in quest'ordine:

1. **Database** (`inventoryone-database`): tabella, utente del collector e permessi.
2. **Applicazione** (`inventoryone-app`): installazione su ToolsCloud e migrazioni. Alla prima apertura c'è la sola
   lettura; per modificare si apre **`https://<server>/director`**, si preme **«Abilita admin»** e si scrive la password di un amministratore (sulla pagina normale il pulsante non c'è).
3. **Collector** (`inventoryone-collector`): VM Debian 12 in DMZ con `install.sh` (circa 30 minuti per compilare
   Tornado). Il certificato per il nome DNS pubblico lo fornisci tu (`collector.crt` con la catena e `collector.key`);
   `install.sh` non lo sovrascrive mai.

## Un cliente nuovo

1. **InventoryOne**: un amministratore aggiunge il cliente (codice, nome, tecnico). InventoryOne mostra **una volta**
   il token e le righe per il `config.json` del satellite. Entro un minuto la VM collector accetta il cliente.
2. **Server Baramundi (satellite)**: si copia `inventoryone-satellite`, si crea il suo Python con
   `Get-PortablePython.ps1`, si copiano dal catalogo i check che fa lui, si scrive `config.json`, si salva il token e
   si attiva il ricevitore (`-SetupListener`).
3. **Client**: gli script del catalogo vanno nella cartella script di Baramundi e un **job Baramundi** li esegue sui
   client con `-SendTo http://<server Baramundi>:5660/report`, per esempio ogni giorno alle 02:30.
4. **InventoryOne**: dopo il primo invio il cliente ha i suoi Windows Server con la versione.

**Rete:** client → server Baramundi sulla **5660**; server Baramundi → Internet → collector sulla **443**;
collector (DMZ) → database di InventoryOne sulla **5432**.

## Cose da sapere

- **InventoryOne si usa solo nella rete interna.** Non c'è un login: la lettura è libera, per modificare serve
  «Abilita admin». Non va esposto su Internet.
- **Il token identifica il cliente.** Un codice cliente già usato dà errore, e un rapporto con il token di un altro
  cliente finisce comunque nel cliente del token.
- **Eliminare un cliente cancella tutto quello che ha** (installazioni, host, macchine, storico, attività, rapporti).
  Se ha dati va prima dismesso. Non si torna indietro, a parte la copia di sicurezza notturna.
- **Tra client e satellite oggi non c'è autenticazione** (HTTP semplice sulla 5660): è una scelta, per non appesantire
  il lavoro del tecnico. Il rischio si limita con una regola firewall: solo i client del cliente.

## Stato (2 dicembre 2026)

**Provato in laboratorio**, dall'inizio alla fine: client → satellite (Windows Server 2025) → collector (certificato
self-signed) → PostgreSQL → InventoryOne, con clienti e token creati in InventoryOne. Prove automatiche: 36 per
l'applicazione (SQLite e PostgreSQL), 13 per il collector, 82 controlli dell'interfaccia con Chromium.
Provati in laboratorio anche il check Windows (lanciato a mano come lo farebbe Baramundi) e il check **Proxmox VE**
(versione e patch via API in sola lettura), che compare nella dashboard come installazione «Proxmox».

**Non ancora provato:** il satellite su un server Baramundi vero, un job Baramundi vero (i comandi sono stati lanciati
a mano), il collector in cloud con nome DNS e il certificato vero, collector-sync su una VM vera, il check Proxmox
con il controllo del certificato (in laboratorio gira con `-Insecure`). Il satellite non ha `checks` nel suo
`config.json`: i check li lancia Baramundi (il check Proxmox gira sul server del satellite, con un token di sola lettura).

**Da fare:**
- come il server Baramundi raggiunge firewall, iLO e il resto dell'infrastruttura
- i check nel catalogo: Fortinet, Palo Alto, VMware, Hyper-V, Linux, iLO (Windows e Proxmox ci sono)
- un installatore per il satellite (oggi i passi sono a mano)
- una pagina «Macchine» in InventoryOne (oggi Windows Server e hypervisor si vedono come installazioni)

