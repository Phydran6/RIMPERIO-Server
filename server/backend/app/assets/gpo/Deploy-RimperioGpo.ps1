<#
  Datei:        Deploy-RimperioGpo.ps1
  Projekt:      RIMPERIO - Agent per Active Directory / Gruppenrichtlinie
  Autor:        Phydran6
  Version:      2026.12.01.10.00.00
  Changelog:    docs/changelog/agents.md

  Beschreibung: Einmal auf einem Domaenencontroller (oder einem Rechner mit RSAT)
                als Domaenen-Administrator ausfuehren. Richtet die automatische
                Verteilung des RIMPERIO-Agents ein:

                  1. Ordner \\<domain>\NETLOGON\RIMPERIO anlegen und MSI,
                     Startskript und rimperio-gpo.json hineinkopieren.
                     Lesen duerfen nur Computerkonten (Domaenencomputer bzw. die
                     gewaehlte Gruppe, Domaenencontroller) und Administratoren -
                     die Datei enthaelt die Einladung.
                  2. GPO "RIMPERIO Agent" anlegen (oder die vorhandene nehmen):
                       * Computer-Startskript Install-RimperioAgent.ps1,
                       * "Beim Neustart des Computers und bei der Anmeldung immer
                         auf das Netzwerk warten" (sonst laeuft das Startskript
                         auf manchen Rechnern ohne Netz und tut nichts),
                       * Benutzerkonfiguration aus (schneller).
                  3. GPO mit den gewaehlten OUs verknuepfen; auf Wunsch nur fuer
                     eine Computergruppe (Sicherheitsfilter).

                Danach installiert sich der Agent beim naechsten Neustart jedes
                Rechners in diesen OUs selbst und erscheint in RIMPERIO unter
                Geraete -> Rechner. Ein zweiter Lauf aktualisiert Dateien und GPO
                (z. B. mit einem neueren MSI), doppelt wird nichts.

  Aufruf:       .\Deploy-RimperioGpo.ps1 -LinkOU 'OU=Server,DC=firma,DC=local','OU=Clients,DC=firma,DC=local'
                .\Deploy-RimperioGpo.ps1 -LinkOU Server -ComputerGroup 'RIMPERIO-Rechner'
                .\Deploy-RimperioGpo.ps1                  # fragt nach den OUs
                .\Deploy-RimperioGpo.ps1 -Remove          # GPO, Verknuepfungen und Ordner entfernen

  Voraussetzung: Module ActiveDirectory und GroupPolicy (auf dem DC vorhanden,
                sonst RSAT), Windows PowerShell 5.1, Domaenen-Administrator.
