# Satellite (macchina del cliente)

Uno per cliente: una **macchina Windows nella rete del cliente** (non serve che sia il server Baramundi). È il punto di
raccolta dei dati di quel cliente:
- **Baramundi** esegue gli script del catalogo con i suoi job, sui client (sui client c'è solo l'agent di Baramundi);
  lo script, lanciato con `-SendTo`, manda il risultato al **ricevitore** del satellite (porta 5660). Gli stessi job
  possono leggere anche firewall, iLO e hypervisor (via API, SNMP, WinRM, SSH): chi li esegue manda comunque il
  risultato qui;
- il satellite manda **tutto** alla VM collector, nella tua DMZ in cloud, in HTTPS (il webhook). È l'unica macchina,
  presso il cliente, che conosce il token del collector;
- facoltativo: il satellite può anche eseguire lui stesso qualche check (sezione più sotto), ma di norma i check li
  esegue Baramundi.

```
 AGENT1 (client Baramundi) ──HTTP :5660──┐
 AGENT2 (client Baramundi) ──HTTP :5660──┤
                                         ▼
 SATELLITE (macchina del cliente): ricevitore :5660 → in-arrivo\ → inoltro subito ──HTTPS──► collector (DMZ) ──► InventoryOne
                                  + i suoi eventuali check ──────────────────────────HTTPS──►
```

```
satellite\
├── agent.ps1               esegue i check, riceve dai client, invia al collector
├── config.example.json     da copiare come config.json
├── scripts\                _lib\, requirements.txt e i check: copiati dal repository inventoryone-scripts con tools\Copy-Scripts.ps1
├── python\                 Python portabile 3.12 con pip e requests (non è nel repository: lo crea Get-PortablePython.ps1)
├── tools\Copy-Scripts.ps1         copia dal catalogo _lib\, requirements.txt e i check scelti
├── tools\Get-PortablePython.ps1   per rifare python\ da zero
├── secrets\                credenziali cifrate (create con -AddSecret)
├── in-arrivo\              rapporti dei client non ancora inoltrati
└── logs\                   agent.log e last-report.json
```

## Installare (sulla macchina satellite)

1. **In InventoryOne** un amministratore crea il cliente (codice e nome): mostra **una volta** il token e le righe per
   `config.json`. Entro un minuto la VM collector lo accetta.
2. **Copia la cartella** sulla macchina satellite in `C:\Program Files\InventoryOne-Satellite` (già protetta da Windows:
   solo gli amministratori la modificano, e il satellite gira come SYSTEM). Da uno ZIP scaricato, sblocca i file:
   ```powershell
   Get-ChildItem 'C:\Program Files\InventoryOne-Satellite' -Recurse | Unblock-File
   ```
3. **Solo se il satellite deve eseguire qualche check lui stesso** (di norma no: i check li esegue Baramundi sui
   client; vedi «Check eseguiti dal satellite» più sotto), copia dal catalogo l'aiuto comune (`_lib\`, `requirements.txt`) e i check che servono, con lo stesso percorso.
   Il catalogo, il repository `inventoryone-scripts` (da clonare accanto al satellite), è l'unica sorgente: nel satellite questi file non si modificano. Dalla cartella del satellite:
   ```powershell
   .\tools\Copy-Scripts.ps1 -Catalog D:\InventoryOne\inventoryone-scripts -Check windows, firewall\fortinet
   ```
   Si può fare anche sul PC prima di copiare la cartella: lì il catalogo è accanto e `-Catalog` non serve. Se avvisa
   che `requirements.txt` è cambiato, rilancia `.\tools\Get-PortablePython.ps1` su un PC con Internet.
