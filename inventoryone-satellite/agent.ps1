<#
.SYNOPSIS
    Agent di InventoryOne: lancia i check descritti in config.json, raccoglie i risultati e li invia a Tornado.

.DESCRIPTION
    L'agent non sa niente dei vendor: legge config.json, e per ogni check lancia lo script indicato (cartella scripts\)
    con i suoi argomenti. Gli script .py girano con il Python portabile in python\, gli script .ps1 con PowerShell.

    Contratto con gli script (vedi README.md):
      - argomenti:   quelli di "args" nel config, passati come  --chiave valore
      - credenziali: mai sulla riga di comando; nelle variabili d'ambiente INV_USER, INV_PASSWORD, INV_TOKEN
      - risultato:   su stdout un JSON  {"machines": [ {...}, ... ]}; codice di uscita 0 = riuscito
      - errore:      codice di uscita diverso da 0, messaggio su stderr

    Tutti i risultati (e gli errori dei check) vanno in un unico rapporto, inviato al webhook di Tornado.

.EXAMPLE
    .\agent.ps1                        esegue tutti i check e invia il rapporto
.EXAMPLE
    .\agent.ps1 -DryRun                esegue tutti i check e mostra il rapporto, senza inviarlo
.EXAMPLE
    .\agent.ps1 -Check fw01            esegue un solo check e ne mostra l'uscita (per provare uno script)
.EXAMPLE
    .\agent.ps1 -AddSecret fw01-api    salva cifrate le credenziali "fw01-api" (chiede utente e password, o token)
.EXAMPLE
    .\agent.ps1 -ListSecrets           elenca i nomi delle credenziali salvate (non i valori)
#>
[CmdletBinding(DefaultParameterSetName = 'Run')]
param(
    [Parameter(ParameterSetName = 'Run')][switch]$DryRun,
    [Parameter(ParameterSetName = 'Check', Mandatory)][string]$Check,
    [Parameter(ParameterSetName = 'AddSecret', Mandatory)][ValidatePattern('^[A-Za-z0-9._-]{1,64}$')][string]$AddSecret,
    [Parameter(ParameterSetName = 'AddSecret')][switch]$Token,
    [Parameter(ParameterSetName = 'RemoveSecret', Mandatory)][ValidatePattern('^[A-Za-z0-9._-]{1,64}$')][string]$RemoveSecret,
    [Parameter(ParameterSetName = 'ListSecrets', Mandatory)][switch]$ListSecrets,
    [Parameter(ParameterSetName = 'Listen', Mandatory)][switch]$Listen,
    [Parameter(ParameterSetName = 'Forward', Mandatory)][string]$ForwardFile,
    [Parameter(ParameterSetName = 'SetupListener', Mandatory)][switch]$SetupListener,
    [string]$ConfigPath = ''
)

$ErrorActionPreference = 'Stop'
$AgentVersion = '0.2.0'
$AgentScript = $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $AgentScript   # in PowerShell 5.1 $PSScriptRoot è vuoto nei parametri
if (-not $ConfigPath) { $ConfigPath = Join-Path $Root 'config.json' }
$ScriptsDir = Join-Path $Root 'scripts'
$SecretsDir = Join-Path $Root 'secrets'
$LogsDir = Join-Path $Root 'logs'
$PythonExe = Join-Path $Root 'python\python.exe'
Add-Type -AssemblyName System.Security

# ======================================================================= registro
function Write-Log([string]$Level, [string]$Message) {
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1,-5} {2}' -f (Get-Date), $Level, $Message
    if (-not (Test-Path $LogsDir)) { New-Item -ItemType Directory -Path $LogsDir | Out-Null }
    $log = Join-Path $LogsDir 'agent.log'
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 2MB) { Move-Item $log "$log.1" -Force }
    Add-Content -Path $log -Value $line -Encoding UTF8
    # avvisi ed errori su stderr: stdout resta pulito (con -DryRun contiene solo il JSON del rapporto)
    if ($Level -ne 'INFO') { [Console]::Error.WriteLine($line) } else { Write-Verbose $line }
}

