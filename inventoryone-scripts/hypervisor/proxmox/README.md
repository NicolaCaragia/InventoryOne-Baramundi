# hypervisor/proxmox: Proxmox VE version and patch level

## What it does

`proxmox_version.ps1` reads the **version and patch level** of Proxmox VE from the REST API, **read only** (GET requests
only, nothing is changed on Proxmox). For every node of the cluster it reports one `hypervisor` machine to InventoryOne:

| Field | Content |
|---|---|
| `version` | Proxmox VE version with the patch number, e.g. `9.2.2` (the last number is the patch) |
| `cluster` | cluster name (empty for a standalone node) |
| `extra` | running kernel, release, build, CPU model, RAM, uptime, TLS check status, and the versions of the main packages (`pve-manager`, `proxmox-ve`, `pve-qemu-kvm`, `openssl`, ...) |

In InventoryOne the node appears in the **Proxmox** vendor card as a host installation (with its version and cluster).

The work is done by `proxmox_version.py`; `proxmox_version.ps1` is the wrapper that Baramundi runs. It calls the
satellite's portable Python and reads the API credential from the satellite's encrypted store, so **no secret is ever
written in the Baramundi job**.

## Requirements

| What | Detail |
|---|---|
| **Where it runs** | on the satellite machine, as an administrator or SYSTEM (like the Baramundi jobs on that machine) |
| **On the satellite** | the portable Python (`.\tools\Get-PortablePython.ps1`) and the folder `scripts\hypervisor\proxmox\` (the `.ps1` and `.py` files, plus `scripts\_lib`, copied with `tools\Copy-Scripts.ps1 -Check hypervisor\proxmox`) |
| **Network** | the machine running the check (normally the satellite) must reach the Proxmox node on **TCP 8006** (the API; web interface port) |
| **Proxmox account** | an **API token** whose effective permission is only `Sys.Audit` on `/` (see below) |
| **Certificate** | Proxmox uses a self-signed certificate by default: pass its SHA-256 fingerprint (`-Fingerprint`), or the CA file (`-CaFile`). With a public certificate nothing is needed |

### Why only `Sys.Audit`

`Sys.Audit` lets an account **read** the status of the nodes (version, kernel, packages). It does not allow any change,
console access, backup, or access to the guests. The role below contains nothing else.

## Creating the read-only API user on Proxmox

Do it once, on any node of the cluster (users, roles and permissions are cluster-wide).

### Option A: command line (node shell)

```bash
pveum role add InventoryOneRead --privs "Sys.Audit"
pveum user add inventory@pve --comment "InventoryOne: read only"
pveum user token add inventory@pve inventoryone --privsep 1
pveum acl modify / --tokens 'inventory@pve!inventoryone' --roles InventoryOneRead
pveum acl modify / --users inventory@pve --roles InventoryOneRead
```

The third command prints the token **`value` (the secret) only once**: copy it now. Do not paste it in chats or tickets.
If you lose it, remove the token (`pveum user token remove inventory@pve inventoryone`) and create it again.

Check:

```bash
pveum acl list
pveum role list | grep -i inventory
```

### Option B: web interface (GUI)

All steps are in **Datacenter → Permissions**.

1. **Role:** *Roles → Create*. Name `InventoryOneRead`. Privileges: tick only **`Sys.Audit`**. Click *Create*.
2. **User:** *Users → Add*. User name `inventory`, Realm *Proxmox VE authentication server* (`pve`). If the dialog asks for a
   password, set a long random one and discard it: the script uses the token, not the password. Click *Add*.
3. **API token:** *API Tokens → Add*. User `inventory@pve`, Token ID `inventoryone`, leave **Privilege Separation** ticked.
   Click *Add*. A window shows the **Token ID** (`inventory@pve!inventoryone`) and the **Secret**: copy the secret now, it is
   shown only once.
4. **Permission for the token:** *Permissions → Add → API Token Permission*. Path `/`, API Token
   `inventory@pve!inventoryone`, Role `InventoryOneRead`, Propagate ticked. *Add*.
5. **Permission for the user:** *Permissions → Add → User Permission*. Path `/`, User `inventory@pve`, Role
   `InventoryOneRead`, Propagate ticked. *Add*.

> **Both permissions (4 and 5) are needed.** With *Privilege Separation* on, the effective permissions of the token are the
> **intersection** of the token's and the user's. If you only give the role to the token, the API answers "permission
> denied" on `/nodes/<node>/status`. The user itself stays read-only: it has the same single privilege.

### Testing the token

From any machine that reaches the node (`-k` skips the certificate check: lab or quick test only):

```bash
curl -k -H "Authorization: PVEAPIToken=inventory@pve!inventoryone=<secret>" https://<node>:8006/api2/json/version
curl -k -H "Authorization: PVEAPIToken=inventory@pve!inventoryone=<secret>" https://<node>:8006/api2/json/nodes
```

Both must return JSON with `"data"`. A `401` means wrong token id or secret; a `403` or an empty node list means the
permissions of steps 4 and 5 are missing.

## Certificate fingerprint

The fingerprint of the certificate the node actually presents is the one of `pve-ssl.pem` (not the one of
`pve-root-ca.pem`, which is the cluster CA).

- **GUI:** select the node → *System → Certificates*: the *Fingerprint* column of `pve-ssl.pem`.
- **Shell:** `pvenode cert info --output-format json` and read the `fingerprint` of `pve-ssl.pem`.

If the node has a certificate from a public CA (for example Let's Encrypt) the fingerprint is not needed; with an
internal CA use `-CaFile` with the CA certificate.

## Usage

### 1. Store the credential on the satellite (once)

On the satellite, as administrator. User = the token id, password = the token secret:

```powershell
cd "C:\Program Files\InventoryOne-Satellite"
.\agent.ps1 -AddSecret proxmox-lettura
#   User:     inventory@pve!inventoryone
#   Password: <the token secret>
```

The credential is stored encrypted (DPAPI, machine scope) and can be read only on that server.

### 2. The Baramundi job

Run by a Baramundi job on the satellite machine (the one with the portable Python and the credential); nothing is needed in the satellite's `config.json`:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\Program Files\InventoryOne-Satellite\scripts\hypervisor\proxmox\proxmox_version.ps1" -PveHost 10.0.0.5 -Fingerprint AB:CD:... -SendTo http://localhost:5660/report
```

