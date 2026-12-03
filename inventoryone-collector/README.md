# VM collector

La VM **in cloud, nella tua DMZ**, che riceve i rapporti dei satelliti (la macchina **satellite** di ogni cliente, con
il repository `inventoryone-satellite`), li archivia e li scrive nel database di InventoryOne (PostgreSQL sulla VM ToolsCloud). È la sola
macchina che i satelliti raggiungono, con un **nome DNS pubblico** sulla porta 443; il database non è esposto.

```
 Satellite = macchina del cliente (riceve dagli agent Baramundi)
   │  HTTPS 443, POST /event/inv-<CLIENTE>?token=…   {"day": "2026-11-27", "client": "ACME01", "report": "<JSON>"}
   ▼
┌─ VM collector ──────────────────────────────────────────────────────────────────────────────────┐
│ Caddy :443          il tuo certificato (o self-signed); passa solo POST /event/inv-*, il resto 404│
│   ▼                                                                                               │
│ Tornado Webhook Collector  127.0.0.1:8080   un webhook e un token per cliente (collector-sync)    │
│   ▼                                                                                               │
│ Tornado Engine      127.0.0.1:4747   regola «archivia»: controlla cliente e giorno                │
│   ▼  executor archive                                                                             │
│ /var/lib/inventoryone-collector/archive/<CLIENTE>/<AAAA-MM-GG>.jsonl   un rapporto per riga       │
│   ▼                                                                                               │
│ inventoryone-forwarder   legge l'archivio, inserisce nel database, ricorda fin dove è arrivato    │
└───┼───────────────────────────────────────────────────────────────────────────────────────────────┘
    ▼  PostgreSQL 5432 (rete interna), utente inventoryone_collector: può solo inserire
 VM ToolsCloud: database inventoryone, tabella collector_reports
    ▼  InventoryOne li elabora ogni minuto (mai clienti nuovi): aggiorna Macchine e installazioni
 scheda del cliente, Panoramica (vedi README principale, «Dati dagli agent»)
```

## Perché l'archivio e il forwarder

Tornado non scrive direttamente nel database: scrive ogni rapporto su disco, e un servizio a parte (il forwarder)
lo inserisce.
- **Non si perde niente.** Se il database è fermo, anche per giorni, i rapporti restano in archivio e partono appena
  torna su, nell'ordine in cui sono arrivati. Lo stato (`forwarder/state.json`) sopravvive ai riavvii.
