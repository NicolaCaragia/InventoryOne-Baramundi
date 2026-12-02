<#
    Script di esempio in PowerShell: legge questo stesso server (nessuna connessione verso altri apparati)
    e restituisce il risultato nel formato del contratto: su stdout {"machines": [...]}, codice di uscita 0.
    In caso di errore: messaggio su stderr e codice di uscita diverso da 0.

    -Errore    simula un errore
#>
param([switch]$Errore)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8   # stdout e stderr in UTF-8, come li legge l'agent (accenti compresi)
try {
    if ($Errore) { throw 'errore simulato' }
    $os = Get-CimInstance -ClassName Win32_OperatingSystem
    $cs = Get-CimInstance -ClassName Win32_ComputerSystem
    $bios = Get-CimInstance -ClassName Win32_BIOS
    $kind = if ($os.ProductType -eq 1) { 'workstation' } else { 'server' }   # 1 = PC; 2 = controller di dominio; 3 = server
    $machine = [ordered]@{
        kind    = $kind
        vendor  = 'Microsoft'           # come windows_version.ps1
        name    = $env:COMPUTERNAME
        model   = '{0} {1}' -f $cs.Manufacturer, $cs.Model
        serial  = [string]$bios.SerialNumber
        version = '{0} ({1})' -f $os.Caption, $os.BuildNumber
        extra   = [ordered]@{ avvio = $os.LastBootUpTime.ToUniversalTime().ToString('o') }
    }
    [Console]::Out.WriteLine((@{ machines = @($machine) } | ConvertTo-Json -Depth 5 -Compress))
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 2
}