# ======================================================================= credenziali (DPAPI, ambito macchina)
# Cifrate con DPAPI "LocalMachine": si decifrano solo su questo server (anche dall'attività pianificata che gira come
# SYSTEM). La cartella secrets\ è accessibile solo a SYSTEM e Amministratori.
function Initialize-SecretsDir {
    if (-not (Test-Path $SecretsDir)) { New-Item -ItemType Directory -Path $SecretsDir | Out-Null }
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in 'S-1-5-18', 'S-1-5-32-544') {   # SYSTEM, Amministratori
        $id = New-Object Security.Principal.SecurityIdentifier $sid
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule $id, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    }
    Set-Acl -Path $SecretsDir -AclObject $acl
}

function Protect-Text([string]$Text) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Text)
    [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect($bytes, $null, 'LocalMachine'))
}

function Unprotect-Text([string]$Base64) {
    $bytes = [Security.Cryptography.ProtectedData]::Unprotect([Convert]::FromBase64String($Base64), $null, 'LocalMachine')
    [Text.Encoding]::UTF8.GetString($bytes)
}

function ConvertFrom-Secure([Security.SecureString]$s) {
    $p = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($p) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($p) }
}

$SecretNamePattern = '^[A-Za-z0-9._-]{1,64}$'   # come -AddSecret: niente \ / : , quindi niente file fuori da secrets\

function Get-Secret([string]$Name) {
    if ($Name -notmatch $SecretNamePattern) { throw "Nome di credenziale non valido «$Name» (lettere, numeri, punto, trattino, underscore)" }
    $file = Join-Path $SecretsDir "$Name.secret"
    if (-not (Test-Path $file)) { throw "Credenziale «$Name» non trovata: aggiungila con  .\agent.ps1 -AddSecret $Name" }
    Unprotect-Text (Get-Content -Path $file -Raw) | ConvertFrom-Json
}

# ======================================================================= esecuzione di un check
function ConvertTo-Argument([string]$a) {
    # quotatura per la riga di comando di Windows (regole di CommandLineToArgvW)
    if ($a -ne '' -and $a -notmatch '[\s"]') { return $a }
    '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function Get-ArgumentList($ArgsObject, [string]$Prefix) {
    # Python: --chiave valore   ·   PowerShell: -Chiave valore   ·   true = solo l'opzione, false = niente
    $list = New-Object System.Collections.Generic.List[string]
    if ($null -eq $ArgsObject) { return $list }
    foreach ($p in $ArgsObject.PSObject.Properties) {
        if ($p.Name -notmatch '^[A-Za-z][A-Za-z0-9_-]*$') { throw "Nome di argomento non valido: «$($p.Name)»" }
        if ($p.Value -is [bool]) { if ($p.Value) { $list.Add("$Prefix$($p.Name)") }; continue }
        if ($null -eq $p.Value) { continue }
        $list.Add("$Prefix$($p.Name)")
        $list.Add([string]$p.Value)
    }
    $list
}

function Resolve-CheckScript([string]$Relative) {
    $full = [IO.Path]::GetFullPath((Join-Path $ScriptsDir $Relative))
    $base = [IO.Path]::GetFullPath($ScriptsDir).TrimEnd('\') + '\'
    if (-not $full.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) { throw "Lo script deve stare dentro la cartella scripts: «$Relative»" }
    if (-not (Test-Path $full -PathType Leaf)) { throw "Script non trovato: scripts\$Relative" }
    $full
}

function Invoke-CheckScript($Cfg, $CheckDef, [int]$DefaultTimeout) {
    $script = Resolve-CheckScript $CheckDef.script
    $ext = [IO.Path]::GetExtension($script).ToLowerInvariant()
    $argList = @(Get-ArgumentList $CheckDef.args $(if ($ext -eq '.ps1') { '-' } else { '--' }))
    switch ($ext) {
        '.py'  {
            if (-not (Test-Path $PythonExe)) { throw "Python portabile non trovato in python\: lancia  .\tools\Get-PortablePython.ps1" }
            $exe = $PythonExe; $pre = @('-X', 'utf8', $script)
        }
        '.ps1' { $exe = (Get-Command powershell.exe).Source; $pre = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script) }
        default { throw "Tipo di script non gestito: $ext (servono .py o .ps1)" }
    }

    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = (@($pre) + $argList | ForEach-Object { ConvertTo-Argument $_ }) -join ' '
    $psi.WorkingDirectory = Split-Path $script
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
    $psi.CreateNoWindow = $true
    # informazioni per lo script, e le credenziali solo nell'ambiente del processo figlio
    $psi.EnvironmentVariables['INV_CLIENT'] = [string]$Cfg.client.code
    $psi.EnvironmentVariables['INV_CLIENT_NAME'] = [string]$Cfg.client.name
    $psi.EnvironmentVariables['INV_CHECK'] = [string]$CheckDef.name
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    foreach ($k in 'INV_USER', 'INV_PASSWORD', 'INV_TOKEN') { $psi.EnvironmentVariables.Remove($k) }
    if ($CheckDef.secret) {
        $sec = Get-Secret $CheckDef.secret
        if ($sec.user) { $psi.EnvironmentVariables['INV_USER'] = [string]$sec.user }
        if ($sec.password) { $psi.EnvironmentVariables['INV_PASSWORD'] = [string]$sec.password }
        if ($sec.token) { $psi.EnvironmentVariables['INV_TOKEN'] = [string]$sec.token }
    }

    $timeout = if ($CheckDef.timeout) { [int]$CheckDef.timeout } else { $DefaultTimeout }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $proc = [Diagnostics.Process]::Start($psi)
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit($timeout * 1000)) {
        try { & taskkill.exe /PID $proc.Id /T /F 2>$null | Out-Null } catch { }
        throw "Tempo scaduto: il check non ha risposto entro $timeout secondi"
    }
    $proc.WaitForExit()
    [pscustomobject]@{
        ExitCode = $proc.ExitCode
        Stdout   = $outTask.Result
        Stderr   = $errTask.Result
        Ms       = [int]$sw.Elapsed.TotalMilliseconds
    }
}