#>
[CmdletBinding()]
param(
  # OUs, mit denen die GPO verknuepft wird: Distinguished Name oder eindeutiger OU-Name.
  [string[]]$LinkOU = @(),
  # Name der GPO (Standard aus rimperio-gpo.json, sonst "RIMPERIO Agent").
  [string]$GpoName = '',
  # Ordner fuer MSI, Skript und Konfiguration (Standard \\<domain>\NETLOGON\RIMPERIO).
  [string]$SharePath = '',
  # Nur Rechner dieser AD-Gruppe bekommen den Agent (Sicherheitsfilter).
  [string]$ComputerGroup = '',
  # Nicht auf das Netzwerk warten lassen (nicht empfohlen).
  [switch]$NoWaitForNetwork,
  # Nichts fragen; ohne -LinkOU wird dann nichts verknuepft.
  [switch]$NonInteractive,
  # GPO samt Verknuepfungen und den Ordner entfernen. Installierte Agents bleiben.
  [switch]$Remove
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

# Client-Side-Extension "Skripts" und das zugehoerige Werkzeug (GPMC-Snap-in).
$ScriptsCse  = '{42B5FAAE-6536-11D2-AE5A-0000F87571E3}'
$ScriptsTool = '{40B6664F-4972-11D1-A7CA-0000F87571E3}'

function Say([string]$Text, [string]$Color = 'Gray') { Write-Host $Text -ForegroundColor $Color }
function Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" -ForegroundColor Cyan }

function Read-Config([string]$Path) {
  if (-not (Test-Path $Path)) { return $null }
  return Get-Content -Path $Path -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Get-ConfigValue($Config, [string]$Name, $Default) {
  if ($Config -and (@($Config.PSObject.Properties.Name) -contains $Name) -and "$($Config.$Name)" -ne '') {
    return $Config.$Name
  }
  return $Default
}

function Resolve-OU([string]$Text) {
  if ($Text -match '=') { return (Get-ADOrganizationalUnit -Identity $Text).DistinguishedName }
  $name = $Text -replace "'", "''"
  $hits = @(Get-ADOrganizationalUnit -Filter "Name -eq '$name'")
  if ($hits.Count -eq 0) { throw "OU '$Text' nicht gefunden." }
  if ($hits.Count -gt 1) {
    throw "OU-Name '$Text' ist nicht eindeutig: $(($hits | ForEach-Object DistinguishedName) -join '; ') - bitte den Distinguished Name angeben."
  }
  return $hits[0].DistinguishedName
}

function Merge-ExtensionNames([string]$Current, [string]$Cse, [string]$Tool) {
  # gPCMachineExtensionNames: [{CSE}{Werkzeug}...][{CSE}{Werkzeug}...], nach GUID sortiert.
  $map = @{}
  foreach ($m in [regex]::Matches(("$Current"), '\[([^\]]+)\]')) {
    $guids = @([regex]::Matches($m.Groups[1].Value, '\{[0-9A-Fa-f-]{36}\}') | ForEach-Object { $_.Value.ToUpper() })
    if ($guids.Count -eq 0) { continue }
    if (-not $map.ContainsKey($guids[0])) { $map[$guids[0]] = New-Object System.Collections.ArrayList }
    foreach ($g in ($guids | Select-Object -Skip 1)) { if (-not $map[$guids[0]].Contains($g)) { [void]$map[$guids[0]].Add($g) } }
  }
  $cseU = $Cse.ToUpper()
  if (-not $map.ContainsKey($cseU)) { $map[$cseU] = New-Object System.Collections.ArrayList }
  if (-not $map[$cseU].Contains($Tool.ToUpper())) { [void]$map[$cseU].Add($Tool.ToUpper()) }
  $out = ''
  foreach ($k in ($map.Keys | Sort-Object)) { $out += '[' + $k + (($map[$k] | Sort-Object) -join '') + ']' }
  return $out
}

function Grant-ShareAcl([string]$Path, [string[]]$ReadSids, [string[]]$FullSids) {
  # Vererbung ab hier aus; Kinder erben nur noch diese Rechte (sprachunabhaengig per SID).
  $grants = @()
  foreach ($s in $FullSids) { $grants += "*$($s):(OI)(CI)F" }
  foreach ($s in $ReadSids) { $grants += "*$($s):(OI)(CI)RX" }
  & icacls.exe $Path /inheritance:r /grant:r @grants /Q | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "icacls $Path fehlgeschlagen ($LASTEXITCODE)." }
  if (Get-ChildItem -Path $Path -Force) {
    & icacls.exe (Join-Path $Path '*') /reset /T /C /Q | Out-Null
  }
}

# -----------------------------------------------------------------------------
$here = $PSScriptRoot
$cfg = Read-Config (Join-Path $here 'rimperio-gpo.json')

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Bitte als Administrator (Domänen-Administrator) in einer erhöhten PowerShell starten.'
}
foreach ($mod in 'ActiveDirectory', 'GroupPolicy') {
  if (-not (Get-Module -ListAvailable -Name $mod)) {
    throw "Modul $mod fehlt. Auf einem Domänencontroller ausführen oder RSAT installieren."
  }
  Import-Module $mod -ErrorAction Stop
}

