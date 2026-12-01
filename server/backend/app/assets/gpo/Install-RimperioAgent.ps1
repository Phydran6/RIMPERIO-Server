<#
  Datei:        Install-RimperioAgent.ps1
  Projekt:      RIMPERIO - Agent per Active Directory / Gruppenrichtlinie
  Autor:        Phydran6
  Version:      2026.12.01.10.00.00
  Changelog:    docs/changelog/agents.md

  Beschreibung: Computer-Startskript der GPO "RIMPERIO Agent". Laeuft bei jedem
                Start des Rechners als SYSTEM, bevor sich jemand anmeldet, und
                sorgt dafuer, dass der RIMPERIO-Agent installiert ist und laeuft:

                  * kein Agent da       -> MSI aus der Freigabe installieren
                                           (Server, Einladung, Standort aus
                                           rimperio-gpo.json daneben),
                  * aelterer Agent da   -> per MSI aktualisieren ("upgrade": true),
                  * Dienst angehalten   -> wieder starten (ausser er ist deaktiviert),
                  * sonst               -> nichts tun (dauert Millisekunden).

                Protokoll: C:\ProgramData\RIMPERIO-GPO\gpo-install.log und die
                Ereignisanzeige (Anwendung, Quelle "RIMPERIO GPO").

  Aufruf:       von der GPO (Computerkonfiguration -> Skripts -> Starten), oder
                von Hand zum Testen (als Administrator):
                  powershell -ExecutionPolicy Bypass -File \\domain\NETLOGON\RIMPERIO\Install-RimperioAgent.ps1

  Voraussetzung: Windows PowerShell 5.1 (Windows 10 / Server 2016 und neuer).
#>
[CmdletBinding()]
param(
  # Konfiguration; Standard: rimperio-gpo.json neben diesem Skript.
  [string]$ConfigPath = '',
  # Nur anzeigen, was passieren wuerde.
  [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$ServiceName = 'rimperio-agent'
$RegKey      = 'HKLM:\SOFTWARE\RIMPERIO\Agent'
# Eigener Ordner: C:\ProgramData\RIMPERIO verwaltet der Agent selbst und setzt dort
# beim ersten Start die Rechte neu - msiexec verlor dabei mitten in der
# Installation sein Protokoll (Exitcode 1622).
$DataDir     = Join-Path $env:ProgramData 'RIMPERIO-GPO'
$LogFile     = Join-Path $DataDir 'gpo-install.log'
$EventSource = 'RIMPERIO GPO'

if (-not $ConfigPath) { $ConfigPath = Join-Path $PSScriptRoot 'rimperio-gpo.json' }

function Write-Log {
  param([string]$Text, [ValidateSet('INFORMATION', 'WARNING', 'ERROR')][string]$Level = 'INFORMATION', [int]$Id = 100)
  $line = '{0:yyyy-MM-dd HH:mm:ss} {1,-11} {2}' -f (Get-Date), $Level, $Text
  Write-Host $line
  try {
    if (-not (Test-Path $DataDir)) { New-Item -ItemType Directory -Path $DataDir -Force | Out-Null }
    # Klein halten: ueber 1 MB wird die alte Datei zu .old.
    if ((Test-Path $LogFile) -and (Get-Item $LogFile).Length -gt 1MB) {
      Move-Item $LogFile "$LogFile.old" -Force
    }
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
  } catch { }
  try {
    # eventcreate legt die Quelle beim ersten Mal selbst an (IDs 1..1000).
    $msg = if ($Text.Length -gt 1000) { $Text.Substring(0, 1000) } else { $Text }
    & "$env:SystemRoot\System32\eventcreate.exe" /L APPLICATION /SO $EventSource /T $Level /ID $Id /D $msg 2>&1 | Out-Null
  } catch { }
}

function Get-MsiProperty {
  # Liest eine Eigenschaft (z. B. ProductVersion) direkt aus der .msi.
  param([string]$Path, [string]$Name)
  $installer = New-Object -ComObject WindowsInstaller.Installer
  $db = $installer.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $installer, @($Path, 0))
  $view = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db,
    @("SELECT Value FROM Property WHERE Property = '$Name'"))
  $view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, $null) | Out-Null
  $record = $view.GetType().InvokeMember('Fetch', 'InvokeMethod', $null, $view, $null)
  $value = $null
  if ($record) { $value = $record.GetType().InvokeMember('StringData', 'GetProperty', $null, $record, @(1)) }
  $view.GetType().InvokeMember('Close', 'InvokeMethod', $null, $view, $null) | Out-Null
  foreach ($o in @($record, $view, $db, $installer)) {
    if ($o) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($o) }
  }
  return $value
}