4. **`config.json`** da `config.example.json`: dice solo di quale cliente è il satellite e dove mandare i dati (campi più sotto).
5. **Token del collector**, cifrato su questa macchina:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\agent.ps1 -AddSecret tornado -Token
   ```
6. **Certificato della VM collector**: con il **nome DNS pubblico e un certificato di un'autorità pubblica** non c'è
   niente da fare, Windows lo riconosce da solo. Solo in laboratorio (certificato self-signed): sulla VM
   `sudo grep TLS_FINGERPRINT /etc/inventoryone-collector/collector.conf`, poi copia il certificato sulla macchina satellite
   (la cartella `tls/` è riservata a Caddy: `install.sh` ne lascia una copia pubblica leggibile):
   ```powershell
   scp UTENTE@IP-COLLECTOR:/etc/inventoryone-collector/collector-public.crt .\collector.crt
   ```
   controlla che l'impronta sia la stessa e importalo (da PowerShell **come amministratore**):
   ```powershell
   $c = New-Object Security.Cryptography.X509Certificates.X509Certificate2 .\collector.crt
   [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($c.RawData)) -replace '-'
   Import-Certificate -FilePath .\collector.crt -CertStoreLocation Cert:\LocalMachine\Root
   ```
7. **Prova:** dopo il ricevitore (punto 9) e un job Baramundi su un client, in `logs\agent.log` deve comparire
   «Inoltrato al collector» e «risposta 200». Senza client, per provare il collegamento col collector puoi mettere nel
   `config.json` un check (vedi «Check eseguiti dal satellite») e lanciare `.\agent.ps1 -DryRun`, poi `.\agent.ps1`.
   La macchina satellite deve poter uscire su Internet verso la VM collector sulla porta 443 (proxy: `send.proxy`).
8. **Ogni giorno, come SYSTEM** (dopo i job Baramundi, per esempio alle 03:00): rimanda i rapporti rimasti in
   `in-arrivo\` (collector non raggiungibile) ed esegue gli eventuali check del `config.json`:
   ```powershell
   Register-ScheduledTask -TaskName 'InventoryOne Satellite giro' -User 'NT AUTHORITY\SYSTEM' -RunLevel Highest `
     -Action (New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Program Files\InventoryOne-Satellite\agent.ps1"') `
     -Trigger (New-ScheduledTaskTrigger -Daily -At 03:00)
   ```
9. **Ricevitore dei client** (per i job Baramundi), una volta, come amministratore:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\agent.ps1 -SetupListener
   ```
   Apre la porta 5660 solo dalla rete locale (regola firewall «InventoryOne satellite») e crea l'attività
   «InventoryOne Satellite», che avvia il ricevitore come SYSTEM all'avvio e lo riavvia se si ferma.
   «Rete locale» è la sottorete di questa macchina: se i client gestiti da Baramundi stanno in altre reti, allargala, per
   esempio:
   ```powershell
   Set-NetFirewallRule -DisplayName 'InventoryOne satellite' -RemoteAddress 10.10.0.0/16, 192.168.50.0/24
   ```
10. **Job Baramundi per i client:** lo script e il comando sono descritti in `inventoryone-scripts\README.md` («Su un client,
    da un job Baramundi»).