function Read-CheckOutput([string]$Stdout) {
    $text = $Stdout.Trim()
    if (-not $text) { throw 'Lo script non ha scritto niente su stdout (serve un JSON {"machines": [...]})' }
    try { $obj = $text | ConvertFrom-Json } catch { throw "L'uscita dello script non è un JSON valido: $($text.Substring(0, [Math]::Min(200, $text.Length)))" }
    if ($null -eq $obj.PSObject.Properties['machines']) { throw 'Nel JSON dello script manca "machines"' }
    @($obj.machines)
}

# ======================================================================= configurazione
function Read-Config {
    if (-not (Test-Path $ConfigPath)) { throw "Configurazione non trovata: $ConfigPath (parti da config.example.json)" }
    $cfg = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.send.to -and [string]$cfg.send.to -notin 'collector', 'satellite') { throw 'config.json: "send.to" deve essere "collector" (predefinito) o "satellite"' }
    if ($cfg.client -isnot [pscustomobject]) { throw 'config.json: "client" deve essere { "code": "ACME01", "name": "Nome del cliente" }' }
    if ([string]$cfg.client.code -notmatch '^[A-Za-z0-9]{3,12}$') { throw 'config.json: "client.code" deve essere il codice cliente di InventoryOne (3-12 lettere o numeri)' }
    $name = ([string]$cfg.client.name).Trim()
    if (-not $name -or $name.Length -gt 80) { throw 'config.json: "client.name" è obbligatorio (massimo 80 caratteri)' }
    # «checks» è facoltativo: di norma i check li lancia Baramundi sui client e il satellite li riceve e li inoltra.
    # Serve solo per far eseguire qualche check al satellite stesso (per esempio questo server).
    if (-not $cfg.checks -and [string]$cfg.send.to -eq 'satellite') { throw 'config.json: con "send.to": "satellite" serve almeno un check in "checks"' }
    # i nomi delle credenziali diventano nomi di file in secrets\: stesse regole di -AddSecret
    $badSecret = 'config.json: nome di credenziale non valido in «{0}»: «{1}» (lettere, numeri, punto, trattino, underscore; massimo 64)'
    if ([string]$cfg.send.secret -and [string]$cfg.send.secret -notmatch $SecretNamePattern) { throw ($badSecret -f 'send.secret', $cfg.send.secret) }
    $names = @{}
    foreach ($c in @($cfg.checks | Where-Object { $_ })) {
        if ($c.name -notmatch '^[A-Za-z0-9._-]{1,64}$') { throw "config.json: nome di check non valido «$($c.name)»" }
        if ($names.ContainsKey($c.name)) { throw "config.json: il check «$($c.name)» compare due volte" }
        $names[$c.name] = $true
        if (-not $c.script) { throw "config.json: al check «$($c.name)» manca «script»" }
        if ([string]$c.secret -and [string]$c.secret -notmatch $SecretNamePattern) { throw ($badSecret -f "checks › $($c.name) › secret", $c.secret) }
    }
    $cfg
}