function ConvertTo-Version([string]$Text) {
  $v = $null
  if ($Text -and [version]::TryParse(($Text -replace '[^0-9.].*$', ''), [ref]$v)) { return $v }
  return $null
}

function Get-InstalledAgent {
  # Liefert @{ Service; ProductCode; Version } - Version nur bei MSI-Installation.
  $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
  $pc = $null
  $ver = $null
  if (Test-Path $RegKey) {
    $pc = (Get-ItemProperty -Path $RegKey -ErrorAction SilentlyContinue).ProductCode
  }
  if ($pc) {
    $arp = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$pc"
    if (Test-Path $arp) { $ver = (Get-ItemProperty -Path $arp).DisplayVersion }
  }
  return @{ Service = $svc; ProductCode = $pc; Version = $ver }
}

function Get-AdSiteName {
  try { return [System.DirectoryServices.ActiveDirectory.ActiveDirectorySite]::GetComputerSite().Name } catch { }
  try {
    $out = & "$env:SystemRoot\System32\nltest.exe" /dsgetsite 2>$null
    if ($LASTEXITCODE -eq 0 -and $out) { return ($out | Select-Object -First 1).Trim() }
  } catch { }
  return $null
}

function Format-MsiValue([string]$Value) {
  # msiexec: Werte mit Leerzeichen in "..."; ein " im Wert hat dort nichts zu suchen.
  return '"' + ($Value -replace '"', '') + '"'
}

function Invoke-Msi {
  param([string]$Source, [hashtable]$Properties, [string]$Action)
  # Lokal kopieren: msiexec braucht die Datei waehrend der ganzen Installation,
  # eine kurze Netzunterbrechung waehrend des Starts soll nicht stoeren.
  $work = $DataDir
  $local = Join-Path $work 'rimperio-agent.msi'
  $msiLog = Join-Path $DataDir "gpo-msi-$Action.log"
  $msiArgs = @('/i', (Format-MsiValue $local))
  foreach ($k in $Properties.Keys) { $msiArgs += ('{0}={1}' -f $k, (Format-MsiValue $Properties[$k])) }
  $msiArgs += @('/qn', '/norestart', '/l*v', (Format-MsiValue $msiLog))
  $shown = ($msiArgs -join ' ') -replace 'SECRET="[^"]*"', 'SECRET="***"'
  Write-Log "msiexec $shown"
  if ($DryRun) { return 0 }
  if (-not (Test-Path $work)) { New-Item -ItemType Directory -Path $work -Force | Out-Null }
  Copy-Item -Path $Source -Destination $local -Force
  $p = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList ($msiArgs -join ' ') -Wait -PassThru
  Remove-Item $local -Force -ErrorAction SilentlyContinue
  return $p.ExitCode
}

