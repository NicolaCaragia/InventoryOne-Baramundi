<#
    Check: versione di Windows (con livello di patch), hardware e numero di serie.

    Due modi d'uso, stesso file:

    1. Dal satellite (check nel suo config.json) - contratto degli script:
         windows_version.ps1 [-ComputerName srv01]
       su stdout {"machines": [ ... ]}, codice di uscita 0 (errore: messaggio su stderr, codice 2).

    2. Da un job Baramundi sui client (l'agent di Baramundi lo esegue sulla macchina):
         powershell.exe -NoProfile -ExecutionPolicy Bypass -File windows_version.ps1 -SendTo http://SRV-SATELLITE:5660/report
       legge la macchina e manda il rapporto al ricevitore del satellite. Sul client non resta niente.
       Codice di uscita 0 = rapporto arrivato al satellite, 1 = non arrivato (il job Baramundi risulta fallito);
       quello che è successo è nell'output del job. Se la lettura fallisce, il satellite riceve comunque un rapporto
       con il check fallito e il motivo.

    -ComputerName   computer da interrogare via WinRM (CIM). Vuoto = questo computer.
                    Credenziali (facoltative): INV_USER / INV_PASSWORD dalla credenziale del check;
                    senza, si usa l'account con cui gira lo script.
    -SendTo         indirizzo del ricevitore del satellite (http://<macchina satellite>:5660/report)

    version = build completa con il livello di patch, es. 10.0.20348.2849 (Windows Server 2022, patch di novembre).
#>
param(
    [string]$ComputerName = '',
    [string]$SendTo = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8   # stdout e stderr in UTF-8 (accenti compresi)
$ScriptVersion = '1.1.0'
$HKLM = [uint32]2147483650
$CurrentVersion = 'SOFTWARE\Microsoft\Windows NT\CurrentVersion'

function Get-WindowsMachine([string]$ComputerName) {
    $cim = @{}
    $session = $null
    try {
        if ($ComputerName) {
            $opt = @{ ComputerName = $ComputerName; OperationTimeoutSec = 30 }
            if ($env:INV_USER -and $env:INV_PASSWORD) {
                $pw = ConvertTo-SecureString $env:INV_PASSWORD -AsPlainText -Force
                $opt.Credential = New-Object Management.Automation.PSCredential ($env:INV_USER, $pw)
            }
            try { $session = New-CimSession @opt } catch { throw "${ComputerName}: WinRM non raggiungibile o accesso negato ($($_.Exception.Message.Split([Environment]::NewLine)[0]))" }
            $cim.CimSession = $session
        }

        $os = Get-CimInstance @cim -ClassName Win32_OperatingSystem
        $cs = Get-CimInstance @cim -ClassName Win32_ComputerSystem
        $bios = Get-CimInstance @cim -ClassName Win32_BIOS

        # livello di patch (UBR) e rilascio (es. 24H2) dal registro, anche da remoto (StdRegProv)
        $reg = {
            param([string]$Name, [string]$Method, [string]$Field)
            $r = Invoke-CimMethod @cim -Namespace root/default -ClassName StdRegProv -MethodName $Method `
                 -Arguments @{ hDefKey = $HKLM; sSubKeyName = $CurrentVersion; sValueName = $Name }
            if ($r.ReturnValue -eq 0) { $r.$Field } else { $null }
        }
        $ubr = & $reg 'UBR' 'GetDWORDValue' 'uValue'
        $release = & $reg 'DisplayVersion' 'GetStringValue' 'sValue'
        if (-not $release) { $release = & $reg 'ReleaseId' 'GetStringValue' 'sValue' }

        $hw = '{0} {1} {2}' -f $cs.Manufacturer, $cs.Model, $bios.SerialNumber
        $virtual = $hw -match 'VMware|Virtual Machine|Microsoft Corporation Virtual|KVM|QEMU|Xen|HVM domU|VirtualBox|Nutanix|Proxmox|Parallels'
        $kind = if ($os.ProductType -eq 1) { 'workstation' } else { 'server' }   # 1 = PC; 2 = controller di dominio; 3 = server
        $version = if ($null -ne $ubr) { '{0}.{1}' -f $os.Version, $ubr } else { [string]$os.Version }

        [ordered]@{
            kind    = $kind
            vendor  = 'Microsoft'
            name    = [string]$cs.Name
            model   = ('{0} {1}' -f $cs.Manufacturer, $cs.Model).Trim()
            serial  = ([string]$bios.SerialNumber).Trim()
            version = $version
            check   = 'windows-locale'
            extra   = [ordered]@{
                os           = [string]$os.Caption
                release      = [string]$release
                build        = [string]$os.BuildNumber
                patch        = $ubr
                architecture = [string]$os.OSArchitecture
                virtual      = [bool]$virtual
                domain       = [string]$cs.Domain
                last_boot    = $os.LastBootUpTime.ToUniversalTime().ToString('o')
                installed    = $os.InstallDate.ToUniversalTime().ToString('o')
            }
        }
    } finally {
        if ($session) { Remove-CimSession $session }
    }
}

function Send-ToSatellite([string]$Url, $Report) {
    # rapporto nello stesso formato di un agent: il satellite lo controlla, ci mette il suo cliente e lo inoltra
    $body = [Text.Encoding]::UTF8.GetBytes(($Report | ConvertTo-Json -Depth 8 -Compress))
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
            if ($code -in 400, 404, 405, 413) { return $false }   # riprovare non serve
        }
    }
    return $false
}

$started = (Get-Date).ToUniversalTime().ToString('o')
$sw = [Diagnostics.Stopwatch]::StartNew()
$machine = $null
$problem = ''
try { $machine = Get-WindowsMachine $ComputerName } catch { $problem = $_.Exception.Message }

if (-not $SendTo) {
    # --- modo 1: check del satellite (contratto degli script)
    if ($problem) { [Console]::Error.WriteLine($problem); exit 2 }
    $machine.Remove('check')   # il nome del check lo mette il satellite
    [Console]::Out.WriteLine((@{ machines = @($machine) } | ConvertTo-Json -Depth 5 -Compress))
    exit 0
}

# --- modo 2: job Baramundi, invio al satellite
if ($SendTo -notmatch '^https?://[^/\s]+(/\S*)?$') { [Console]::Error.WriteLine("-SendTo non valido: $SendTo"); exit 1 }
$machineId = ''
try { $machineId = [string](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid -ErrorAction Stop).MachineGuid } catch { }
$report = [ordered]@{
    schema   = 1
    agent    = [ordered]@{ id = $machineId; version = "windows_version.ps1 $ScriptVersion"; host = $env:COMPUTERNAME }
    started  = $started
    finished = (Get-Date).ToUniversalTime().ToString('o')
    machines = @(if ($machine) { $machine })
    checks   = @([ordered]@{ name = 'windows-locale'; script = 'windows/windows_version.ps1'; ok = (-not $problem)
                             ms = [int]$sw.Elapsed.TotalMilliseconds; machines = $(if ($machine) { 1 } else { 0 }); error = $problem })
}
if ($problem) { [Console]::Error.WriteLine("Lettura non riuscita: $problem (lo segnalo al satellite)") }
if (Send-ToSatellite $SendTo $report) { exit $(if ($problem) { 1 } else { 0 }) } else { exit 1 }