function Get-AgentId {
    $file = Join-Path $Root 'agent-id'
    if (-not (Test-Path $file)) { [guid]::NewGuid().ToString() | Set-Content -Path $file -Encoding ASCII }
    (Get-Content -Path $file -Raw).Trim()
}

# ======================================================================= invio a Tornado
function Send-Report($Cfg, [string]$ReportJson) {
    $url = [string]$Cfg.send.url
    if (-not $url) { throw 'config.json: manca "send.url" (indirizzo del webhook di Tornado)' }
    $uri = [Uri]$url
    if ($uri.Scheme -ne 'https' -and $uri.Host -notin 'localhost', '127.0.0.1') { throw 'L''indirizzo di invio deve essere https:// (il token viaggia nell''indirizzo)' }
    $tok = (Get-Secret ([string]$Cfg.send.secret)).token
    if (-not $tok) { throw "La credenziale «$($Cfg.send.secret)» deve contenere un token (aggiungila con -AddSecret $($Cfg.send.secret) -Token)" }

    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    # day (UTC): la VM collector archivia in <CLIENTE>/<giorno>.jsonl
    # client: il codice di config.json; la VM lo confronta con quello del webhook e segnala se non coincidono
    $body = [Text.Encoding]::UTF8.GetBytes((@{ day = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd'); client = [string]$Cfg.client.code
                                              report = $ReportJson } | ConvertTo-Json -Compress))
    $params = @{ Uri = '{0}?token={1}' -f $url, [Uri]::EscapeDataString($tok); Method = 'Post'; ContentType = 'application/json; charset=utf-8'
                 Body = $body; UseBasicParsing = $true; TimeoutSec = 60 }
    if ($Cfg.send.proxy) { $params.Proxy = [string]$Cfg.send.proxy }
    foreach ($wait in 0, 30, 120) {
        Start-Sleep -Seconds $wait
        try {
            $r = Invoke-WebRequest @params
            Write-Log 'INFO' ("Rapporto inviato ({0} byte): risposta {1}" -f $body.Length, $r.StatusCode)
            return
        } catch {
            $code = $null
            if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
            if ($code -in 401, 404, 413) { throw "Rapporto rifiutato da Tornado (HTTP $code): controlla send.url e la credenziale «$($Cfg.send.secret)»" }
            # il token viaggia nell'indirizzo: non deve mai finire nel log
            $msg = ([string]$_.Exception.Message).Replace($tok, '***').Replace([Uri]::EscapeDataString($tok), '***')
            Write-Log 'WARN' ("Invio non riuscito ({0}): {1}" -f $code, ($msg -replace 'token=[^&\s"]+', 'token=***'))
        }
    }
    throw 'Invio non riuscito dopo 3 tentativi'
}

# ======================================================================= satellite e agenti
# Un «agente» (send.to = "satellite") manda il suo rapporto al satellite: HTTP sulla porta del satellite, senza token.
# Il «satellite» (sezione "satellite" nel config) lo riceve, lo salva in in-arrivo\ e lo inoltra subito al collector
# con il proprio token: verso il collector invia sempre e solo il satellite.
$InboxDir = Join-Path $Root 'in-arrivo'

function Send-ToSatellite($Cfg, [string]$ReportJson) {
    $url = [string]$Cfg.send.url
    if ($url -notmatch '^https?://[^/]+(/.*)?$') { throw 'config.json: "send.url" deve essere l''indirizzo del satellite, es. http://srv-mgmt:5660/report' }
    $body = [Text.Encoding]::UTF8.GetBytes($ReportJson)
    foreach ($wait in 0, 30, 120) {
        Start-Sleep -Seconds $wait
        try {
            $r = Invoke-WebRequest -Uri $url -Method Post -ContentType 'application/json; charset=utf-8' -Body $body -UseBasicParsing -TimeoutSec 60
            Write-Log 'INFO' ("Rapporto inviato al satellite ({0} byte): risposta {1}" -f $body.Length, $r.StatusCode)
            return
        } catch {
            $code = $null
            if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
            if ($code -in 400, 404, 405, 413) { throw "Rapporto rifiutato dal satellite (HTTP $code): controlla send.url" }
            Write-Log 'WARN' ("Invio al satellite non riuscito ({0}): {1}" -f $code, $_.Exception.Message)
        }
    }
    throw 'Invio al satellite non riuscito dopo 3 tentativi'
}