$domain = Get-ADDomain
$dns = $domain.DNSRoot
$sid = $domain.DomainSID.Value
if (-not $GpoName) { $GpoName = [string](Get-ConfigValue $cfg 'gpo_name' 'RIMPERIO Agent') }
if (-not $SharePath) { $SharePath = "\\$dns\NETLOGON\" + [string](Get-ConfigValue $cfg 'share_folder' 'RIMPERIO') }
$scriptUnc = Join-Path $SharePath 'Install-RimperioAgent.ps1'

Say "Domäne:  $dns"
Say "GPO:     $GpoName"
Say "Ordner:  $SharePath"

# --- Entfernen ----------------------------------------------------------------
if ($Remove) {
  Step 'Entferne GPO und Ordner'
  $gpo = Get-GPO -Name $GpoName -ErrorAction SilentlyContinue
  if ($gpo) {
    $targets = @($domain.DistinguishedName) + @(Get-ADOrganizationalUnit -Filter * | ForEach-Object { $_.DistinguishedName })
    foreach ($ou in $targets) {
      $inh = Get-GPInheritance -Target $ou
      if ($inh.GpoLinks | Where-Object { $_.GpoId -eq $gpo.Id }) {
        Remove-GPLink -Guid $gpo.Id -Target $ou | Out-Null
        Say "  Verknüpfung mit $ou entfernt." 'Green'
      }
    }
    Remove-GPO -Guid $gpo.Id
    Say "  GPO '$GpoName' gelöscht." 'Green'
  } else {
    Say "  GPO '$GpoName' gibt es nicht."
  }
  if (Test-Path $SharePath) {
    Remove-Item -Path $SharePath -Recurse -Force
    Say "  Ordner $SharePath gelöscht." 'Green'
  }
  Say ''
  Say 'Fertig. Installierte Agents bleiben – entfernen in RIMPERIO: Rechner öffnen → „Agent entfernen“.' 'Yellow'
  return
}

# --- 1. Dateien ---------------------------------------------------------------
Step 'Dateien bereitstellen'
$msiName = [string](Get-ConfigValue $cfg 'msi' 'rimperio-agent.msi')
$msiSrc = Join-Path $here $msiName
if (-not $cfg) { throw "rimperio-gpo.json fehlt neben diesem Skript – das GPO-Paket bitte vollständig entpacken." }
if (-not (Test-Path (Join-Path $here 'Install-RimperioAgent.ps1'))) { throw 'Install-RimperioAgent.ps1 fehlt neben diesem Skript.' }
if (-not (Test-Path $msiSrc)) {
  $url = [string](Get-ConfigValue $cfg 'msi_url' '')
  if (-not $url) { throw "$msiName fehlt neben diesem Skript." }
  Say "  $msiName fehlt im Paket – lade $url"
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $msiSrc
}
$sig = Get-AuthenticodeSignature -FilePath $msiSrc
if ($sig.Status -eq 'Valid') {
  Say "  MSI signiert von: $($sig.SignerCertificate.Subject)" 'Green'
} else {
  Say "  Hinweis: MSI-Signatur $($sig.Status). Für die Verteilung reicht das; Virenscanner schauen genauer hin." 'Yellow'
}

if (-not (Test-Path $SharePath)) { New-Item -ItemType Directory -Path $SharePath -Force | Out-Null }
$readers = @("$sid-516")                                  # Domänencontroller
if ($ComputerGroup) {
  $grp = Get-ADGroup -Identity $ComputerGroup
  $readers += $grp.SID.Value
} else {
  $readers += "$sid-515"                                  # Domänencomputer
}
$full = @('S-1-5-18', 'S-1-5-32-544', "$sid-512")          # SYSTEM, Administratoren, Domänen-Admins
Grant-ShareAcl -Path $SharePath -ReadSids $readers -FullSids $full
foreach ($f in @($msiName, 'Install-RimperioAgent.ps1', 'rimperio-gpo.json')) {
  Copy-Item -Path (Join-Path $here $f) -Destination (Join-Path $SharePath $f) -Force
  Say "  $f -> $SharePath" 'Green'
}
Grant-ShareAcl -Path $SharePath -ReadSids $readers -FullSids $full
Say '  Lesen dürfen nur Computerkonten und Administratoren (die Konfiguration enthält die Einladung).'

# --- 2. GPO -------------------------------------------------------------------
Step 'Gruppenrichtlinie einrichten'
$gpo = Get-GPO -Name $GpoName -ErrorAction SilentlyContinue
if ($gpo) {
  Say "  GPO '$GpoName' gibt es schon – wird aktualisiert."
} else {
  $gpo = New-GPO -Name $GpoName -Comment ("RIMPERIO-Agent automatisch installieren (Startskript $scriptUnc). " +
    "Angelegt mit Deploy-RimperioGpo.ps1 am $(Get-Date -Format 'yyyy-MM-dd').")
  Say "  GPO '$GpoName' angelegt ($($gpo.Id))." 'Green'
}
$gpo.GpoStatus = 'UserSettingsDisabled'

if (-not $NoWaitForNetwork) {
  # "Beim Neustart des Computers und bei der Anmeldung immer auf das Netzwerk warten"
  Set-GPRegistryValue -Guid $gpo.Id -Key 'HKLM\Software\Policies\Microsoft\Windows NT\CurrentVersion\Winlogon' `
    -ValueName 'SyncForegroundPolicy' -Type DWord -Value 1 | Out-Null
  # "Wartezeit für Richtlinienverarbeitung beim Systemstart": 60 s (WLAN, langsame Leitungen)
  Set-GPRegistryValue -Guid $gpo.Id -Key 'HKLM\Software\Policies\Microsoft\Windows\System' `
    -ValueName 'GpNetworkStartTimeoutPolicyValue' -Type DWord -Value 60 | Out-Null
  Say '  Auf das Netzwerk warten: ein (Startskript läuft erst mit Netz).' 'Green'
}

# Startskript: scripts.ini (UTF-16) im SYSVOL der GPO, dazu Erweiterung und Version im AD.
$gpoPath = "\\$dns\SYSVOL\$dns\Policies\{$($gpo.Id)}"
$scriptsDir = Join-Path $gpoPath 'Machine\Scripts'
New-Item -ItemType Directory -Path (Join-Path $scriptsDir 'Startup') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $scriptsDir 'Shutdown') -Force | Out-Null
$ini = "`r`n[Startup]`r`n" +
       "0CmdLine=powershell.exe`r`n" +
       "0Parameters=-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scriptUnc`"`r`n"
