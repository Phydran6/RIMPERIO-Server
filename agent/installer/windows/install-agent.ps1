<#
  Datei:        install-agent.ps1
  Projekt:      RIMPERIO - Agent
  Autor:        Phydran6
  Version:      2026.12.01.10.00.00

  Beschreibung: Schnelle Einrichtung eines Windows-Agents ohne MSI: laedt die
                (signierte) rimperio-agent.exe, legt sie nach "Program Files\RIMPERIO
                Agent" und richtet den Dienst ein. Muss als Administrator laufen.

                Logs: Der Agent liest das Windows-Ereignisprotokoll selbst und
                schickt es an den Server - ein Agent fuer alles. Ein frueherer
                Log-Agent (geplante Aufgabe "RIMPERIOAgent" aus
                ProgramData\RIMPERIO-Agent) wird dabei abgeloest;
                -KeepLogAgent laesst ihn stehen.

  Aufruf (als Administrator):
    powershell -ExecutionPolicy Bypass -File install-agent.ps1 `
      -Server https://rmm.example.de -Secret GEHEIMNIS -Site Buero

  Oder als Einzeiler (Platzhalter ersetzen):
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/agent/installer/windows/install-agent.ps1))) `
      -Server https://rmm.example.de -Secret GEHEIMNIS
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$Secret,
    [string]$Site = "Standard",
    [string]$Description = "",
    [string]$ExeUrl = "https://github.com/Phydran6/RIMPERIO-Server/releases/latest/download/rimperio-agent.exe",
    [string]$InstallDir = "$env:ProgramFiles\RIMPERIO Agent",
    [switch]$Insecure,
    [switch]$KeepLogAgent
)

$ErrorActionPreference = "Stop"

# Administrator?
$admin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Bitte als Administrator ausfuehren." }

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$exe = Join-Path $InstallDir "rimperio-agent.exe"

Write-Host "Lade Agent von $ExeUrl ..."
# Erst in eine Zwischendatei laden und pruefen - erst danach ersetzt sie das
# Programm, das als SYSTEM laeuft.
$download = "$exe.download"
Remove-Item $download -Force -ErrorAction SilentlyContinue
Invoke-WebRequest -Uri $ExeUrl -OutFile $download -UseBasicParsing

# Pruefsumme aus dem Release (<datei>.sha256). Fehlt sie (aeltere Releases,
# eigener Spiegel): Hinweis. Passt sie nicht: Abbruch.
$expected = $null
try {
    $sumText = (Invoke-WebRequest -Uri "$ExeUrl.sha256" -UseBasicParsing).Content
    if ($sumText -is [byte[]]) { $sumText = [Text.Encoding]::ASCII.GetString($sumText) }
    $expected = ($sumText.Trim() -split '\s+')[0].ToLower()
} catch {
    Write-Warning "Zu $ExeUrl gibt es keine Pruefsumme - Download nicht gegengeprueft."
}
if ($expected) {
    if ($expected -notmatch '^[0-9a-f]{64}$') {
        Remove-Item $download -Force -ErrorAction SilentlyContinue
        throw "Die Pruefsumme zu $ExeUrl ist unlesbar - Installation abgebrochen."
    }
    $actual = (Get-FileHash -Algorithm SHA256 $download).Hash.ToLower()
    if ($actual -ne $expected) {
        Remove-Item $download -Force -ErrorAction SilentlyContinue
        throw "Pruefsumme stimmt nicht (erwartet $expected, erhalten $actual) - Download beschaedigt oder veraendert. Installation abgebrochen."
    }
    Write-Host "Pruefsumme stimmt."
}
Move-Item -Force $download $exe

# Hinweis zur Signatur (nur informativ).
$sig = Get-AuthenticodeSignature $exe
if ($sig.Status -ne "Valid") {
    Write-Warning "Die heruntergeladene Datei ist nicht gueltig signiert (Status: $($sig.Status))."
    Write-Warning "Das kann von SmartScreen/Defender beanstandet werden - siehe agent/installer/README.md."
} else {
    Write-Host "Signatur gueltig: $($sig.SignerCertificate.Subject)"
}

$arguments = @("setup", "-server", $Server, "-secret", $Secret, "-site", $Site)
if ($Description) { $arguments += @("-desc", $Description) }
if ($Insecure) { $arguments += "-insecure" }

# Frueheren Log-Agent abloesen: sonst kaemen die Ereignisse doppelt an (der
# Agent schweigt, solange er ihn findet).
$legacyDir = Join-Path $env:ProgramData "RIMPERIO-Agent"
$legacyTask = Get-ScheduledTask -TaskName "RIMPERIOAgent" -ErrorAction SilentlyContinue
if (($legacyTask -or (Test-Path (Join-Path $legacyDir "RIMPERIOAgent.ps1"))) -and -not $KeepLogAgent) {
    Write-Host "Loese den frueheren Log-Agent ab (der Agent liest das Ereignisprotokoll jetzt selbst) ..."
    if ($legacyTask) {
        try { Stop-ScheduledTask -TaskName "RIMPERIOAgent" -ErrorAction SilentlyContinue } catch {}
        try { Unregister-ScheduledTask -TaskName "RIMPERIOAgent" -Confirm:$false -ErrorAction Stop } catch {
            Write-Warning "Aufgabe RIMPERIOAgent liess sich nicht entfernen: $_"
        }
    }
    # Programm und Konfiguration (mit Log-Schluessel) entfernen.
    Remove-Item -Force -ErrorAction SilentlyContinue `
        (Join-Path $legacyDir "RIMPERIOAgent.ps1"), (Join-Path $legacyDir "config.json")
} elseif ($legacyTask) {
    Write-Warning "Der fruehere Log-Agent bleibt (-KeepLogAgent). Solange es ihn gibt, schickt der Agent selbst keine Logs."
}

Write-Host "Richte Dienst ein ..."
& $exe @arguments
if ($LASTEXITCODE -ne 0) { throw "Einrichtung schlug fehl ($LASTEXITCODE)." }

Write-Host "Fertig. Der RIMPERIO-Agent laeuft als Dienst 'rimperio-agent'."
