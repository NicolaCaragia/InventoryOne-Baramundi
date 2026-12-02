# Check catalog

This repository holds **all** the check scripts, grouped by category. They do not run from here; they are used in two ways:

- **On the clients**, from a **Baramundi job**: the script is placed in the Baramundi script folder and the Baramundi
  agent runs it on the machine with `-SendTo`; the result goes to the satellite's receiver. Nothing stays on the client.
- **On the satellite** (the Baramundi server), as a check in its `config.json`, or as a Baramundi job that runs on the
  Baramundi server itself (for example the Proxmox check, which needs an API credential). The script is **copied** into
  the satellite's `scripts\` folder, keeping the same path (`"script": "firewall/fortinet/fortigate.py"`), with the
  satellite's `tools\Copy-Scripts.ps1`.

```
scripts\
├── windows\                    windows_version.ps1: Windows version with patch level (local, via WinRM, or from a Baramundi job)
├── hypervisor\
│   ├── proxmox\                proxmox_version.ps1 / .py: Proxmox VE version and patch level (REST API, read only)
│   ├── vmware\                 (to do)
│   └── hyperv\                 (to do)
├── linux\                      (to do)
├── firewall\
│   ├── paloalto\               (to do)
│   └── fortinet\               (to do)
├── esempi\                     "examples": esempio.ps1 and esempio.py, a starting point for writing a check
├── _lib\inventory_agent.py     shared helper for the Python scripts (the satellite copies it from here: this is the only source)
└── requirements.txt            Python libraries used by the scripts (copied to the satellite with _lib and installed in its Python)
```

Every check folder has its own `README.md`: what the script does, what it needs (accounts, API users, permissions, with
the steps to create them, also in the GUI), and its parameters.

## Where a check can run

| Script type | on the clients (Baramundi job) | on the satellite |
|---|---|---|
| `.ps1` (PowerShell) | yes, if it has the `-SendTo` mode | yes |
| `.py` (Python) | no: clients have no Python | yes: portable Python included in the satellite |

## On a client, from a Baramundi job

One command in the job, run by the Baramundi agent as the local system account:

```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<Baramundi script folder>\windows\windows_version.ps1" -SendTo http://BARAMUNDI-SRV:5660/report
```

- the script reads the machine and sends the report to the satellite's receiver (which adds the customer code and name
  and forwards it to the collector);
- exit code **0** = delivered to the satellite, **1** = not delivered: the Baramundi job shows as succeeded or failed;
  the reason is in the job output;
- if the reading fails, the satellite still receives a report with the failed check, so the error is also visible on the
  collector side;
- the machine identifier is the Windows `MachineGuid`.

Requirements: the receiver running on the Baramundi server (README of `inventoryone-satellite`, `-SetupListener`) and
port 5660 reachable from the clients. Schedule and targets are decided by the Baramundi job (for example every day at 02:30).

**Rule for future scripts meant for the clients:** a single, self-contained `.ps1` file (no libraries next to it), with
the same `-SendTo` mode as `windows_version.ps1`.

## Copying a check to the satellite

Example: the satellite of customer ACME must read the FortiGates and the server itself.

```powershell
cd 'C:\Program Files\InventoryOne-Satellite'                 # the installed satellite
.\tools\Copy-Scripts.ps1 -Catalog C:\InventoryOne\inventoryone-scripts -Check firewall\fortinet, windows
```

