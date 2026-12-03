# windows: Windows version and patch level

## What it does

`windows_version.ps1` reads, **read only**, the Windows version of a machine with its patch level, and reports it to
InventoryOne as one machine:

| Field | Content |
|---|---|
| `kind` | `server` (Windows Server, domain controller) or `workstation` (PC) |
| `version` | the full build with the patch level, e.g. `10.0.26100.4349` (Windows Server 2025, the last number is the cumulative-update level, "UBR") |
| `model`, `serial` | manufacturer, model and BIOS serial number |
| `extra` | OS name, release (`24H2`), build, patch, architecture, whether it is a VM, domain, last boot, install date |

In InventoryOne a **Windows Server** also becomes an installation in the **Windows Server** vendor card, with a version
like `2025 · 24H2 · 26100.3775`. A PC (`workstation`) is kept only in the machine list.

## Two ways to use it (same file)

1. **From a Baramundi job on the client** (the normal way): the Baramundi agent runs the script on the machine, which
   reads itself and sends the report to the satellite's receiver:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<Baramundi script folder>\windows\windows_version.ps1" -SendTo http://BARAMUNDI-SRV:5660/report
   ```

   Exit code **0** = the report reached the satellite, **1** = it did not (the Baramundi job fails). If the reading
   fails, the satellite still receives a report with the failed check and the reason.

2. **As a satellite check** (the satellite reads this server, or another one via WinRM): in the satellite's
   `config.json`:

   ```json
   { "name": "windows-locale", "script": "windows/windows_version.ps1" }
   { "name": "srv-dc01", "script": "windows/windows_version.ps1", "args": { "ComputerName": "srv-dc01.acme.local" }, "secret": "winrm-read" }
   ```

## Parameters

| Parameter | Meaning |
|---|---|
| `-ComputerName` | computer to query through WinRM (CIM). Empty = this computer |
| `-SendTo` | address of the satellite's receiver (`http://<satellite machine>:5660/report`). Without it the script prints `{"machines": [...]}` |

Credentials (optional, only with `-ComputerName`): `INV_USER` / `INV_PASSWORD`, passed by the satellite from the check's
`secret`. Without them the script uses the account it runs as.

## Requirements

### On the client, from a Baramundi job (no account to create)

Nothing: the script runs locally as the Baramundi agent's account (local system) and reads local WMI/registry data. The
client must reach the satellite on **TCP 5660**, and the receiver must be running on the satellite
(`agent.ps1 -SetupListener`, see the satellite README).

### Remotely through WinRM (`-ComputerName`)

The target machine needs:

- **WinRM enabled** (TCP 5985, or 5986 for HTTPS), reachable from the satellite;
- an **account** that can connect and read WMI. The simplest is a member of the local **Administrators** of the target;
  the least-privilege alternative is below.

Enable WinRM:

- *Command line* (on the target, as administrator): `Enable-PSRemoting -Force` (or `winrm quickconfig`);
- *GUI / domain:* Group Policy Management Console → *Computer Configuration → Policies → Administrative Templates →
  Windows Components → Windows Remote Management (WinRM) → WinRM Service → Allow remote server management through
  WinRM*, and allow TCP 5985 in Windows Firewall.

Create the read-only account:

1. **Create the user**: *Active Directory Users and Computers* (domain) or *Computer Management → Local Users and
   Groups → Users → New User* (local). A service account such as `svc-inventory`, with a long random password, "password never expires".
2. **Allow remote management**: add it to the local group **Remote Management Users** on the target
   (*Computer Management → Local Users and Groups → Groups → Remote Management Users → Add*, or
   `Add-LocalGroupMember -Group 'Remote Management Users' -Member 'svc-inventory'`).
3. **Allow reading WMI**: run `wmimgmt.msc` → right-click *WMI Control (Local)* → *Properties → Security*. Select the
   namespaces **`Root\CIMV2`** and **`Root\default`** → *Security* → add the user with **Enable Account**, **Remote
   Enable** and **Execute Methods** (the registry provider in `Root\default` is used to read the patch level).
4. Store it on the satellite: `.\agent.ps1 -AddSecret winrm-read` (user and password), and reference it with
   `"secret": "winrm-read"` in the check.

> The least-privilege setup of step 2 and 3 has not been tested yet with a non-administrator account; a local
> administrator account is known to work. If the non-admin account gets "access denied", add it to the target's local
> Administrators.

## Troubleshooting

| Message | Cause |
|---|---|
| `WinRM non raggiungibile o accesso negato` | WinRM disabled or blocked by the firewall, or wrong account/permissions |
| `Invio al satellite non riuscito` | the satellite's receiver is not running, port 5660 is blocked, or the address in `-SendTo` is wrong |

(The messages printed by the scripts are in Italian.)
