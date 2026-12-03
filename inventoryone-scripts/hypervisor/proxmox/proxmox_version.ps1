<#
    Check: versione di Proxmox VE e livello di patch, in sola lettura (API REST), per ogni nodo del cluster.

    Va lanciato da un job Baramundi sulla macchina satellite, dove ci sono il Python portabile e la credenziale. Lo script
    richiama proxmox_version.py (stessa cartella) con il Python del satellite; non c'è niente da installare altrove.

    Due modi d'uso, stesso file (come windows_version.ps1):

    1. Dal satellite (check nel suo config.json) - contratto degli script:
         proxmox_version.ps1 -PveHost 10.0.0.5 -Fingerprint AB:CD:...
       su stdout {"machines": [ ... ]}, codice di uscita 0 (errore: messaggio su stderr, codice 2).

    2. Da un job Baramundi sulla macchina satellite:
         powershell.exe -NoProfile -ExecutionPolicy Bypass -File proxmox_version.ps1 -PveHost 10.0.0.5 -Fingerprint AB:CD:... -SendTo http://localhost:5660/report
       legge i nodi e manda il rapporto al ricevitore del satellite. Codice di uscita 0 = rapporto arrivato,
       1 = non arrivato (il job Baramundi risulta fallito). Se la lettura fallisce, il satellite riceve comunque un
       rapporto con il check fallito e il motivo.

    -PveHost        indirizzo di un nodo Proxmox (con un cluster basta uno)
    -Port           porta dell'API (predefinita 8006)
    -Fingerprint    impronta SHA-256 del certificato del nodo (certificato self-signed di Proxmox)
    -CaFile         in alternativa, certificato dell'autorità che lo ha firmato
    -Insecure       non controlla il certificato: SOLO laboratorio (nel rapporto: extra.tls = NON verificato)
    -Secret         nome della credenziale sul satellite (predefinito: proxmox-lettura). Si crea una volta con
                    agent.ps1 -AddSecret proxmox-lettura: utente = utente@realm!nometoken, password = secret del token
    -SendTo         indirizzo del ricevitore del satellite (http://localhost:5660/report)
#>
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9._-]+$')][string]$PveHost,
    [ValidateRange(1, 65535)][int]$Port = 8006,
    [string]$Fingerprint = '',
    [string]$CaFile = '',
    [switch]$Insecure,
    [ValidatePattern('^[A-Za-z0-9._-]{1,64}$')][string]$Secret = 'proxmox-lettura',
    [string]$SendTo = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ScriptVersion = '1.0.0'
$CheckName = "proxmox-$PveHost"
$ScriptRel = 'hypervisor/proxmox/proxmox_version.ps1'

# cartella del satellite: questo file sta in <satellite>\scripts\hypervisor\proxmox\
$Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$PyExe = Join-Path $Root 'python\python.exe'
$PyScript = Join-Path $PSScriptRoot 'proxmox_version.py'

