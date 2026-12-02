<img src="backend/app/static/logo.svg" alt="" width="64" align="left">

# InventoryOne — inventario tecnico dei clienti


## Cos'è

InventoryOne è un **sito web interno** (si installa su un vostro server, non è un servizio in cloud) che tiene in un unico posto l'inventario tecnico dei clienti di un'azienda IT: **quali prodotti e quali versioni sono installati presso ogni cliente**, su quali macchine, chi è il tecnico di riferimento e che cosa è stato fatto.

Si usa dal browser, dal PC e dal telefono. I dati stanno in un database PostgreSQL sulla vostra macchina; in HTTPS. **Non c'è un login**: chi raggiunge il sito (solo dalla rete interna) legge tutto; per modificare si preme **Abilita admin** e si scrive la password di amministratore.

## A cosa serve

- **Sapere subito dove intervenire.** «Quali clienti hanno ancora FortiOS 7.0?» — due clic dalla Panoramica, oppure un filtro nella Panoramica dettagliata, ed esporti l'elenco in Excel.
- **Avere la scheda di ogni cliente.** Firewall, hypervisor (ESXi, Proxmox, Hyper-V), server Windows e Linux, Veeam, Citrix, host fisici con la versione di iLO; i collegamenti a monitoraggio, SharePoint e password; il registro delle ultime attività.
- **Lavorare in più persone.** Tutti consultano senza accedere; ogni cliente ha un tecnico di riferimento; le modifiche si fanno in modalità admin, con la password di amministratore. Il registro delle modifiche per ora è spento.
- **Non perdere nulla.** Ciò che non serve più si *dismette* (sparisce dalle viste ma si può ripristinare) prima di poterlo eliminare; copia di sicurezza automatica ogni notte.

Vendor gestiti: Fortinet, Palo Alto, SonicWall, Windows Server, Linux, Citrix, Veeam, Broadcom ESXi, Proxmox, Hyper-V e HPE iLO. Interfaccia in italiano e tedesco.

**Com'è fatto:** Python · FastAPI · SQLAlchemy · PostgreSQL · Caddy (HTTPS). Si installa **direttamente su una macchina Debian**, come un normale servizio di sistema: niente Docker.

## Anteprima

Le immagini mostrano i clienti di esempio (dati e nomi inventati) che si possono caricare durante l'installazione.

**Panoramica**: grafici per vendor e versione, con il numero di host installati.
![Panoramica](docs/screenshots/02-panoramica.png)

**Panoramica dettagliata**: filtri per tecnico, cliente, vendor, versione e tipo; numeri ed elenco si aggiornano subito, e si esporta in Excel.
![Panoramica dettagliata](docs/screenshots/04-panoramica-dettagliata.png)

**Dettaglio cliente**: panoramica delle versioni, elenco delle installazioni (una scheda per ogni tipo presente), host con iLO e ultime attività.
![Dettaglio cliente](docs/screenshots/03-cliente.png)