- **Niente doppioni.** Ogni riga del database ha la sua origine (file e posizione nell'archivio): se un rapporto viene
  inserito due volte (per esempio dopo un riavvio a metà), il database tiene solo il primo.
- **Si vede cosa è arrivato.** Un file per cliente e per giorno; si tengono `RETENTION_DAYS` giorni (predefinito 30),
  e un file si toglie solo dopo che è stato inserito.
- **Il database può arrivare dopo.** Senza `DB_HOST` la VM archivia soltanto.

## Installazione

### 1. Sulla VM ToolsCloud: tabella, utente e accesso al database

Una volta, come amministratore. Sceglierai una password per l'utente del collector: serve anche al punto 2.

Copia sulla VM ToolsCloud il file `sql/collector-reports.sql` del repository **inventoryone-database** (per esempio con `scp`), mettilo in `/tmp` (l'utente `postgres` non legge la tua cartella personale) e lancialo da lì:
```bash
sudo cp ~/collector-reports.sql /tmp/ && sudo chmod 644 /tmp/collector-reports.sql
cd /tmp && sudo -u postgres psql -d inventoryone -v ON_ERROR_STOP=1 -v pw="PASSWORD-DEL-COLLECTOR" -f /tmp/collector-reports.sql
```
Crea la tabella `collector_reports` e l'utente `inventoryone_collector`, che **può solo inserire in quella tabella**:
non legge e non modifica nient'altro. L'utente di InventoryOne la può leggere e segnare i rapporti come elaborati.

Poi PostgreSQL deve accettare connessioni dalla VM collector (oggi ascolta solo sulla macchina stessa).
Sostituisci `IP-TOOLSCLOUD` (l'indirizzo della VM ToolsCloud), `IP-COLLECTOR` (quello della VM collector, come la vede
ToolsCloud) e `15` (la versione: `ls /etc/postgresql`):
**Lancia tutto il blocco** e controlla alla fine che `ss` mostri la 5432 anche sull'indirizzo di rete (non solo su 127.0.0.1):
```bash
# ascolta anche sull'indirizzo della rete interna
sudo sed -i "s/^#\?listen_addresses.*/listen_addresses = 'localhost,IP-TOOLSCLOUD'/" /etc/postgresql/15/main/postgresql.conf
# solo la VM collector, solo questo utente, solo questo database, con password
echo "host inventoryone inventoryone_collector IP-COLLECTOR/32 scram-sha-256" | sudo tee -a /etc/postgresql/15/main/pg_hba.conf
sudo systemctl restart postgresql
# se c'è il firewall: la 5432 solo dalla VM collector
sudo ufw allow from IP-COLLECTOR to any port 5432 proto tcp     # solo se ufw è installato e attivo
sudo ss -ltn | grep 5432
```

### 2. La VM collector

VM **Debian 12**, 2 core, **4 GB di RAM** (per compilare Tornado; dopo ne basta 1), 20 GB di disco, in DMZ.
I satelliti la raggiungono da Internet sulla porta **443** con il suo **nome DNS pubblico**; lei raggiunge il database
sulla **5432** della VM ToolsCloud. Se hai già il certificato, mettilo **prima** di `install.sh` (sezione
«Certificato» qui sotto): così non viene creato quello self-signed.

Copia **questa cartella** sulla VM (dal PC, per esempio `scp -r collector admin@IP-COLLECTOR:~/`), poi sulla VM:
```bash
cd ~/collector
sudo ./install.sh
```
(se dice che non è eseguibile: `chmod +x install.sh bin/*`)

| Domanda | Risposta |
|---|---|
| Nome o IP della VM | il **nome DNS pubblico** con cui la raggiungono i satelliti |
| Indirizzo del database | IP della VM ToolsCloud (Invio = nessuno: per ora si archivia soltanto) |
| Porta, nome del database, utente | Invio: `5432`, `inventoryone`, `inventoryone_collector` |
| Password | quella scelta al punto 1 |
| Cifratura | `prefer` (usa TLS se il database lo offre) o `require` (obbligatoria) |
| Giorni di archivio | Invio: 30 |

Poi installa i pacchetti, **compila Tornado** (15-30 minuti con 2 core), crea l'utente `tornado`, i servizi
`tornado-engine`, `tornado-webhook-collector`, `inventoryone-forwarder` e `caddy` e, **solo se non c'è già un
certificato**, uno self-signed; alla fine **prova la connessione al database** e stampa l'indirizzo per i satelliti,
che tipo di certificato usa e la sua impronta.

Si può rilanciare per aggiornare, cambiare il nome o il database: webhook dei clienti, archivio e **certificato
restano** (il certificato non viene mai sovrascritto).

**Compilazione di Tornado.** Avviene una volta sola, con la versione di Tornado (`TORNADO_REF`) e di Rust
(`RUST_TOOLCHAIN`, oggi `1.100.0`) fissate in cima a `install.sh`: una Rust più nuova potrebbe non compilare più quella
versione di Tornado. Sorgenti, Rust e file intermedi restano in `/opt/tornado-build` (alcuni GB): alla fine
`install.sh` chiede se cancellarli (servono solo per ricompilare quando cambia la versione di Tornado).
Per **non compilare sulla VM** (niente Rust né compilatore in DMZ), compila una volta su un'altra macchina con la
**stessa versione di Debian** e passa i due binari:
```bash
sudo TORNADO_BIN_DIR=/home/admin/tornado-bin ./install.sh    # contiene tornado_engine e tornado_webhook_collector
```

### Certificato

Caddy usa sempre questi due file:

| File | Contenuto |
|---|---|
| `/etc/inventoryone-collector/tls/collector.crt` | il certificato **con la catena** (fullchain: prima il certificato della VM, poi gli intermedi) |
| `/etc/inventoryone-collector/tls/collector.key` | la chiave privata |

Per mettere il tuo (prima o dopo `install.sh`):
```bash
sudo install -d -m 750 /etc/inventoryone-collector/tls
sudo cp fullchain.pem /etc/inventoryone-collector/tls/collector.crt
sudo cp privkey.pem   /etc/inventoryone-collector/tls/collector.key
sudo chown root:caddy /etc/inventoryone-collector/tls /etc/inventoryone-collector/tls/collector.*
sudo chmod 644 /etc/inventoryone-collector/tls/collector.crt
sudo chmod 640 /etc/inventoryone-collector/tls/collector.key
sudo systemctl reload caddy          # se install.sh è già stato lanciato
```
(se `install.sh` non è ancora stato lanciato, il gruppo `caddy` non esiste: fai `chown` e `chmod` dopo, oppure lascia
fare a `install.sh`, che li sistema da solo.)

`install.sh` controlla che il certificato valga per il nome della VM, che la chiave sia della stessa coppia e che non
scada entro 30 giorni, e avvisa se qualcosa non va. Con un certificato di un'autorità pubblica i satelliti non devono
importare niente; quando lo rinnovi basta sostituire i due file e `sudo systemctl reload caddy`.

## Clienti

**I clienti si creano in InventoryOne, non qui.** Un amministratore crea il cliente (codice e nome) e InventoryOne
genera il **token** del satellite: lo mostra una sola volta, con le righe da scrivere nel `config.json` del
satellite. `collector-sync` (timer ogni minuto, come root) legge dal database di InventoryOne la vista
`collector_clients` (codice, nome e token dei clienti **attivi** con un token) e tiene allineati i webhook:
- cliente nuovo, token nuovo («Nuovo token» nel dettaglio del cliente) o nome cambiato → il webhook si riscrive;
- cliente dismesso o eliminato → il webhook si toglie: i suoi invii vengono rifiutati;
- se cambia qualcosa si riavvia `tornado-webhook-collector`.

Se il database non risponde, `collector-sync` non tocca niente. Se la vista è vuota ma qui ci sono webhook, non li
toglie (probabile errore di configurazione): per toglierli davvero tutti, `collector-sync.py --allow-empty`.

```bash
sudo collector-client list                                    # clienti (webhook) presenti sulla VM
sudo collector-client sync                                    # allinea subito, senza aspettare il minuto
sudo python3 /opt/inventoryone-collector/collector-sync.py --dry-run   # cosa cambierebbe
journalctl -u collector-sync -n 20                            # cosa ha fatto
```

Il cliente è deciso dal **token**: codice e nome stanno nel webhook, non li sceglie il satellite, e nel database
finiscono quelli. Il satellite invia anche il codice del suo `config.json`: se non coincide (per esempio un config
copiato da un altro cliente) il rapporto va comunque al cliente del token, il forwarder lo segnala nel log e nella
riga resta `agent_client` diverso da `client_code`. Due clienti con lo stesso codice non possono esistere
(InventoryOne lo rifiuta), e i dati di un satellite non possono finire in un altro cliente.

InventoryOne **non crea mai clienti** dai rapporti: un rapporto di un cliente che non esiste resta in
`collector_reports` con l'errore «il cliente … non esiste in InventoryOne».

**Senza InventoryOne** (`DB_HOST` vuoto, solo laboratorio) `collector-sync` non fa niente e i webhook si gestiscono a
mano: `sudo collector-client add ACME01 "ACME S.p.A."` (stampa il token), `renew`, `rename`, `remove`. Con
InventoryOne collegato questi comandi sono disattivati: il webhook verrebbe sovrascritto o tolto al giro successivo.

**Passare a collector-sync** (VM con clienti creati prima con `collector-client`): perché i satelliti non vadano
toccati, il token che usano già si importa in InventoryOne **prima** di aggiornare la VM. Per ogni cliente:
```bash
# sulla VM collector: il token attuale
sudo python3 -c 'import json; print(json.load(open("/etc/tornado_webhook_collector/webhooks/inv-ACME01.json"))["token"])'
# su ToolsCloud (chiede il token, che così non resta nella cronologia)
sudo /opt/inventoryone/scripts/create-admin.sh client-token ACME01 --import
```
Il cliente deve già esistere in InventoryOne. Poi `sudo ./install.sh` sulla VM e `sudo collector-client sync`:
non deve togliere nessun cliente.

**Ogni cliente è un file**: `/etc/tornado_webhook_collector/webhooks/inv-<CODICE>.json` (codice in `id` e `client`,
nome in `client_name`, `token`), `root:tornado 640`. Non si modificano a mano: li scrive `collector-sync`.
Tornado prova a leggere come webhook **ogni file** di quella cartella: non lasciarci copie o altri file.

## Dove sta ogni cosa

| Percorso | Contenuto |
|---|---|
| `/etc/inventoryone-collector/collector.conf` | nome della VM, impronta del certificato, **sezione database** (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSLMODE`), giorni di archivio |
| `/etc/inventoryone-collector/tls/` | `collector.crt` (con la catena) e `collector.key`: il tuo certificato o quello self-signed (la chiave è leggibile solo da Caddy) |
| `/etc/tornado/` | engine: configurazione e regola (`rules.d/inventoryone/rules/010_archivia.json`) |
| `/etc/tornado_webhook_collector/webhooks/` | un file per cliente, con codice, nome e token (leggibile solo da root e `tornado`) |
| `/var/lib/inventoryone-collector/archive/` | i rapporti ricevuti |
| `/var/lib/inventoryone-collector/forwarder/` | stato della consegna e rapporti rifiutati (dati non validi, o file con un giorno non valido); anche questi si cancellano dopo i giorni di archivio |
| `/opt/inventoryone-collector/` | forwarder e modello del webhook |

Per cambiare il database basta modificare la sezione in `collector.conf`: il forwarder rilegge il file da solo al
giro successivo (`sudo journalctl -u inventoryone-forwarder -n 5` mostra «configurazione riletta»), oppure
rilancia `install.sh`. Se `install.sh` si sente rifiutare la password, la richiede subito.

Il certificato per i satelliti (solo la parte pubblica) è in `/etc/inventoryone-collector/collector-public.crt`.

| Cosa | Comando |
|---|---|
| Stato dei servizi | `systemctl status caddy tornado-engine tornado-webhook-collector inventoryone-forwarder` |
| Messaggi | `journalctl -u tornado-engine -u tornado-webhook-collector -u inventoryone-forwarder -n 50` |
| Prova del database | `sudo -u tornado python3 /opt/inventoryone-collector/forwarder.py --check` |
| Cosa resta da consegnare | `sudo -u tornado python3 /opt/inventoryone-collector/forwarder.py --status` |
| Ultimi rapporti di un cliente | `tail -n 1 /var/lib/inventoryone-collector/archive/ACME01/$(date -u +%F).jsonl` |
| Sul database (ToolsCloud) | `sudo -u postgres psql -d inventoryone -c "select id, client_code, agent_host, received_at from collector_reports order by id desc limit 10"` |

## Backup

Sulla VM l'unica cosa che non si ricrea rilanciando `install.sh` è la configurazione: **webhook dei clienti (token)**,
`collector.conf` (password del database) e il certificato. L'archivio serve solo finché i rapporti non sono consegnati
(poi i dati stanno nel database di ToolsCloud, che ha il suo backup).
```bash
sudo tar czf /root/collector-config-$(date +%F).tar.gz /etc/inventoryone-collector /etc/tornado_webhook_collector/webhooks
```
Il file contiene segreti: **copialo fuori dalla VM** (per esempio `scp` verso un server di backup, non in DMZ) e tienilo
protetto; un backup che resta solo sulla VM non serve se la VM si perde. Ogni tanto **prova il ripristino** su una VM
di prova:
```bash
sudo tar xzf collector-config-AAAA-MM-GG.tar.gz -C /     # prima di install.sh: token e certificato restano quelli
sudo ./install.sh                                         # risponde con i valori di collector.conf
sudo collector-client sync && sudo collector-client list     # devono esserci tutti i clienti
```

## Sicurezza

- Agli agent risponde solo Caddy, e solo a `POST /event/inv-CODICE`; collector, engine e forwarder ascoltano solo
  sulla VM. Caddy non tiene il registro degli accessi e il collector logga a livello `warn`: i token, che viaggiano
  nell'indirizzo, non finiscono nei log.
- Cliente e giorno diventano parte del percorso del file: la regola li accetta solo se sono un codice cliente valido e
  una data, quindi un agent non può scrivere fuori dalla sua cartella.
- Verso il database la VM usa un utente che **può solo inserire** in `collector_reports`: anche se la VM fosse
  compromessa, da lì non si leggono né si modificano i dati di InventoryOne. PostgreSQL accetta quell'utente solo
  dall'IP della VM (`pg_hba.conf`). La password sta in `collector.conf`, leggibile solo da root e `tornado`.
- I servizi girano con l'utente `tornado`, senza privilegi; possono scrivere solo in `/var/lib/inventoryone-collector`.
- **Certificato**: in produzione quello che fornisci tu per il nome DNS pubblico (vedi «Certificato»); in laboratorio
  quello self-signed, che il satellite accetta solo se è importato tra le radici attendibili del server.
- La VM è in DMZ ed esposta su Internet solo sulla 443: dalla DMZ verso la rete interna serve solo la 5432 del database.

## Laboratorio su un PC

Per provare questa configurazione su un PC Windows con WSL, senza VM: `..\lab\README.md`.

## Da fare

- in InventoryOne: una pagina «Macchine» (oggi si vedono le installazioni Windows Server, non le altre macchine)
- (con un certificato pubblico il pinning nel satellite non serve più)

Provato: `install.sh` sulla VM del laboratorio (Debian 12), con la consegna nel PostgreSQL di
ToolsCloud. Corretto dopo la prima installazione: Caddy non poteva leggere il certificato (cartella
`/etc/inventoryone-collector` ora a 751); su una VM installata prima basta `sudo chmod 751 /etc/inventoryone-collector`
e `sudo systemctl restart caddy`.
