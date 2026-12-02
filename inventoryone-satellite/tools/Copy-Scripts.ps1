<#
.SYNOPSIS
    Copia dal catalogo (repository inventoryone-scripts, accanto a questo) nel satellite l'aiuto comune per gli script Python e, se richiesti, i check.

.DESCRIPTION
    Il catalogo è l'unica sorgente: nel pacchetto del satellite _lib\ e requirements.txt non si modificano, si copiano
    da qui, sia all'installazione sia a ogni aggiornamento.
    - scripts\_lib\              sempre, come copia esatta del catalogo (i file tolti dal catalogo spariscono anche qui)
    - scripts\requirements.txt   sempre; se è cambiato avvisa di rilanciare tools\Get-PortablePython.ps1
    - i check indicati con -Check (cartelle o file del catalogo), con lo stesso percorso

.PARAMETER Check
    Cartelle o file del catalogo da copiare, con il percorso relativo a scripts\ (per esempio windows, firewall\fortinet).

.PARAMETER Catalog
    Cartella scripts\ del catalogo, cioè il repository inventoryone-scripts. Predefinita: quella accanto al satellite (..\inventoryone-scripts).

.PARAMETER Target
    Cartella del satellite in cui copiare. Predefinita: questo satellite.

.EXAMPLE
    .\tools\Copy-Scripts.ps1                                    solo _lib e requirements.txt
.EXAMPLE
    .\tools\Copy-Scripts.ps1 -Check windows, firewall\fortinet
.EXAMPLE
    .\tools\Copy-Scripts.ps1 -Catalog D:\InventoryOne\inventoryone-scripts -Target 'C:\Program Files\InventoryOne-Satellite'
#>
[CmdletBinding()]
param(
    [string[]]$Check = @(),
    [string]$Catalog,
    [string]$Target
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot
if (-not $Catalog) { $Catalog = Join-Path (Split-Path $Root) 'inventoryone-scripts' }
if (-not $Target) { $Target = $Root }
$lib = Join-Path $Catalog '_lib\inventory_agent.py'
if (-not (Test-Path -LiteralPath $lib)) { throw "Catalogo non trovato: manca $lib (indica la cartella scripts\ con -Catalog)" }
$Catalog = (Resolve-Path -LiteralPath $Catalog).Path
$dest = Join-Path $Target 'scripts'
New-Item -ItemType Directory -Path $dest -Force | Out-Null

function Invoke-Copy([string]$From, [string]$To, [string[]]$Extra) {
    & robocopy.exe $From $To @Extra /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copia non riuscita: $From → $To (robocopy $LASTEXITCODE)" }
}

# aiuto comune: copia esatta
Invoke-Copy (Join-Path $Catalog '_lib') (Join-Path $dest '_lib') @('/MIR')
Write-Host "Copiato _lib\ (aiuto comune per gli script Python)"

# librerie: se cambiano, vanno installate nel Python portabile
$reqFrom = Join-Path $Catalog 'requirements.txt'
$reqTo = Join-Path $dest 'requirements.txt'
$old = if (Test-Path -LiteralPath $reqTo) { (Get-FileHash -LiteralPath $reqTo).Hash } else { '' }
Copy-Item -LiteralPath $reqFrom -Destination $reqTo -Force
if (-not $old) {
    Write-Host 'Copiato requirements.txt'
} elseif ((Get-FileHash -LiteralPath $reqTo).Hash -ne $old) {
    Write-Warning 'requirements.txt è cambiato: rilancia  .\tools\Get-PortablePython.ps1  (su un PC con Internet) per installare le librerie'
} else { Write-Host 'requirements.txt invariato' }

foreach ($c in $Check) {
    $rel = $c.Trim('\', '/') -replace '/', '\'
    if ($rel -match '(^|\\)\.\.(\\|$)' -or $rel -like '_lib*') { throw "Check non valido: $c" }
    $from = Join-Path $Catalog $rel
    if (Test-Path -LiteralPath $from -PathType Container) {
        Invoke-Copy $from (Join-Path $dest $rel) @('/E')
    } elseif (Test-Path -LiteralPath $from -PathType Leaf) {
        $to = Join-Path $dest $rel
        New-Item -ItemType Directory -Path (Split-Path $to) -Force | Out-Null
        Copy-Item -LiteralPath $from -Destination $to -Force
    } else { throw "Nel catalogo non c'è $rel" }
    Write-Host "Copiato il check $rel"
}