function Test-AgentReport($Rep) {
    # quello che accetta il satellite da un agente: piccolo e nel formato del contratto
    if ($Rep -isnot [pscustomobject]) { throw 'non è un rapporto (oggetto JSON)' }
    if ([string]$Rep.agent.host -notmatch '^[A-Za-z0-9._-]{1,64}$') { throw 'manca agent.host o non è un nome di computer' }
    if ($null -eq $Rep.PSObject.Properties['machines']) { throw 'manca "machines"' }
    if (@($Rep.machines).Count -gt 500) { throw 'troppe macchine (massimo 500)' }
    foreach ($m in @($Rep.machines)) {
        if ($m -isnot [pscustomobject] -or -not $m.kind -or -not $m.vendor -or -not $m.name) { throw 'una macchina senza kind, vendor o name' }
    }
}

function Send-Forward($Cfg, [string]$File) {
    # «prenota» il file rinominandolo: se un altro inoltro lo ha già preso, non parte due volte
    $sending = [IO.Path]::ChangeExtension($File, '.invio')
    try { Move-Item -LiteralPath $File -Destination $sending -ErrorAction Stop } catch { return }
    # la rinomina non cambia la data del file: la si aggiorna qui, così un .invio «vecchio» (vedi Send-Pending) è
    # davvero un inoltro rimasto a metà e non uno appena iniziato su un rapporto arrivato tempo fa
    try { (Get-Item -LiteralPath $sending).LastWriteTime = Get-Date } catch { }
    try {
        $in = Get-Content -LiteralPath $sending -Raw -Encoding UTF8 | ConvertFrom-Json
        $child = $in.report
        Test-AgentReport $child
        $host_ = [string]$child.agent.host
        $checks = foreach ($c in @($child.checks)) {
            [ordered]@{ name = ("{0}: {1}" -f $host_, $c.name); script = [string]$c.script; ok = [bool]$c.ok; ms = [int]$c.ms; machines = [int]$c.machines; error = [string]$c.error }
        }
        $report = [ordered]@{
            schema   = 1
            # l'host è quello dell'agente che ha letto le macchine; «via» è il satellite che le inoltra
            agent    = [ordered]@{ id = [string]$child.agent.id; version = [string]$child.agent.version; host = $host_
                                   via = [ordered]@{ id = Get-AgentId; host = $env:COMPUTERNAME; version = $AgentVersion; received = [string]$in.received_at; from_ip = [string]$in.source_ip } }
            client   = [ordered]@{ code = [string]$Cfg.client.code; name = ([string]$Cfg.client.name).Trim() }   # il cliente è quello del satellite
            started  = [string]$child.started
            finished = [string]$child.finished
            machines = @($child.machines)
            checks   = @($checks)
        }
        Send-Report $Cfg ($report | ConvertTo-Json -Depth 10 -Compress)
        Remove-Item -LiteralPath $sending
        Write-Log 'INFO' "Inoltrato al collector il rapporto di $host_ ($(@($child.machines).Count) macchine)"
    } catch {
        if (Test-Path -LiteralPath $sending) {
            if ($_.Exception.Message -match '^(non è un rapporto|manca|troppe|una macchina)') {
                Move-Item -LiteralPath $sending -Destination ([IO.Path]::ChangeExtension($File, '.scartato')) -Force   # non riprovarlo
            } else {
                Move-Item -LiteralPath $sending -Destination $File -Force   # si riprova al prossimo giro
            }
        }
        throw
    }
}