$iniPath = Join-Path $scriptsDir 'scripts.ini'
if (Test-Path $iniPath) { (Get-Item $iniPath -Force).Attributes = 'Normal' }
[IO.File]::WriteAllText($iniPath, $ini, [Text.Encoding]::Unicode)
(Get-Item $iniPath -Force).Attributes = 'Hidden'

$gpoDn = "CN={$($gpo.Id)},CN=Policies,CN=System,$($domain.DistinguishedName)"
$adGpo = Get-ADObject -Identity $gpoDn -Properties versionNumber, gPCMachineExtensionNames
$ext = Merge-ExtensionNames ([string]$adGpo.gPCMachineExtensionNames) $ScriptsCse $ScriptsTool

$gptPath = Join-Path $gpoPath 'GPT.INI'
$gpt = if (Test-Path $gptPath) { @(Get-Content -Path $gptPath) } else { @('[General]') }
$fileVersion = 0
foreach ($line in $gpt) { if ($line -match '^\s*Version\s*=\s*(\d+)') { $fileVersion = [int]$Matches[1] } }
$current = [Math]::Max([int]$adGpo.versionNumber, $fileVersion)
# Obere 16 Bit: Benutzer, untere 16 Bit: Computer - der Computerteil zaehlt hoch.
$user = $current -shr 16
$machine = ($current -band 0xFFFF) + 1
$newVersion = ($user -shl 16) -bor $machine
if (@($gpt | Where-Object { $_ -match '^\s*Version\s*=' }).Count -gt 0) {
  $gpt = @($gpt | ForEach-Object { if ($_ -match '^\s*Version\s*=') { "Version=$newVersion" } else { $_ } })
} else {
  $gpt += "Version=$newVersion"
}
Set-Content -Path $gptPath -Value $gpt -Encoding Ascii
Set-ADObject -Identity $gpoDn -Replace @{ versionNumber = $newVersion; gPCMachineExtensionNames = $ext }
Say "  Startskript: powershell.exe -File $scriptUnc" 'Green'
Say "  Version $newVersion"

