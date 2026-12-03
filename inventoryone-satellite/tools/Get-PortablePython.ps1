<#
.SYNOPSIS
    Prepara il Python portabile dentro la cartella del satellite (python\): niente da installare sulla macchina satellite.

.DESCRIPTION
    - scarica da python.org la distribuzione «embeddable» ufficiale (zip, circa 10 MB), ne controlla lo SHA-256 e la
      estrae in python\
    - abilita i pacchetti aggiuntivi e aggiunge scripts\_lib al percorso di ricerca (per «import inventory_agent»)
    - installa pip dalla sua wheel ufficiale (PyPI), anche questa controllata con lo SHA-256
    - copia dal catalogo (repository inventoryone-scripts) _lib\ e requirements.txt con tools\Copy-Scripts.ps1
    - installa le librerie di scripts\requirements.txt con --require-hashes: ogni file scaricato deve avere l'hash
      scritto in requirements.txt, altrimenti l'installazione si ferma

    Si lancia una volta, su un PC con Internet; poi la cartella del satellite si copia così com'è sulla macchina satellite
    (che quindi non ha bisogno di Internet per Python). Rilanciarlo aggiorna le librerie.

    Gli hash vengono da fonti ufficiali: per Python l'indice di python.org usato dal Python install manager
    (https://www.python.org/ftp/python/index-windows.json, voce «pythonembed-<versione>-64»), per pip l'API di PyPI
    (https://pypi.org/pypi/pip/<versione>/json). Per una versione di Python che non è in tabella serve -Sha256.

.EXAMPLE
    .\tools\Get-PortablePython.ps1
.EXAMPLE
    .\tools\Get-PortablePython.ps1 -Force                                       riscarica da zero
.EXAMPLE
    .\tools\Get-PortablePython.ps1 -Version 3.12.11 -Sha256 <hash da python.org> -Force
#>
[CmdletBinding()]
param(
    [ValidatePattern('^3\.\d+\.\d+$')][string]$Version = '3.12.10',
    [ValidatePattern('^[0-9a-fA-F]{64}$')][string]$Sha256,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot
$Py = Join-Path $Root 'python'
$Exe = Join-Path $Py 'python.exe'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

# SHA-256 dello zip embeddable amd64 (python-<versione>-embeddable-amd64.zip) pubblicati da python.org
$PythonHashes = @{
    '3.12.10' = '156c7eea90d58cd7e91a23f28a0056616b13e9f4cf4901b7b99b837b7848c6da'
}
# pip: versione fissata, wheel e SHA-256 come li pubblica PyPI
$PipVersion = '26.3'
$PipUrl = 'https://files.pythonhosted.org/packages/07/25/ee8c38ae72d66b844ce8eb9711ba905dba21ca1a8a0c960057c41cd23337/pip-26.3-py3-none-any.whl'
$PipSha256 = 'f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13'

function Get-Verified([string]$Url, [string]$Expected, [string]$Dir) {
    # scarica in una cartella temporanea e controlla l'hash: se non coincide il file si cancella e ci si ferma
    $file = Join-Path $Dir ([IO.Path]::GetFileName(([Uri]$Url).AbsolutePath))
    Write-Host "Scarico $Url"
    Invoke-WebRequest -Uri $Url -OutFile $file -UseBasicParsing
    $got = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($got -ne $Expected.ToUpperInvariant()) {
        Remove-Item -LiteralPath $file -Force
        throw "SHA-256 non corrispondente per $([IO.Path]::GetFileName($file)): atteso $($Expected.ToLowerInvariant()), ricevuto $($got.ToLowerInvariant()). File cancellato: non lo uso."
    }
    Write-Host "  SHA-256 verificato"
    $file
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("inv-python-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    if ($Force -or -not (Test-Path $Exe)) {
        $expected = if ($Sha256) { $Sha256 } else { $PythonHashes[$Version] }
        if (-not $expected) {
            throw "Per Python $Version non conosco lo SHA-256: passalo con -Sha256 (voce «pythonembed» di https://www.python.org/ftp/python/index-windows.json)"
        }
        # prima si scarica e si verifica, solo dopo si toglie il Python vecchio: un download sbagliato non lascia senza Python
        $zip = Get-Verified "https://www.python.org/ftp/python/$Version/python-$Version-embeddable-amd64.zip" $expected $tmp
        if (Test-Path $Py) { Remove-Item $Py -Recurse -Force }
        Expand-Archive -Path $zip -DestinationPath $Py -Force
        Remove-Item -LiteralPath (Join-Path $Py '__install__.json') -ErrorAction SilentlyContinue   # serve solo al Python install manager

        # file ._pth: decide dove Python cerca i moduli. Si abilita «import site» (per pip e le librerie) e si aggiunge scripts\_lib
        $pth = Get-ChildItem -Path $Py -Filter 'python*._pth' | Select-Object -First 1
        $lines = Get-Content $pth.FullName | ForEach-Object { if ($_ -match '^#\s*import site') { 'import site' } else { $_ } }
        $lines += '..\scripts\_lib'
        Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII
        Write-Host "Python $Version estratto in $Py"
    }

    # pip: se manca o è di un'altra versione, si installa dalla wheel verificata. Una wheel è già nella forma di
    # site-packages: basta estrarla lì (niente get-pip.py, che non ha versioni né hash pubblicati)
    # (stampa una riga vuota se pip manca: niente errori su stderr, che in PowerShell 5.1 fermerebbero lo script)
    $have = & $Exe -c "import importlib.metadata as m; v = [d.version for d in m.distributions() if (d.metadata['Name'] or '').lower() == 'pip']; print(v[0] if v else '')"
    if ("$have".Trim() -ne $PipVersion) {
        $whl = Get-Verified $PipUrl $PipSha256 $tmp
        $site = Join-Path $Py 'Lib\site-packages'
        New-Item -ItemType Directory -Path $site -Force | Out-Null
        Get-ChildItem -Path $site -Directory | Where-Object { $_.Name -eq 'pip' -or $_.Name -like 'pip-*.dist-info' } | Remove-Item -Recurse -Force
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($whl, $site)
        & $Exe -m pip --version | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Installazione di pip non riuscita' }
    }

    # _lib\ e requirements.txt vengono dal catalogo (repository inventoryone-scripts), l'unica sorgente: si copiano prima di installare
    if (Test-Path (Join-Path (Split-Path $Root) 'inventoryone-scripts\_lib\inventory_agent.py')) {
        & (Join-Path $PSScriptRoot 'Copy-Scripts.ps1') 3>$null
    } elseif (-not (Test-Path (Join-Path $Root 'scripts\_lib\inventory_agent.py'))) {
        throw 'Manca scripts\_lib: lancia prima  .\tools\Copy-Scripts.ps1 -Catalog <cartella scripts del catalogo>'
    }
    $req = Join-Path $Root 'scripts\requirements.txt'
    if (Test-Path $req) {
        Write-Host 'Installo le librerie di scripts\requirements.txt (con controllo degli hash)'
        # --require-hashes: ogni pacchetto deve avere il suo hash in requirements.txt; --only-binary: niente compilazioni
        & $Exe -m pip install --disable-pip-version-check --no-warn-script-location -q --require-hashes --only-binary ':all:' -r $req | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Installazione delle librerie non riuscita' }
    }
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
# i lanciatori in python\Scripts (pip.exe...) contengono il percorso assoluto di questa cartella: non funzionerebbero
# dopo averla copiata su un altro server. Si tolgono; pip si usa con  python\python.exe -m pip
Remove-Item (Join-Path $Py 'Scripts') -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem $Py -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
& $Exe -c "import sys, inventory_agent; print('Pronto: Python', sys.version.split()[0])"