# -----------------------------------------------------------------------------
try {
  if (-not (Test-Path $ConfigPath)) {
    Write-Log "Konfiguration $ConfigPath nicht gefunden (oder kein Lesezugriff für das Computerkonto)." 'ERROR' 201
    exit 1
  }
  $cfg = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
  $names = @($cfg.PSObject.Properties.Name)
  $cfgValue = {
    param($Name, $Default)
    if ($names -contains $Name -and $null -ne $cfg.$Name -and "$($cfg.$Name)" -ne '') { return $cfg.$Name }
    return $Default
  }
  $server   = [string](& $cfgValue 'server' '')
  $secret   = [string](& $cfgValue 'secret' '')
  $site     = [string](& $cfgValue 'site' 'Standard')
  $siteAd   = [bool](& $cfgValue 'site_from_ad' $false)
  $insecure = [bool](& $cfgValue 'insecure' $false)
  $upgrade  = [bool](& $cfgValue 'upgrade' $true)
  $msiName  = [string](& $cfgValue 'msi' 'rimperio-agent.msi')
  $skipDc   = [bool](& $cfgValue 'skip_domain_controllers' $false)
  $msi = Join-Path (Split-Path -Parent $ConfigPath) $msiName

  if ($skipDc) {
    $role = (Get-CimInstance -ClassName Win32_ComputerSystem).DomainRole
    if ($role -ge 4) { Write-Log 'Domänencontroller – laut Konfiguration ausgelassen.'; exit 0 }
  }
  if (-not (Test-Path $msi)) {
    Write-Log "MSI $msi nicht gefunden." 'ERROR' 202
    exit 1
  }

  $have = Get-InstalledAgent
  $shareVersion = ConvertTo-Version (Get-MsiProperty -Path $msi -Name 'ProductVersion')
  $haveVersion = ConvertTo-Version $have.Version

  if ($have.Service) {
    if ($upgrade -and $have.ProductCode -and $shareVersion -and $haveVersion -and $shareVersion -gt $haveVersion) {
      Write-Log "Aktualisiere RIMPERIO-Agent $haveVersion -> $shareVersion."
      # Bei einem Major-Upgrade verlangt das MSI SERVER und SECRET erneut; die
      # vorhandene Anmeldung (agent.json) bleibt, der Schluessel wird nicht benutzt.
      $props = @{ SERVER = $server; SECRET = $secret; SITE = $site }
      if ($insecure) { $props.INSECURE = '1' }
      $code = Invoke-Msi -Source $msi -Properties $props -Action 'upgrade'
      if (Test-Path $RegKey) { Remove-ItemProperty -Path $RegKey -Name Secret -ErrorAction SilentlyContinue }
      if ($code -eq 0 -or $code -eq 3010) { Write-Log "Aktualisiert auf $shareVersion (Exitcode $code)." 'INFORMATION' 110; exit 0 }
      Write-Log "Aktualisierung fehlgeschlagen, Exitcode $code – Protokoll: $DataDir\gpo-msi-upgrade.log" 'ERROR' 210
      exit 1
    }
    $svc = $have.Service
    if ($svc.Status -ne 'Running' -and $svc.StartType -ne 'Disabled') {
      Write-Log "Dienst $ServiceName stand auf $($svc.Status) – starte ihn." 'WARNING' 120
      if (-not $DryRun) { Start-Service -Name $ServiceName }
    }
    exit 0
  }

  # --- Neu installieren ------------------------------------------------------
  if (-not $server -or -not $secret) {
    Write-Log 'In rimperio-gpo.json fehlen server oder secret.' 'ERROR' 203
    exit 1
  }
  if ($siteAd) {
    $adSite = Get-AdSiteName
    if ($adSite) { $site = $adSite } else { Write-Log "AD-Standort nicht ermittelbar – nehme '$site'." 'WARNING' 121 }
  }
  Write-Log "Installiere RIMPERIO-Agent $shareVersion (Server $server, Standort '$site')."
  $props = @{ SERVER = $server; SECRET = $secret; SITE = $site }
  if ($insecure) { $props.INSECURE = '1' }
  $code = Invoke-Msi -Source $msi -Properties $props -Action 'install'
  switch ($code) {
    0     { Write-Log 'Installiert. Der Dienst meldet sich jetzt selbst bei RIMPERIO an.' 'INFORMATION' 111; exit 0 }
    3010  { Write-Log 'Installiert (Neustart empfohlen, wird nicht erzwungen).' 'INFORMATION' 111; exit 0 }
    1618  { Write-Log 'Eine andere Installation läuft gerade – nächster Start versucht es erneut.' 'WARNING' 122; exit 0 }
    default {
      Write-Log "Installation fehlgeschlagen, Exitcode $code – Protokoll: $DataDir\gpo-msi-install.log" 'ERROR' 211
      exit 1
    }
  }
} catch {
  Write-Log "Fehler: $($_.Exception.Message)" 'ERROR' 299
  exit 1
}