function Get-Credential-Satellite([string]$Name) {
    $file = Join-Path $Root "secrets\$Name.secret"
    if (-not (Test-Path $file)) { throw "Credenziale «$Name» non trovata sul satellite: aggiungila con  .\agent.ps1 -AddSecret $Name" }
    Add-Type -AssemblyName System.Security
    try {
        $bytes = [Security.Cryptography.ProtectedData]::Unprotect([Convert]::FromBase64String((Get-Content $file -Raw).Trim()), $null, 'LocalMachine')
    } catch { throw "Credenziale «$Name» non leggibile: lo script va lanciato sulla macchina satellite, come amministratore o SYSTEM" }
    [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
}

function ConvertTo-Arg([string]$a) {
    if ($a -ne '' -and $a -notmatch '[\s"]') { return $a }
    '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function Get-ProxmoxMachines {
    if (-not (Test-Path $PyExe)) { throw "Python portabile non trovato ($PyExe): lancia .\tools\Get-PortablePython.ps1 sul satellite" }
    if (-not (Test-Path $PyScript)) { throw "Manca proxmox_version.py accanto a questo script" }
    $cred = Get-Credential-Satellite $Secret
    if (-not $cred.user -or -not $cred.password) { throw "La credenziale «$Secret» deve avere utente (utente@realm!nometoken) e password (secret del token)" }

    $a = @($PyScript, '--host', $PveHost, '--port', [string]$Port)
    if ($Insecure) { $a += '--insecure' } elseif ($Fingerprint) { $a += '--fingerprint', $Fingerprint } elseif ($CaFile) { $a += '--ca-file', $CaFile }

    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $PyExe
    $psi.Arguments = ($a | ForEach-Object { ConvertTo-Arg $_ }) -join ' '
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
    $psi.CreateNoWindow = $true
    # la credenziale passa solo nell'ambiente del processo figlio, mai sulla riga di comando
    foreach ($k in 'INV_USER', 'INV_PASSWORD', 'INV_TOKEN') { $psi.EnvironmentVariables.Remove($k) }
    $psi.EnvironmentVariables['INV_USER'] = [string]$cred.user
    $psi.EnvironmentVariables['INV_PASSWORD'] = [string]$cred.password
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $p = [Diagnostics.Process]::Start($psi)
    $out = $p.StandardOutput.ReadToEndAsync()
    $err = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit(120000)) { try { $p.Kill() } catch { }; throw "Proxmox: nessuna risposta entro 120 secondi" }
    $stdout = $out.Result; $stderr = $err.Result.Trim()
    if ($p.ExitCode -ne 0) { throw $(if ($stderr) { ($stderr -split "`n")[-1].Trim() } else { "proxmox_version.py è uscito con codice $($p.ExitCode)" }) }
    $obj = $stdout | ConvertFrom-Json
    @($obj.machines)
}

function Send-ToSatellite([string]$Url, $Report) {
    $body = [Text.Encoding]::UTF8.GetBytes(($Report | ConvertTo-Json -Depth 10 -Compress))
    foreach ($wait in 0, 10, 30) {
        Start-Sleep -Seconds $wait
        try {
            $r = Invoke-WebRequest -Uri $Url -Method Post -ContentType 'application/json; charset=utf-8' -Body $body -UseBasicParsing -TimeoutSec 30
            [Console]::Out.WriteLine("Rapporto inviato al satellite ($($body.Length) byte): risposta $($r.StatusCode)")
            return $true
        } catch {
            $code = $null
            if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
            [Console]::Error.WriteLine("Invio al satellite non riuscito ($code): $($_.Exception.Message)")
            if ($code -in 400, 404, 405, 413) { return $false }
        }
    }
    return $false
}

$started = (Get-Date).ToUniversalTime().ToString('o')
$sw = [Diagnostics.Stopwatch]::StartNew()
$machines = @()
$problem = ''
try { $machines = @(Get-ProxmoxMachines) } catch { $problem = $_.Exception.Message }

if (-not $SendTo) {
    # --- modo 1: check del satellite (contratto degli script)
    if ($problem) { [Console]::Error.WriteLine($problem); exit 2 }
    [Console]::Out.WriteLine((@{ machines = $machines } | ConvertTo-Json -Depth 10 -Compress))
    exit 0
}

# --- modo 2: job Baramundi, invio al satellite
if ($SendTo -notmatch '^https?://[^/\s]+(/\S*)?$') { [Console]::Error.WriteLine("-SendTo non valido: $SendTo"); exit 1 }
foreach ($m in $machines) { $m | Add-Member -NotePropertyName check -NotePropertyValue $CheckName -Force }
$machineId = ''
try { $machineId = [string](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid -ErrorAction Stop).MachineGuid } catch { }
$report = [ordered]@{
    schema   = 1
    agent    = [ordered]@{ id = $machineId; version = "proxmox_version.ps1 $ScriptVersion"; host = $env:COMPUTERNAME }
    started  = $started
    finished = (Get-Date).ToUniversalTime().ToString('o')
    machines = @($machines)
    checks   = @([ordered]@{ name = $CheckName; script = $ScriptRel; ok = (-not $problem)
                             ms = [int]$sw.Elapsed.TotalMilliseconds; machines = @($machines).Count; error = $problem })
}
if ($problem) { [Console]::Error.WriteLine("Lettura non riuscita: $problem (lo segnalo al satellite)") }
if (Send-ToSatellite $SendTo $report) { exit $(if ($problem) { 1 } else { 0 }) } else { exit 1 }