It always copies `_lib\` and `requirements.txt` too (if the latter changed, it warns you to run
`tools\Get-PortablePython.ps1` again). Then, in the satellite's `config.json`:

```json
{ "name": "fw01",           "script": "firewall/fortinet/fortigate.py", "args": { "host": "10.0.0.254" }, "secret": "fw01-api" },
{ "name": "windows-locale", "script": "windows/windows_version.ps1" }
```

To update a check, run `Copy-Scripts.ps1` again with the same `-Check`.

## Available checks

| Script | What it reads | Arguments |
|---|---|---|
| `windows/windows_version.ps1` | Windows version with patch level (e.g. `10.0.26100.4349`), release (`24H2`), model, serial number, whether it is a VM, last boot. `kind`: `server` or `workstation`. Guide: [windows/README.md](windows/README.md) | `ComputerName` (optional): another computer via WinRM; without it, this one. Optional credential (`INV_USER`/`INV_PASSWORD`); without it, the account the script runs as. `SendTo`: address of the satellite's receiver (Baramundi job) |
| `hypervisor/proxmox/proxmox_version.ps1` | Proxmox VE version and patch level (e.g. `9.2.2`), kernel and main packages, for every node of the cluster. Read-only API token with only `Sys.Audit`. Runs on the satellite server (portable Python). Guide: [hypervisor/proxmox/README.md](hypervisor/proxmox/README.md) | `PveHost`, `Port`, `Fingerprint` / `CaFile` / `Insecure` (lab only), `Secret` (credential on the satellite, default `proxmox-lettura`), `SendTo` |
| `esempi/esempio.ps1`, `esempi/esempio.py` | examples only | |

## The script contract

Every script, Python or PowerShell, must behave like this:

| | |
|---|---|
| **Arguments** | those of `args` in `config.json`: `--key value` (Python) or `-Key value` (PowerShell); `true` = the option alone |
| **Credentials** | in the environment variables `INV_USER`, `INV_PASSWORD`, `INV_TOKEN`, never on the command line |
| **Other variables** | `INV_CLIENT` (customer code), `INV_CLIENT_NAME` (customer name), `INV_CHECK` (check name) |
| **Result** | one JSON document on stdout: `{"machines": [ ... ]}`; exit code **0** |
| **Error** | exit code **other than 0**, message on stderr (the last line ends up in the report) |
| **Time** | if it exceeds the timeout, the agent stops it (with all child processes) and records the error |
| **Encoding** | stdout and stderr in UTF-8. In PowerShell scripts, at the top: `[Console]::OutputEncoding = [Text.Encoding]::UTF8` |

One machine:

```json
{ "kind": "firewall", "vendor": "Fortinet", "name": "FW-01", "model": "FortiGate 200F",
  "serial": "FG200FT922900001", "version": "7.4.5", "cluster": "FW-HA", "runs_on": "", "extra": { } }
```

- `kind`: `firewall`, `hypervisor`, `server`, `workstation` (PC), `host`, `switch`, `storage`, `appliance`
- `kind`, `vendor` and `name` are required; the rest if the script knows it
- `serial` is what identifies the machine in InventoryOne: set it when you have it
- `extra`: free additional data (InventoryOne keeps it)

In Python the shared helper `_lib\inventory_agent.py` follows the contract by itself:

```python
from inventory_agent import CheckError, credentials, machine, parser, run

def check(a):
    cred = credentials()
    ...                                    # query a.host
    if no_answer:
        raise CheckError(f"{a.host}: timeout")
    return [machine(kind="firewall", vendor="Fortinet", name="FW-01", version="7.4.5", serial="FG...")]

p = parser("FortiGate status")
p.add_argument("--host", required=True)
run(check, p)
```

### Python libraries

The libraries the scripts may use (today `requests`) are listed, with their version, in `requirements.in`.
`requirements.txt` is **regenerated** from it, with all dependencies and their hashes, for the satellite's portable
Python (3.12, Windows 64 bit); `tools\Get-PortablePython.ps1` installs them with `--require-hashes`:

```bash
uv pip compile requirements.in -o requirements.txt --generate-hashes --python-version 3.12 --python-platform x86_64-pc-windows-msvc
```

Before a release: `pip-audit --require-hashes --disable-pip -r requirements.txt` (see the InventoryOne README,
"Dependencies"). Then `Copy-Scripts.ps1` copies the new `requirements.txt` into the satellite and warns you to run
`Get-PortablePython.ps1` again.

**Scripts taken from other repositories** (for example Nagios/Icinga plugins that print `OK - FortiOS v7.4.5`) are not
modified: write a small script that runs them and converts their output to the JSON.

## Writing a new check

1. Copy `esempi\esempio.py` (or `.ps1`) into the right category, for example `firewall\fortinet\fortigate.py`.
2. Try it on a satellite: copy it there, add it to `config.json` and run `.\agent.ps1 -Check <name>`: it shows the
   output and tells you whether it follows the contract.
3. Add it to the "Available checks" table above, and give its folder a `README.md` with the same sections as the
   existing ones: **What it does**, **Requirements** (accounts, API users, permissions, with the steps to create them,
   also in the GUI), **Usage**, **Parameters**.
