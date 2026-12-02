# esempi ("examples"): starting point for a new check

## What it does

`esempio.py` and `esempio.ps1` do not query anything: they only show how a check is written and what it must print
(see "The script contract" in the [catalog README](../README.md)). They return one fake firewall (`FW-ESEMPIO`).

## Requirements

None. No account, no network access.

## Usage

Copy the one in your language to the right category (for example `firewall/fortinet/fortigate.py`), replace the fake
data with a real query, and try it on a satellite with `.\agent.ps1 -Check <name>`.

| Script | Arguments |
|---|---|
| `esempio.py` | `--host` (required, only repeated in the result), `--errore` (simulates an unreachable device) |
| `esempio.ps1` | see the comments at the top of the file |