# --- 3. Sicherheitsfilter -----------------------------------------------------
if ($ComputerGroup) {
  Step "Nur für die Gruppe '$ComputerGroup'"
  $grp = Get-ADGroup -Identity $ComputerGroup
  Set-GPPermission -Guid $gpo.Id -TargetName $grp.SamAccountName -TargetType Group -PermissionLevel GpoApply | Out-Null
  # "Authentifizierte Benutzer" nur noch lesen (Name je nach Sprache - per SID).
  $authName = ((New-Object Security.Principal.SecurityIdentifier 'S-1-5-11').Translate(
      [Security.Principal.NTAccount]).Value -split '\\')[-1]
  Set-GPPermission -Guid $gpo.Id -TargetName $authName -TargetType Group -PermissionLevel GpoRead -Replace | Out-Null
  Say "  Anwenden: $($grp.Name); $authName dürfen nur noch lesen." 'Green'
}

# --- 4. Verknüpfen ------------------------------------------------------------
Step 'Mit OUs verknüpfen'
if ($LinkOU.Count -eq 0 -and -not $NonInteractive) {
  $ous = @(Get-ADOrganizationalUnit -Filter * | Sort-Object DistinguishedName)
  for ($i = 0; $i -lt $ous.Count; $i++) { Say ('  {0,3}  {1}' -f ($i + 1), $ous[$i].DistinguishedName) }
  Say '    0  nicht verknüpfen (später in der Gruppenrichtlinienverwaltung)'
  $answer = Read-Host 'Nummern der OUs (z. B. 3,5)'
  foreach ($n in ($answer -split '[,; ]+' | Where-Object { $_ -match '^\d+$' })) {
    $idx = [int]$n
    if ($idx -ge 1 -and $idx -le $ous.Count) { $LinkOU += $ous[$idx - 1].DistinguishedName }
  }
}
if ($LinkOU.Count -eq 0) {
  Say "  Nicht verknüpft. In der Gruppenrichtlinienverwaltung die GPO '$GpoName' auf die OUs ziehen." 'Yellow'
}
foreach ($t in $LinkOU) {
  $dn = Resolve-OU $t
  $inh = Get-GPInheritance -Target $dn
  if ($inh.GpoLinks | Where-Object { $_.GpoId -eq $gpo.Id }) {
    Say "  $dn – schon verknüpft."
  } else {
    New-GPLink -Guid $gpo.Id -Target $dn -LinkEnabled Yes | Out-Null
    Say "  $dn – verknüpft." 'Green'
  }
}

# --- Fertig -------------------------------------------------------------------
Step 'Fertig'
Say "Beim nächsten Neustart installiert sich der Agent auf jedem Rechner, für den die GPO gilt,"
Say "und erscheint in RIMPERIO unter Geräte → Rechner (Standort: $(if ((Get-ConfigValue $cfg 'site_from_ad' $false)) { 'AD-Standort' } else { Get-ConfigValue $cfg 'site' 'Standard' }))."
Say ''
Say 'Einen Rechner gleich testen (dort als Administrator):'
Say "  gpupdate /force; powershell -ExecutionPolicy Bypass -File `"$scriptUnc`""
Say 'Protokoll auf dem Rechner: C:\ProgramData\RIMPERIO-GPO\gpo-install.log, Ereignisanzeige → Anwendung, Quelle „RIMPERIO GPO“.'
$exp = [string](Get-ConfigValue $cfg 'invite_expires' '')
if ($exp) { Say "Die Einladung im Paket gilt bis $exp – danach ein neues Paket aus RIMPERIO laden und dieses Skript erneut ausführen." 'Yellow' }