**Aggiungere**: con *Abilita Modifica* compare un solo «+»; si sceglie che cosa aggiungere e si compilano i campi di quel tipo.
![Aggiungere un'installazione](docs/screenshots/06-aggiungi.png)

**Sul telefono**: menu compatto in alto, pagine a tutta larghezza.
![Telefono](docs/screenshots/05-telefono.png)

## Cosa c'è dentro

| Sezione | Cosa fa |
|---|---|
| Panoramica | Grafici per vendor e versione, widget «Installazioni totali» |
| Panoramica dettagliata | Filtri per tecnico, cliente, vendor, versione, tipo; export Excel |
| Clienti | Dettaglio cliente con installazioni, host, attività e collegamenti (monitoraggio, SharePoint, password); modifica dei dati, dismissione, eliminazione. Il numero «Installazioni» conta anche gli host |
| Utenti | (solo in modalità admin) i tecnici da assegnare ai clienti e gli amministratori, la cui password abilita la modalità admin |

**Che cosa si registra**

| Tipo | Vendor | Campi |
|---|---|---|
| Firewall | Fortinet, Palo Alto, SonicWall | Nome firewall, tipo (HW/VM), modello, versione |
| Server | Windows Server | Nome server, tipo, versione (il modello non serve) |
| Server | Linux | Nome server, tipo, distro, versione |
| Server | Citrix, Veeam | Nome server, tipo, modello, versione |
| Hypervisor | Broadcom ESXi, Proxmox, Hyper-V | Nome host, tipo, modello, versione |
| Host | server fisico | Nome host, generazione e release di iLO |

**Chi può fare cosa** (non c'è login: InventoryOne sta solo nella rete interna)

| | Può |
|---|---|
| Chiunque apra il sito | Consultare tutto: Panoramica, clienti, installazioni, host, attività, macchine. Nessuna modifica |
| Modalità admin (si apre `/director`, poi «Abilita admin» + password di un amministratore) | Tutto: clienti (con il token del satellite), installazioni, host, attività, utenti. «Disabilita admin» torna alla sola lettura; la modalità admin scade dopo `SESSION_HOURS` (12 ore) |

Gli **utenti** sono di due tipi: il **tecnico** è solo un nome da assegnare ai clienti (non accede e non modifica, non serve una password); l'**amministratore** ha una password, ed è quella che abilita la modalità admin (se ce n'è più di uno, vale la password di ognuno). Un utente che ha ancora clienti assegnati non si può eliminare: prima vanno assegnati a qualcun altro. Deve restare almeno un amministratore attivo.

Il **registro delle modifiche** («chi ha fatto cosa») per ora è spento: non si scrive niente. La tabella `audit_log` e ciò che conteneva restano nel database. (Le «Ultime attività» del cliente non c'entrano: sono note scritte a mano e restano.)

**Dismettere ed eliminare**: clienti, installazioni e host non si cancellano subito. Prima si *dismettono* (spariscono dalle viste, ma in modalità modifica si possono ripristinare); solo ciò che è dismesso si può eliminare, con una conferma. Eliminare un cliente (solo in modalità admin) **cancella tutto quello che ha**: installazioni, host, macchine con lo storico delle versioni, attività e i rapporti ricevuti dal collector; il suo token non vale più e il webhook sparisce entro un minuto. Non si torna indietro (resta solo la copia di sicurezza notturna). Un cliente appena creato e senza nessun dato si elimina anche senza dismetterlo.

## Installazione da zero su Proxmox

Tempo: circa mezz'ora. Servono un server Proxmox, un PC da cui lo gestisci e Internet per la VM (scarica i pacchetti).
Sulla VM si installa tutto direttamente: PostgreSQL, Caddy e Python dai pacchetti di Debian, InventoryOne come servizio. **Non serve Docker.**

### 1. Crea la macchina virtuale

Serve una VM con **Debian 12** (va bene anche Debian 13 o Ubuntu 24.04): 2 core, 2 GB di RAM, 20 GB di disco. Puoi crearla in due modi.

**A — Dall'interfaccia web di Proxmox**

1. Scarica l'immagine **Debian 12 «netinst»** da debian.org e caricala: *local → ISO Images → Upload*.
2. **Create VM**: nome `inventoryone`, l'ISO di Debian, spunta *Qemu Agent*, disco 20 GB, 2 core, 2048 MB, rete `vmbr0`.
3. Avvia la VM, apri la **Console** e installa Debian (*Install*, non grafica). Crea un utente normale. Alla scelta del software lascia spuntati solo **SSH server** e **standard system utilities**.
4. Entra con il tuo utente e prepara la macchina:
   ```bash
   su -
   apt update && apt install -y sudo git
   usermod -aG sudo NOME_UTENTE
   exit
   ```
   Esci e rientra perché il gruppo `sudo` abbia effetto. (Se non hai impostato la password di root durante l'installazione, il tuo utente ha già `sudo`: basta `sudo apt update && sudo apt install -y git`.)

**B — Dalla shell di Proxmox** (più veloce; richiede Proxmox 7.2 o successivo)

Sulla shell del nodo Proxmox (non dentro una VM). Controlla il nome dello spazio dischi con `pvesm status` (qui `local-lvm`) e che il numero 9100 sia libero con `qm list`; cambia password, IP e gateway con i tuoi.
```bash
wget -P /root https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2
qm create 9100 --name inventoryone --memory 2048 --cores 2 --cpu host \
  --net0 virtio,bridge=vmbr0 --scsihw virtio-scsi-pci --ostype l26 --serial0 socket --vga serial0
qm set 9100 --scsi0 local-lvm:0,import-from=/root/debian-12-genericcloud-amd64.qcow2 \
  --ide2 local-lvm:cloudinit --boot order=scsi0
qm resize 9100 scsi0 20G
qm set 9100 --ciuser admin --cipassword 'SCEGLI-UNA-PASSWORD' \
  --ipconfig0 ip=192.168.1.50/24,gw=192.168.1.1 --nameserver 192.168.1.1
qm start 9100
qm terminal 9100
```
**Le immagini cloud di Debian non accettano la password via SSH** (la `--cipassword` vale solo nella console): per entrare da SSH aggiungi al penultimo `qm set` l'opzione `--sshkeys /percorso/chiave-pubblica.pub` (con la tua chiave pubblica, per esempio quella del PC da cui userai `scp`).

L'ultimo comando apre la console della VM (per uscirne: Ctrl+O): premi Invio, accedi con `admin` e la password scelta, poi `sudo apt update && sudo apt install -y git`.

### 2. Dai alla VM un indirizzo che non cambia

```bash
hostname -I
```
mostra l'indirizzo attuale. **Fissalo** (con il modo B lo è già): con una prenotazione DHCP sul router, oppure con un IP statico. Se cambia, il sito non si apre più.

Scegli ora come aprirai il sito:
- **Con un nome** (consigliato), per esempio `inventario.lan`: crea il record nel DNS del router o dell'azienda, che punti all'IP della VM. In alternativa, su ogni PC, aggiungi nel file `hosts` la riga `192.168.1.50  inventario.lan`.
- **Con l'IP**: funziona subito, senza toccare il DNS.

### 3. Porta il progetto sulla VM

Dal PC dove hai il repository `inventoryone-app` (PowerShell), con l'utente e l'indirizzo della VM:
```powershell
scp -r C:\percorso\inventoryone-app admin@IP-DELLA-VM:~/
```
(la prima volta chiede di confermare l'impronta della VM: rispondi `yes`). Le cartelle copiate da Windows arrivano chiuse
agli altri utenti: `setup.sh` sistema i permessi da solo. In alternativa, `git clone` del repository o uno ZIP scaricato
da GitHub e copiato con `scp`, poi `unzip` sulla VM.

### 4. Lancia l'installazione guidata

```bash
cd inventoryone-app
chmod +x scripts/*.sh
sudo ./scripts/setup.sh
```
(se dice che non è eseguibile: `chmod +x scripts/*.sh`)

| Domanda | Cosa rispondere |
|---|---|
| Nome o IP | quello scelto al punto 2 |
| Certificato HTTPS | `1` rete interna · `2` se hai un dominio pubblico (Let's Encrypt) |
| Email dell'amministratore | la tua |
| Password | **Invio** per farla generare (la vedi alla fine), oppure scrivine una: almeno 10 caratteri con maiuscole, minuscole e un numero |
| Cliente di esempio | `s` per provare con un cliente finto (assegnato a te), `n` per partire vuoto |
| Copia giornaliera | `s`, ora `02:30` |
| Procedo? | `s` |

Lo script mostra un riepilogo e chiede conferma. Poi, in pochi minuti:
- installa **PostgreSQL**, **Caddy** e **Python** dai pacchetti del sistema;
- copia l'applicazione in `/opt/inventoryone` e crea il database (raggiungibile solo dalla macchina stessa);
- scrive la configurazione in `/etc/inventoryone/inventoryone.env`, con password casuali;
- attiva il servizio `inventoryone` (riparte da solo a ogni avvio) e l'HTTPS con Caddy;
- apre le porte 80 e 443 se c'è il firewall `ufw` e pianifica la copia giornaliera.

Alla fine stampa **indirizzo, email e password: annotali**. La password generata non viene salvata da nessuna parte.

### 5. Primo accesso

1. Dal PC apri `https://NOME-O-IP`.
2. **Avviso sul certificato** (solo con la scelta «rete interna»): è normale, il certificato è emesso dalla VM stessa. Per ora *Avanzate → Procedi*. Per toglierlo per sempre, installa sui dispositivi il certificato radice: l'installazione lo ha copiato nel file `InventoryOne/inventoryone-root.crt` (portalo sul PC, per esempio con `scp`).
   - *Windows:* doppio clic sul file → *Installa certificato* → *Computer locale* → *Autorità di certificazione radice attendibili*.
   - *macOS:* aprilo con *Accesso Portachiavi* e impostalo su *Fidati sempre*.
   - *iPhone:* aprilo, installa il profilo da *Impostazioni → Generali → VPN e gestione dispositivo*, poi attivalo in *Generali → Info → Impostazioni certificati attendibili*.
3. Apri `https://<server>/director`, in alto premi **Abilita admin**, scrivi la password stampata dall'installazione e cambiala subito: **Cambia password**. Per tornare alla sola lettura: **Disabilita admin**.

### 6. Primi passi (in modalità admin)

1. **Utenti → Nuovo utente**: aggiungi i colleghi come *Tecnico* (solo nome ed email, senza password). Un altro *Amministratore* serve solo se vuoi una seconda password che abiliti la modalità admin.
2. **Clienti → Aggiungi cliente** e scegli il tecnico a cui assegnarlo: InventoryOne mostra una volta il token del satellite.
3. Apri il cliente, premi **Abilita Modifica** e aggiungi host e installazioni con il «+» (scegli il tipo: host, Fortinet, Windows Server, Linux…) e le attività. Con **Modifica dati cliente** imposti nome, tecnico e collegamenti a monitoraggio, SharePoint e password.

Password dimenticata: `sudo /opt/inventoryone/scripts/create-admin.sh reset-password EMAIL-DELL-AMMINISTRATORE`.

I clienti di esempio si tolgono dall'elenco *Clienti* (*Abilita Modifica → Dismetti → Elimina*). Per ripartire del tutto da zero (**cancella tutti i dati**):
```bash
sudo systemctl stop inventoryone
sudo -u postgres dropdb inventoryone
sudo rm /etc/inventoryone/inventoryone.env
sudo ./scripts/setup.sh
```
e rispondi `n` ai clienti di esempio.

## Manutenzione

| Cosa | Comando |
|---|---|
| Vedere se funziona | `sudo systemctl status inventoryone` (e `caddy`, `postgresql`) |
| Leggere i messaggi | `sudo journalctl -u inventoryone -n 50` |
| Riavviare | `sudo systemctl restart inventoryone` |
| Aggiornare | nella cartella `InventoryOne`: `git pull`, poi `sudo ./scripts/setup.sh` e scegli **1** (dati e configurazione restano, il database si aggiorna da solo) |
| Cambiare indirizzo, certificato o orario del backup | `sudo ./scripts/setup.sh` e scegli **2** |
| Copia di sicurezza ora | `sudo /opt/inventoryone/scripts/backup.sh` → file in `/var/backups/inventoryone/` (si tengono le ultime 14) |
| Ripristinare | `sudo /opt/inventoryone/scripts/restore.sh /var/backups/inventoryone/inventoryone-AAAA-MM-GG.sql.gz` |
| Password persa | `sudo /opt/inventoryone/scripts/create-admin.sh reset-password utente@azienda.it` |
| Nuovo amministratore | `sudo /opt/inventoryone/scripts/create-admin.sh create-admin nuovo@azienda.it` |

**Dove sta ogni cosa**

| Percorso | Contenuto |
|---|---|
| `/opt/inventoryone/` | l'applicazione (`backend/`), il suo ambiente Python (`venv/`) e gli script |
| `/etc/inventoryone/inventoryone.env` | configurazione (indirizzo, password del database, chiave delle sessioni) |
| `/etc/caddy/Caddyfile` | configurazione dell'HTTPS |
| `/var/backups/inventoryone/` | copie di sicurezza |
| database `inventoryone` in PostgreSQL | tutti i dati |

Consigli: prima di un aggiornamento fai uno **snapshot della VM** da Proxmox; pianifica anche il backup della VM (*Datacenter → Backup*) e copia ogni tanto le copie di sicurezza fuori dalla VM.

**Copia fuori dalla VM e prova di ripristino.** Le copie in `/var/backups/inventoryone/` stanno sullo stesso disco del
database: se si perde la VM si perdono anche loro. Copiale regolarmente su un'altra macchina (contengono tutti i dati:
cartella protetta, non condivisa), per esempio dal server di backup:
```bash
scp admin@IP-TOOLSCLOUD:/var/backups/inventoryone/inventoryone-$(date +%F).sql.gz /backup/inventoryone/
```
(serve un utente che possa leggere la cartella, che è `700` di root: per esempio una regola `sudo` per quel solo
comando, oppure un `cron` di root che copia il file in una cartella leggibile da quell'utente.) Una copia che non si è
mai provata a ripristinare non è una copia sicura: ogni tanto (per esempio ogni 3 mesi) **prova il ripristino su una
VM di prova**, mai su quella vera:
```bash
sudo ./scripts/setup.sh                                                          # installazione nuova sulla VM di prova
sudo /opt/inventoryone/scripts/restore.sh /percorso/inventoryone-AAAA-MM-GG.sql.gz
```
poi apri il sito e controlla che clienti e installazioni ci siano e siano aggiornati alla data della copia.

### Se qualcosa non va

| Sintomo | Cosa controllare |
|---|---|
| L'installazione si è fermata con un errore | Rilancia `sudo ./scripts/setup.sh`: se la volta prima non era arrivata in fondo (manca l'HTTPS o l'amministratore) lo capisce e rifà la configurazione da solo |
| Il sito non si apre (Caddy ascolta solo sulla 80) | Probabile installazione interrotta: `sudo ./scripts/setup.sh` e scegli **2** |
| Il sito non si apre | `sudo systemctl status inventoryone caddy postgresql`: devono essere tutti *active*. Dal PC, `ping` verso la VM. Con un nome, prova prima con l'IP: se così funziona, il problema è il DNS |
| «Connessione non sicura» | È il certificato interno: vedi *Primo accesso*, punto 2 |
| Hai cambiato indirizzo alla VM | `sudo ./scripts/setup.sh`, scegli **2** e indica il nuovo indirizzo |
| «Troppi tentativi» | Dopo 5 password sbagliate in «Abilita admin» quel PC aspetta 5 minuti |
| Il servizio non parte | `sudo journalctl -u inventoryone -n 50` e guarda le ultime righe |
| L'HTTPS non risponde | `sudo journalctl -u caddy -n 50` |
| «Abilita admin» funziona solo in HTTPS (e il pulsante c'è solo su `/director`) | È voluto: in HTTP il browser non conserva la sessione |

## Browser e dispositivi

L'interfaccia è provata in modo automatico con **Chromium** (Chrome, Edge), **Firefox** e **WebKit** (il motore di Safari), a schermo largo, tablet e telefono. Servono versioni recenti (dal 2023 in poi). Sotto gli 800 px di larghezza il menu diventa una barra compatta in alto e le pagine occupano tutto lo schermo; le tabelle larghe scorrono al loro interno.

## Dati e importazione

Il servizio parte **vuoto**. L'importazione da Excel/CSV non c'è ancora: è il primo passo consigliato se hai già un inventario in un foglio.

## Dati dagli agent (inventario automatico)

I dati possono arrivare da soli, dagli **agent** installati presso i clienti:

```
satellite sul server Baramundi del cliente (repository inventoryone-satellite), che raccoglie anche i dati dei client gestiti da Baramundi
   │  HTTPS
   ▼
VM collector (repository inventoryone-collector: Caddy, Tornado, archivio, forwarder)
   │  PostgreSQL, utente inventoryone_collector (può solo inserire i rapporti e leggere la vista collector_clients)
   ▼
tabella collector_reports  ──►  InventoryOne la elabora ogni minuto  ──►  clienti, macchine, installazioni
```

Ogni rapporto non ancora elaborato (`processed_at` vuoto):
- **cliente**: si cerca per codice, quello del webhook cioè del **token** del satellite. InventoryOne **non crea mai
  clienti** dai rapporti: se il cliente non esiste, il rapporto si segna con l'errore «il cliente … non esiste in
  InventoryOne» (dopo averlo creato si rielabora con `reprocess-collector`). Un cliente dismesso non si aggiorna;
- **macchine** (tabella `machines`): riconosciute dal numero di serie nello stesso cliente, o da vendor e nome se manca;
  nuove → si creano, esistenti → si aggiornano; ogni cambio di versione va nello storico (`machine_versions`);
- **Windows Server** → anche un'installazione «Windows Server» con versione **anno · rilascio · build.patch**
  (es. `2025 · 24H2 · 26100.4349`) e tipo VM/HW: compare nella scheda del cliente, nella Panoramica e nei filtri come
  le righe inserite a mano. Una riga a mano con lo stesso nome di server si aggiorna (non si duplica); una riga
  dismessa resta com'è; i PC non diventano installazioni;
- un rapporto più vecchio dell'ultimo già visto non sovrascrive i dati; un rapporto con problemi si segna
  (`process_error`) e non blocca gli altri.

| Cosa | Dove |
|---|---|
| Ogni quanto elaborare | `COLLECTOR_POLL_SECONDS` in `/etc/inventoryone/inventoryone.env` (predefinito 60; 0 = solo a mano) |
| Elaborare subito, a mano | `sudo inventoryone-cli process-collector` (di norma lo fa il servizio da solo: «0 elaborati» vuol dire che non c'è niente in coda) |
| Rapporti e problemi | `GET /api/collector/status` (amministratori) |
| Macchine e storico | `GET /api/machines?client=CODICE`, `GET /api/machines/<id>/versions` |

**Prima volta su un server dove la VM collector scrive già** (tabella creata da `sql/collector-reports.sql` del repository inventoryone-database):
prima di aggiornare InventoryOne, come amministratore di PostgreSQL:
```bash
sudo -u postgres psql -d inventoryone -c "ALTER TABLE collector_reports ADD COLUMN IF NOT EXISTS process_error text; ALTER TABLE collector_reports OWNER TO inventoryone; GRANT SELECT, UPDATE ON collector_reports TO inventoryone;"
```
(oppure rilanciare lo script SQL aggiornato). Senza, l'aggiornamento si ferma con un messaggio che lo spiega.

### Token dei clienti

I clienti li crea **solo un amministratore** (Clienti → «+ Aggiungi cliente»: codice, nome, tecnico). Alla creazione
InventoryOne genera il **token** con cui il satellite del cliente invia alla VM collector e lo mostra **una sola
volta**, insieme alle righe per il `config.json` del satellite (l'indirizzo usa `COLLECTOR_URL` in
`/etc/inventoryone/inventoryone.env`, per esempio `https://collector.esempio.it`). Nel database il token sta in
`clients.collector_token`; le API non lo restituiscono più, mostrano solo se c'è e quando è stato creato.

La VM collector legge la vista `collector_clients` (codice, nome e token dei clienti attivi con un token) e ne fa i
webhook entro un minuto (`collector-sync`, vedi il `README.md` di inventoryone-collector, «Clienti»). Quindi:
- un codice già esistente si rifiuta (409);
- i dati di un satellite vanno sempre al cliente del suo token, qualunque codice abbia scritto nel `config.json`;
- **Nuovo token** (dettaglio del cliente, solo amministratori; o `POST /api/clients/<CODICE>/token`): il vecchio
  smette di valere entro un minuto, il satellite va aggiornato con `-AddSecret tornado -Token`;
- cliente **dismesso** o eliminato: il suo webhook sparisce, i suoi invii vengono rifiutati.

Dalla riga di comando (su ToolsCloud):
```bash
sudo /opt/inventoryone/scripts/create-admin.sh client-token ACME01            # nuovo token, stampato una volta
sudo /opt/inventoryone/scripts/create-admin.sh client-token ACME01 --import   # importa il token che il satellite usa già
```
`--import` serve per i clienti creati prima, con `collector-client` sulla VM: il satellite non va toccato
(procedura nel `README.md` di inventoryone-collector, «Passare a collector-sync»).

Installazione della VM collector: repository `inventoryone-collector`; satellite: `inventoryone-satellite`; check: `inventoryone-scripts`; tabella e utente del database: `inventoryone-database`.

## Accesso con Office 365 / Active Directory (sospeso: oggi non c'è login, solo «Abilita admin»)

L'accesso è già separato dal resto: la tabella `users` ha i campi `auth_provider` (`local`, poi `entra` o `ldap`) e `external_id`, e il ruolo resta gestito qui. Per attivarlo servono:
- **Microsoft Entra ID (Office 365):** in Azure una *registrazione app* con URI di reindirizzamento `https://inventario.lan/api/auth/oidc/callback`, più *tenant ID*, *client ID* e *client secret*. Si aggiunge il flusso OpenID Connect e gli utenti vengono creati al primo accesso con ruolo «Tecnico» e nessun cliente assegnato, quindi senza poter modificare nulla finché un amministratore non assegna loro dei clienti.
- **Active Directory locale:** indirizzo del controller di dominio, utente di servizio per la ricerca e gruppi AD da associare ai ruoli (LDAPS).

Quando vuoi, mi dai questi dati e lo aggiungo: gli utenti locali restano come accesso di emergenza.

## Sicurezza

- **Niente login, lettura libera**: chiunque raggiunga il sito vede tutti i clienti, le installazioni e i collegamenti (anche quello alle password). Va bene **solo se InventoryOne è raggiungibile dalla sola rete interna** (LAN/VPN): non pubblicarlo su Internet. I token dei satelliti non escono mai dalle API di lettura.
- Password degli amministratori con argon2, minimo 10 caratteri con maiuscole, minuscole e numero. Dopo 5 password sbagliate in «Abilita admin» quell'indirizzo aspetta 5 minuti.
- Modalità admin in cookie `HttpOnly`, `SameSite=Lax`, `Secure`; protezione CSRF su ogni modifica; «Disabilita admin», cambio password o disattivazione chiudono le sessioni aperte. Ogni modifica è controllata dal server, non solo dall'interfaccia; intestazioni di sicurezza e `frame-ancestors 'none'`.
- Registro delle modifiche: per ora spento (scelta dell'utente).
- Dall'esterno risponde solo Caddy (porte 80 e 443): il database e l'applicazione ascoltano solo sulla macchina stessa. Il servizio gira con un utente senza privilegi, che non può modificare né il sistema né il proprio codice.
- La CSP non permette script inline: tutto il codice della pagina sta in file `.js` serviti dall'applicazione.
- Componenti Python installati con `--require-hashes`: versioni e hash fissati in `requirements.txt` (vedi «Dipendenze»).
- **Limiti noti:** il limite dei tentativi di «Abilita admin» è in memoria, per questo gira un solo processo (sufficiente per un uso interno).

## Sviluppo e test

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements-dev.txt
pytest -q                                                # 35 test su SQLite
DATABASE_URL=postgresql://utente:pwd@host/db pytest -q   # gli stessi su PostgreSQL (database vuoto)
DEV_MODE=1 AUTO_CREATE_TABLES=1 SEED_DEMO=1 ADMIN_EMAIL=admin@example.com ADMIN_PASSWORD=Admin-Password-1 \
  uvicorn app.main:app --reload --port 8765                # http://localhost:8765
```

Prove dell'interfaccia (server avviato come sopra, con i dati di esempio):
```bash
node tests/e2e/e2e.js                         # Chromium con Playwright: PC, telefono, sola lettura e «Abilita admin», token
python tests/browsers/cross_browser.py firefox  # Firefox vero (Selenium Grid su :4444)
python tests/browsers/cross_browser.py webkit   # WebKit, il motore di Safari (WebKitWebDriver + Xvfb)
```
Documentazione interattiva delle API: imposta `ENABLE_DOCS=1` in `/etc/inventoryone/inventoryone.env`, riavvia il servizio e apri `/api/docs`.

### Dipendenze

| File | Cosa contiene | Si modifica? |
|---|---|---|
| `backend/requirements.in` | le librerie usate direttamente, con la versione | **sì**, qui |
| `backend/requirements-dev.in` | in più, quelle per i test (`pytest`, `httpx2`, `pip-audit`) | **sì**, qui |
| `backend/requirements.txt`, `requirements-dev.txt` | tutte le librerie, anche indirette, con versione e **hash** | no: si rigenerano |
| `backend/requirements-pip.txt` | la versione di pip con il suo hash (la installa `setup.sh`) | a mano, con l'hash di PyPI |

`setup.sh` installa con `--require-hashes`: se un file scaricato non ha l'hash scritto in `requirements.txt`
l'installazione si ferma. Dopo aver cambiato un file `.in`, rigenera i `.txt` con [uv](https://docs.astral.sh/uv/)
(`pip install uv`); i file valgono per Python 3.11 (Debian 12) e successivi:
```bash
cd backend
uv pip compile requirements.in -o requirements.txt --generate-hashes --universal --python-version 3.11
uv pip compile requirements-dev.in -c requirements.txt -o requirements-dev.txt --generate-hashes --universal --python-version 3.11
```
**Prima di un rilascio** controlla le vulnerabilità note (serve Internet; con `requirements-dev.txt` installato):
```bash
pip-audit --require-hashes --disable-pip -r requirements.txt
```
Se segnala qualcosa: aggiorna la versione nel `.in`, rigenera, lancia i test.

Nuova migrazione dopo aver cambiato `models.py`: `alembic revision --autogenerate -m "descrizione"` (dalla cartella `backend`, con `DATABASE_URL` che punta a un database aggiornato all'ultima versione).

## Struttura

```
backend/app/        applicazione (models, routers, security, seed; collector.py = rapporti degli agent; static/ = interfaccia)
backend/alembic/    migrazioni del database
backend/tests/      test automatici del server
tests/e2e/          prove dell'interfaccia con Chromium (Playwright)
tests/browsers/     prove con Firefox e WebKit (Selenium)
deploy/             servizio di sistema (systemd) e modello di configurazione di Caddy
scripts/            installazione guidata, backup, ripristino, gestione amministratori
(la VM collector, il satellite, i check e il database sono negli altri repository: inventoryone-collector, inventoryone-satellite, inventoryone-scripts, inventoryone-database)
```
