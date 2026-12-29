<#
  Datei:        install-agent.ps1
  Projekt:      RIMPERIO - Agent
  Autor:        Phydran6
  Version:      2026.12.29.12.00.00

  Beschreibung: Schnelle Einrichtung eines Windows-Agents ohne MSI: laedt die
                (signierte) rimperio-agent.exe, legt sie nach "Program Files\RIMPERIO
                Agent" und richtet den Dienst ein. Muss als Administrator laufen.

                Dazu kommt das Tray-Programm rimperio-tray.exe (RIMPERIO-Logo im
                Infobereich, Startmenue-Eintrag "RIMPERIO Agent", Autostart fuer
                alle Benutzer) - wie beim MSI. -NoTray laesst es weg.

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
    # Leer: aus -ExeUrl abgeleitet (rimperio-agent.exe -> rimperio-tray.exe).
    [string]$TrayUrl = "",
    [string]$InstallDir = "$env:ProgramFiles\RIMPERIO Agent",
    [switch]$Insecure,
    [switch]$KeepLogAgent,
    [switch]$NoTray,
    [switch]$AllowUnverified,
    # Pruefsummen aus dem unterschriebenen Release (nennt RIMPERIO im Befehl).
    [string]$ExeSha256 = "",
    [string]$TraySha256 = ""
)

$ErrorActionPreference = "Stop"

# Administrator?
$admin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Bitte als Administrator ausfuehren." }

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$exe = Join-Path $InstallDir "rimperio-agent.exe"

# Laedt $Url nach $Target - erst in eine Zwischendatei, die gegen die
# Pruefsumme aus dem Release (<datei>.sha256) geprueft wird; erst danach
# ersetzt sie das Programm. Fehlt sie oder passt sie nicht: Abbruch. Fuer
# aeltere Releases oder einen eigenen Spiegel: -AllowUnverified.
function Get-VerifiedFile([string]$Url, [string]$Target, [string]$Pin = "") {
    $download = "$Target.download"
    Remove-Item $download -Force -ErrorAction SilentlyContinue
    Invoke-WebRequest -Uri $Url -OutFile $download -UseBasicParsing

    $expected = $Pin.ToLower()
    if (-not $expected) { try {
        $sumText = (Invoke-WebRequest -Uri "$Url.sha256" -UseBasicParsing).Content
        if ($sumText -is [byte[]]) { $sumText = [Text.Encoding]::ASCII.GetString($sumText) }
        $expected = ($sumText.Trim() -split '\s+')[0].ToLower()
    } catch {
        if (-not $AllowUnverified) {
            Remove-Item $download -Force -ErrorAction SilentlyContinue
            throw "Zu $Url gibt es keine Pruefsumme - Installation abgebrochen (trotzdem: -AllowUnverified)."
        }
        Write-Warning "Zu $Url gibt es keine Pruefsumme - Download nicht gegengeprueft."
    } }
    if ($expected) {
        if ($expected -notmatch '^[0-9a-f]{64}$') {
            Remove-Item $download -Force -ErrorAction SilentlyContinue
            throw "Die Pruefsumme zu $Url ist unlesbar - Installation abgebrochen."
        }
        $actual = (Get-FileHash -Algorithm SHA256 $download).Hash.ToLower()
        if ($actual -ne $expected) {
            Remove-Item $download -Force -ErrorAction SilentlyContinue
            throw "Pruefsumme stimmt nicht (erwartet $expected, erhalten $actual) - Download beschaedigt oder veraendert. Installation abgebrochen."
        }
        Write-Host "Pruefsumme stimmt."
    }
    Move-Item -Force $download $Target
}

Write-Host "Lade Agent von $ExeUrl ..."
Get-VerifiedFile $ExeUrl $exe $ExeSha256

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

# Tray-Programm: Logo im Infobereich, Startmenue-Eintrag, Autostart (wie im MSI).
if (-not $NoTray) {
    if (-not $TrayUrl) { $TrayUrl = $ExeUrl -replace 'rimperio-agent\.exe$', 'rimperio-tray.exe' }
    if ($TrayUrl -eq $ExeUrl) {
        Write-Warning "Adresse des Tray-Programms unbekannt (-TrayUrl angeben) - es bleibt weg."
    } else {
        try {
            $tray = Join-Path $InstallDir "rimperio-tray.exe"
            Get-Process -Name rimperio-tray -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
            Write-Host "Lade Tray-Programm von $TrayUrl ..."
            Get-VerifiedFile $TrayUrl $tray $TraySha256
            Set-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" -Name "RIMPERIO Agent" -Value "`"$tray`""
            $lnk = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\RIMPERIO Agent.lnk"
            $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
            $sc.TargetPath = $tray
            $sc.WorkingDirectory = $InstallDir
            $sc.IconLocation = "$tray,0"
            $sc.Description = "RIMPERIO Agent"
            $sc.Save()
            Start-Process -FilePath $tray
            Write-Host "Tray-Programm eingerichtet (Startmenue: RIMPERIO Agent)."
        } catch {
            Write-Warning "Tray-Programm nicht eingerichtet: $_"
        }
    }
}

Write-Host "Fertig. Der RIMPERIO-Agent laeuft als Dienst 'rimperio-agent'."