Exit code **0** = the report reached the satellite; **1** = it did not (the Baramundi job shows as failed). If Proxmox
cannot be read, the satellite still receives a report with the failed check and the reason.

Without `-SendTo` the script prints the result as JSON, which is handy for a manual test.

### 3. Optional: as a satellite check

As an alternative to a Baramundi job, the same script can be a check in the satellite's `config.json`:

```json
{ "name": "pve", "script": "hypervisor/proxmox/proxmox_version.ps1",
  "args": { "PveHost": "10.0.0.5", "Fingerprint": "AB:CD:..." } }
```

## Parameters of `proxmox_version.ps1`

| Parameter | Meaning |
|---|---|
| `-PveHost` | address of **one** node (with a cluster, all nodes are read) |
| `-Port` | API port, default 8006 |
| `-Fingerprint` | SHA-256 fingerprint of the node's certificate |
| `-CaFile` | alternatively, the certificate of the CA that signed it |
| `-Insecure` | do not verify the certificate. **Lab only**: the token goes to an unverified server (the report says `extra.tls` = "NON verificato") |
| `-Secret` | name of the credential on the satellite, default `proxmox-lettura` |
| `-SendTo` | the satellite's receiver; without it, the result is printed |

`proxmox_version.py` takes the same parameters with `--` (`--host`, `--port`, `--fingerprint`, `--ca-file`, `--insecure`)
and reads the credential from `INV_USER` / `INV_PASSWORD`; it is called by the `.ps1`, not run on its own.

## Troubleshooting

| Message | Cause |
|---|---|
| `permesso negato su /nodes/<node>/status` ("permission denied") | the role is missing on the user or on the token: do steps 4 **and** 5 |
| `credenziali rifiutate dall'API Proxmox` | wrong token id (`user@realm!tokenid`) or secret in the satellite credential: run `-AddSecret proxmox-lettura` again |
| `il certificato di ... non ha l'impronta attesa` | the node presents another certificate: check the fingerprint of `pve-ssl.pem` (or a man in the middle) |
| `certificato non accettato` | no `-Fingerprint` / `-CaFile` given for a self-signed certificate |
| `Credenziale «proxmox-lettura» non trovata` | the credential was not created on this satellite (step 1) |
| `Python portabile non trovato` | run `.\tools\Get-PortablePython.ps1` on the satellite |
| node not reachable | TCP 8006 blocked between the satellite and the node |

(The messages printed by the scripts are in Italian.)