function Send-Pending($Cfg) {
    # inoltra i rapporti degli agenti rimasti in in-arrivo\ (collector fermo all'arrivo). Si lasciano stare quelli
    # arrivati da meno di 2 minuti: li sta già inoltrando il ricevitore.
    if (-not (Test-Path $InboxDir)) { return }
    # inoltri rimasti a metà (processo fermato durante l'invio): un .invio non toccato da più di 10 minuti torna
    # .json e riparte qui sotto. Un invio dura al massimo circa 3 minuti (3 tentativi).
    foreach ($s in Get-ChildItem -Path $InboxDir -Filter '*.invio' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-10) }) {
        $back = [IO.Path]::ChangeExtension($s.FullName, '.json')
        try {
            Move-Item -LiteralPath $s.FullName -Destination $back -ErrorAction Stop
            Write-Log 'WARN' ("Inoltro di {0} rimasto a metà (fermo da {1:yyyy-MM-dd HH:mm}): lo riprendo" -f $s.Name, $s.LastWriteTime)
        } catch { Write-Log 'WARN' ("Non riesco a riprendere {0}: {1}" -f $s.Name, $_.Exception.Message) }
    }
    $rejected = @(Get-ChildItem -Path $InboxDir -Filter '*.scartato').Count
    if ($rejected) { Write-Log 'WARN' ("In {0} ci sono {1} rapporti scartati (formato non valido): controllali e cancellali" -f $InboxDir, $rejected) }
    foreach ($f in Get-ChildItem -Path $InboxDir -Filter '*.json' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-2) } | Sort-Object Name) {
        try { Send-Forward $Cfg $f.FullName } catch { Write-Log 'WARN' ("Inoltro di {0} non riuscito: {1}" -f $f.Name, $_.Exception.Message) }
    }
}

function Write-HttpReply($Ctx, [int]$Code, [string]$Text) {
    $b = [Text.Encoding]::UTF8.GetBytes((@{ ok = ($Code -lt 300); message = $Text } | ConvertTo-Json -Compress))
    $Ctx.Response.StatusCode = $Code
    $Ctx.Response.ContentType = 'application/json; charset=utf-8'
    $Ctx.Response.ContentLength64 = $b.Length
    $Ctx.Response.OutputStream.Write($b, 0, $b.Length)
    $Ctx.Response.Close()
}

function Start-Listener($Cfg) {
    $port = if ($Cfg.satellite.port) { [int]$Cfg.satellite.port } else { 5660 }
    $prefix = if ($Cfg.satellite.prefix) { [string]$Cfg.satellite.prefix } else { "http://+:$port/" }
    $maxBytes = if ($Cfg.satellite.max_bytes) { [int]$Cfg.satellite.max_bytes } else { 1MB }
    if (-not (Test-Path $InboxDir)) { New-Item -ItemType Directory -Path $InboxDir | Out-Null }
    $l = New-Object Net.HttpListener
    $l.Prefixes.Add($prefix)
    $l.Start()
    Write-Log 'INFO' "Ricevitore del satellite in ascolto su $prefix (POST /report)"
    while ($l.IsListening) {
        $ctx = $l.GetContext()
        $ip = [string]$ctx.Request.RemoteEndPoint.Address
        try {
            if ($ctx.Request.HttpMethod -ne 'POST') { Write-HttpReply $ctx 405 'solo POST'; continue }
            if ($ctx.Request.Url.AbsolutePath -ne '/report') { Write-HttpReply $ctx 404 'indirizzo: /report'; continue }
            if ($ctx.Request.ContentLength64 -le 0 -or $ctx.Request.ContentLength64 -gt $maxBytes) { Write-HttpReply $ctx 413 "rapporto vuoto o più grande di $maxBytes byte"; continue }
            $reader = New-Object IO.StreamReader($ctx.Request.InputStream, [Text.Encoding]::UTF8)
            $text = $reader.ReadToEnd(); $reader.Close()
            try { $rep = $text | ConvertFrom-Json } catch { Write-HttpReply $ctx 400 'non è un JSON valido'; Write-Log 'WARN' "Ricevitore: JSON non valido da $ip"; continue }
            try { Test-AgentReport $rep } catch { Write-HttpReply $ctx 400 $_.Exception.Message; Write-Log 'WARN' "Ricevitore: rapporto scartato da ${ip}: $($_.Exception.Message)"; continue }
            $host_ = [string]$rep.agent.host
            $file = Join-Path $InboxDir ('{0:yyyyMMdd-HHmmssfff}-{1}.json' -f (Get-Date).ToUniversalTime(), $host_)
            [ordered]@{ received_at = (Get-Date).ToUniversalTime().ToString('o'); source_ip = $ip; report = $rep } |
                ConvertTo-Json -Depth 12 -Compress | Set-Content -LiteralPath $file -Encoding UTF8
            Write-HttpReply $ctx 202 'ricevuto'
            Write-Log 'INFO' ("Ricevitore: rapporto di {0} da {1} ({2} macchine), lo inoltro" -f $host_, $ip, @($rep.machines).Count)
            # inoltro subito, in un processo a parte: il ricevitore torna ad ascoltare
            Start-Process -FilePath (Get-Command powershell.exe).Source -WindowStyle Hidden -ArgumentList @(
                '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$AgentScript`"", '-ForwardFile', "`"$file`"", '-ConfigPath', "`"$ConfigPath`"")
        } catch {
            Write-Log 'ERROR' "Ricevitore: $($_.Exception.Message)"
            try { Write-HttpReply $ctx 500 'errore del satellite' } catch { }
        }
    }
}

function Install-Listener($Cfg) {
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $admin) { throw 'Per -SetupListener apri PowerShell come amministratore.' }
    if (-not $Cfg.satellite) { throw 'config.json: manca la sezione "satellite" (es. "satellite": { "port": 5660 })' }
    $port = if ($Cfg.satellite.port) { [int]$Cfg.satellite.port } else { 5660 }
    $rule = 'InventoryOne satellite'
    Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort $port -RemoteAddress LocalSubnet -Action Allow | Out-Null
    Write-Host "Firewall: aperta la porta $port in ingresso, solo dalla rete locale (regola «$rule»)."
    $task = 'InventoryOne Satellite'
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$AgentScript`" -Listen"
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force `
        -Description "Riceve sulla porta $port i rapporti degli agenti e li inoltra al collector." | Out-Null
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName $task
    Start-Sleep -Seconds 3
    $ok = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($ok) { Write-Host "Ricevitore attivo sulla porta $port (attività pianificata «$task», si riavvia da sola)." }
    else { throw "Il ricevitore non è in ascolto sulla porta ${port}: guarda $LogsDir\agent.log" }
}