**Aggiornare:** si sostituiscono i file lasciando i propri dati:
`robocopy <cartella nuova> "C:\Program Files\InventoryOne-Satellite" /E /XF config.json agent-id /XD secrets logs in-arrivo`,
poi `.\tools\Copy-Scripts.ps1 -Catalog <catalogo nuovo>` (aggiorna `_lib\` e `requirements.txt`; con `-Check` anche i
check).

## config.json

| Campo | Significato |
|---|---|
| `client.code` | codice cliente di InventoryOne (3-12 lettere o numeri). Il cliente vero lo decide il token: se questo codice è diverso, il rapporto va comunque al cliente del token e il collector lo segnala |
| `send.url` | webhook del cliente sulla VM collector: `https://<VM collector>/event/inv-CODICE` |
| `send.secret` | nome della credenziale con il token (di solito `tornado`) |
| `send.proxy` | proxy per raggiungere la VM collector (facoltativo) |
| `satellite.port` | porta del ricevitore dei client (5660); senza questa sezione il ricevitore non c'è |
| `checks` | **facoltativo**: check che il satellite esegue lui stesso (sotto). Di norma non c'è: i check li esegue Baramundi |

Nel `config.json` non ci sono mai password: solo il **nome** della credenziale. JSON non ammette commenti: usa `note`.

### Check eseguiti dal satellite (facoltativo)

Per far eseguire al satellite stesso un check (per esempio questa macchina, o un firewall raggiungibile da qui) si
aggiunge `checks` al `config.json`, e si copiano gli script (punto 3):

```json
"defaults": { "timeout": 120 },
"checks": [
  { "name": "windows-locale", "script": "windows/windows_version.ps1" },
  { "name": "fw01", "script": "firewall/fortinet/fortigate.py", "args": { "host": "10.0.0.254", "port": 443 }, "secret": "fw01-api", "timeout": 60 }
]
```

| Campo | Significato |
|---|---|
| `defaults.timeout` | secondi dopo cui un check viene fermato (predefinito 120) |
| `checks[].name` | nome del check, unico |
| `checks[].script` | percorso dentro `scripts\` (`.ps1` o `.py`) |
| `checks[].args` | argomenti per lo script (`--chiave valore` per Python, `-Chiave valore` per PowerShell) |
| `checks[].secret` | credenziale da passare allo script (facoltativa) |
| `checks[].timeout`, `enabled`, `note` | tempo massimo, `false` per spegnere il check, testo libero |

## Credenziali

```powershell
.\agent.ps1 -AddSecret fw01-api            # chiede utente e password
.\agent.ps1 -AddSecret tornado -Token      # chiede un token
.\agent.ps1 -ListSecrets                   # elenca i nomi
.\agent.ps1 -RemoveSecret fw01-api
```
Cifrate con DPAPI a livello di macchina: si decifrano solo su questa macchina (anche dall'attività pianificata come
SYSTEM); `secrets\` è accessibile solo a SYSTEM e Amministratori. Copiare la cartella su un'altra macchina non porta
credenziali utilizzabili. Gli script le ricevono in variabili d'ambiente, mai sulla riga di comando.

## Comandi

```powershell
.\agent.ps1                 # esegue tutti i check, invia, e recupera i rapporti dei client rimasti indietro
.\agent.ps1 -DryRun         # esegue tutti i check e mostra il rapporto, senza inviare
.\agent.ps1 -Check fw01     # esegue un solo check e dice se rispetta il contratto
.\agent.ps1 -Listen         # ricevitore dei client (di solito lo avvia l'attività pianificata)
.\agent.ps1 -SetupListener  # apre la porta nel firewall e crea l'attività che avvia il ricevitore
```

## Il ricevitore dei client

- accetta solo `POST /report`, al massimo 1 MB, con un rapporto nel formato del contratto (nome dell'host valido,
  macchine con kind, vendor e name); il resto riceve 400, 404, 405 o 413;
- salva il rapporto in `in-arrivo\` con ora e IP di provenienza e lo **inoltra subito** al collector;
- se il collector non risponde, il rapporto resta in `in-arrivo\` e parte al giro successivo del satellite.

Nel rapporto inoltrato l'host è quello del client (in InventoryOne la macchina risulta letta da lui), con
`agent.via` = il satellite, ora di ricezione e IP; i check si chiamano «VM-APP01: windows-locale». Il cliente è quello
del satellite.

Tra client e satellite **non c'è autenticazione né cifratura**, per scelta: un token andrebbe inserito sul satellite e
in ogni job Baramundi, troppi passaggi per il tecnico (revisione A1, rischio accettato). Sono
i job di Baramundi a decidere quali macchine mandano i rapporti; chi è nella rete locale e lancia uno script a mano
può però mandare dati inventati, che vengono comunque controllati nel formato. Per restringere il rischio:
- limita la regola firewall «InventoryOne satellite» alle sole reti dei client gestiti da Baramundi
  (`Set-NetFirewallRule ... -RemoteAddress`, vedi l'installazione, punto 9);
- ogni rapporto inoltrato porta l'IP di provenienza (`agent.via.from_ip`): un dato sospetto si riconduce alla macchina
  che lo ha mandato.

## Il rapporto

Il satellite unisce i risultati di tutti i check (anche quelli falliti) e manda alla VM collector
`{"day": "AAAA-MM-GG", "client": "<codice>", "report": "<JSON>"}`, dove il rapporto è:
```json
{
  "schema": 1,
  "agent": { "id": "…guid stabile…", "version": "0.2.0", "host": "SRV-MGMT01" },
  "client": { "code": "ACME01" },
  "started": "2026-11-27T08:00:00Z", "finished": "2026-11-27T08:00:40Z",
  "machines": [ { "kind": "firewall", "vendor": "Fortinet", "name": "FW-01", "check": "fw01", "...": "..." } ],
  "checks":   [ { "name": "fw01", "script": "firewall/fortinet/fortigate.py", "ok": true, "ms": 812, "machines": 2, "error": "" } ]
}
```
L'ultimo resta in `logs\last-report.json`. Il contratto degli script è in `inventoryone-scripts\README.md`.

## Python portabile

`python\` **non è nel repository** (circa 30 MB di binari): lo crea `tools\Get-PortablePython.ps1` su un PC con Internet, poi si copia sulla macchina satellite insieme al resto. È Python 3.12.10 «embeddable» ufficiale (64 bit), con pip e le librerie di `scripts\requirements.txt`,
circa 30 MB. `tools\Get-PortablePython.ps1` controlla lo **SHA-256** di tutto ciò che scarica (Python da python.org,
pip da PyPI) e installa le librerie con `--require-hashes`: se un file non coincide si ferma e non tocca il Python
esistente.

Per aggiungere o aggiornare una libreria: scrivila in `requirements.in` del **catalogo** (`inventoryone-scripts`), rigenera
`requirements.txt` (vedi `inventoryone-scripts\README.md`, «Librerie Python») e, su un PC con Internet, rilancia
`.\tools\Get-PortablePython.ps1`. Per rifare `python\` da zero: `.\tools\Get-PortablePython.ps1 -Force`; per una
versione di Python diversa: `-Version 3.12.x -Sha256 <hash>` (lo SHA-256 della voce «pythonembed» in
`https://www.python.org/ftp/python/index-windows.json`).