# ======================================================================= comandi
try {
    switch ($PSCmdlet.ParameterSetName) {
        'AddSecret' {
            Initialize-SecretsDir
            if ($Token) {
                $value = @{ token = (ConvertFrom-Secure (Read-Host "Token per «$AddSecret»" -AsSecureString)) }
            } else {
                $user = Read-Host "Utente per «$AddSecret»"
                $value = @{ user = $user; password = (ConvertFrom-Secure (Read-Host "Password per «$AddSecret»" -AsSecureString)) }
            }
            Protect-Text ($value | ConvertTo-Json -Compress) | Set-Content -Path (Join-Path $SecretsDir "$AddSecret.secret") -Encoding ASCII
            Write-Host "Credenziale «$AddSecret» salvata (cifrata, leggibile solo su questo server)."
            exit 0
        }
        'RemoveSecret' {
            Remove-Item -Path (Join-Path $SecretsDir "$RemoveSecret.secret") -ErrorAction SilentlyContinue
            Write-Host "Credenziale «$RemoveSecret» tolta."
            exit 0
        }
        'ListSecrets' {
            Get-ChildItem -Path $SecretsDir -Filter '*.secret' -ErrorAction SilentlyContinue | ForEach-Object { $_.BaseName }
            exit 0
        }
        'Listen' {
            Start-Listener (Read-Config)
            exit 0
        }
        'Forward' {
            Send-Forward (Read-Config) $ForwardFile
            exit 0
        }
        'SetupListener' {
            Install-Listener (Read-Config)
            exit 0
        }
        'Check' {
            $cfg = Read-Config
            $c = @($cfg.checks | Where-Object name -eq $Check)
            if (-not $c) { throw "Check «$Check» non trovato in config.json" }
            $defTimeout = if ($cfg.defaults.timeout) { [int]$cfg.defaults.timeout } else { 120 }
            $r = Invoke-CheckScript $cfg $c[0] $defTimeout
            Write-Host "Codice di uscita: $($r.ExitCode)   durata: $($r.Ms) ms"
            if ($r.Stderr.Trim()) { Write-Host "--- stderr"; Write-Host $r.Stderr.Trim() -ForegroundColor Yellow }
            Write-Host "--- stdout"; Write-Host $r.Stdout.Trim()
            if ($r.ExitCode -eq 0) { $m = Read-CheckOutput $r.Stdout; Write-Host "--- contratto rispettato: $(@($m).Count) macchine" -ForegroundColor Green }
            exit $r.ExitCode
        }
        'Run' {
            $cfg = Read-Config
            $defTimeout = if ($cfg.defaults.timeout) { [int]$cfg.defaults.timeout } else { 120 }
            if (-not @($cfg.checks | Where-Object { $_ -and -not ($_.PSObject.Properties['enabled'] -and $_.enabled -eq $false) })) {
                # nessun check da eseguire qui: il satellite riceve soltanto. Si recuperano i rapporti rimasti in in-arrivo\
                if ($DryRun) { Write-Host 'Nessun check in config.json: il satellite riceve i rapporti dei client e li inoltra (niente da simulare).'; exit 0 }
                if ($cfg.satellite) { Send-Pending $cfg }
                Write-Log 'INFO' 'Nessun check in config.json: inoltrati solo i rapporti rimasti in in-arrivo'
                exit 0
            }
            $started = Get-Date
            $machines = New-Object System.Collections.ArrayList
            $results = New-Object System.Collections.ArrayList
            foreach ($c in $cfg.checks) {
                if ($c.PSObject.Properties['enabled'] -and $c.enabled -eq $false) { continue }
                $res = [ordered]@{ name = [string]$c.name; script = [string]$c.script; ok = $false; ms = 0; machines = 0; error = '' }
                $sw = [Diagnostics.Stopwatch]::StartNew()
                try {
                    $r = Invoke-CheckScript $cfg $c $defTimeout
                    $res.ms = $r.Ms
                    if ($r.ExitCode -ne 0) {
                        $msg = ($r.Stderr.Trim() -split "`n")[-1]
                        throw ("uscito con codice {0}{1}" -f $r.ExitCode, $(if ($msg) { ": $msg" } else { '' }))
                    }
                    foreach ($m in (Read-CheckOutput $r.Stdout)) {
                        $m | Add-Member -NotePropertyName check -NotePropertyValue ([string]$c.name) -Force
                        [void]$machines.Add($m)
                    }
                    $res.ok = $true
                    $res.machines = @($machines | Where-Object check -eq $c.name).Count
                    Write-Log 'INFO' ("Check {0}: {1} macchine in {2} ms" -f $c.name, $res.machines, $res.ms)
                } catch {
                    $res.ms = [int]$sw.Elapsed.TotalMilliseconds
                    $res.error = $_.Exception.Message.Substring(0, [Math]::Min(500, $_.Exception.Message.Length))
                    Write-Log 'WARN' ("Check {0}: {1}" -f $c.name, $res.error)
                }
                [void]$results.Add($res)
            }
            $report = [ordered]@{
                schema   = 1
                agent    = [ordered]@{ id = Get-AgentId; version = $AgentVersion; host = $env:COMPUTERNAME }
                client   = [ordered]@{ code = [string]$cfg.client.code; name = ([string]$cfg.client.name).Trim() }
                started  = $started.ToUniversalTime().ToString('o')
                finished = (Get-Date).ToUniversalTime().ToString('o')
                machines = @($machines)
                checks   = @($results)
            }
            $json = $report | ConvertTo-Json -Depth 10 -Compress
            if (-not (Test-Path $LogsDir)) { New-Item -ItemType Directory -Path $LogsDir | Out-Null }
            $report | ConvertTo-Json -Depth 10 | Set-Content -Path (Join-Path $LogsDir 'last-report.json') -Encoding UTF8
            $failed = @($results | Where-Object { -not $_.ok }).Count
            if ($DryRun) {
                [Console]::Out.WriteLine(($report | ConvertTo-Json -Depth 10))
                [Console]::Error.WriteLine(("--- {0} check, {1} falliti, {2} macchine (non inviato: -DryRun)" -f $results.Count, $failed, $machines.Count))
                exit 0
            }
            if ([string]$cfg.send.to -eq 'satellite') {
                Send-ToSatellite $cfg $json          # agente: il rapporto va al satellite
            } else {
                Send-Report $cfg $json               # satellite (o agent singolo): il rapporto va al collector
                if ($cfg.satellite) { Send-Pending $cfg }   # e con lui i rapporti degli agenti rimasti indietro
            }
            exit 0
        }
    }
} catch {
    Write-Log 'ERROR' $_.Exception.Message
    exit 1
}
