<#
  Datei:        build-msi.ps1
  Projekt:      RIMPERIO — Agent-Installer
  Autor:        Phydran6
  Version:      2026.12.02.12.10.00

  Beschreibung: Packt Agent (rimperio-agent.exe) und Tray-Programm
                (rimperio-tray.exe) in ein MSI (WiX v4). Reihenfolge beim
                Signieren: erst die .exe signieren, dann einpacken, dann das MSI
                signieren — so trägt alles eine gültige Signatur. Gebaut wird
                ein 64-Bit-Paket (-arch x64) nach "C:\Program Files\RIMPERIO Agent".

  Voraussetzung: WiX v4  ->  dotnet tool install --global wix
                 (und gebaute agent\bin\rimperio-agent.exe + rimperio-tray.exe,
                 siehe build-agent.ps1)

  Aufruf:        pwsh ./build-msi.ps1
                 pwsh ./build-msi.ps1 -Sign
#>
[CmdletBinding()]
param(
    [string]$Version,
    [switch]$Sign
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$exeNames = @("rimperio-agent.exe", "rimperio-tray.exe")
foreach ($n in $exeNames) {
    if (-not (Test-Path "$here\..\..\bin\$n")) { throw "agent\bin\$n fehlt. Zuerst build-agent.ps1 ausführen." }
}

if (-not (Get-Command wix -ErrorAction SilentlyContinue)) {
    throw "WiX v4 (wix) nicht gefunden. Installieren: dotnet tool install --global wix"
}

# MSI-Version aus der VERSION-Datei ableiten. MSI kennt nur Zahlen
# (Feld 1 und 2: 0..255, Feld 3: 0..65535):
#   SemVer 1.2.3[-rc.1]        -> 1.2.3
#   alt JJJJ.MM.TT.HH.MM.SS    -> JJ.MM.TT
# Der Wechsel 26.11.x -> 0.0.1 ist fuer Windows Installer ein Rueckschritt;
# darum erlaubt die .wxs das Ersetzen auch einer "hoeheren" Version.
if (-not $Version) {
    $v = (Get-Content "$here\..\..\..\VERSION" -Raw).Trim()
    $p = ($v -replace '[-+].*$', '').Split('.')
    if ($p.Count -ge 6) {
        $Version = ("{0}.{1}.{2}" -f ($p[0].Substring(2)), [int]$p[1], [int]$p[2])
    } else {
        if ([int]$p[0] -gt 255 -or [int]$p[1] -gt 255 -or [int]$p[2] -gt 65535) {
            throw "VERSION $v passt nicht in eine MSI-Version (max. 255.255.65535)."
        }
        $Version = ("{0}.{1}.{2}" -f [int]$p[0], [int]$p[1], [int]$p[2])
    }
}
Write-Host "MSI-Version: $Version"

# exe neben die .wxs legen (dort erwartet sie das Source-Attribut).
foreach ($n in $exeNames) {
    $exeLocal = Join-Path $here $n
    Copy-Item "$here\..\..\bin\$n" $exeLocal -Force
    # 1) exe signieren (vor dem Einpacken).
    if ($Sign) { & "$here\sign.ps1" -File $exeLocal }
}

# 2) MSI bauen.
Push-Location $here
try {
    # -arch x64: Der Agent ist ein 64-Bit-Programm. Ohne den Schalter baut WiX ein
    # 32-Bit-Paket, und ProgramFiles64Folder landet in "Program Files (x86)".
    # Ein Update ersetzt ein früheres 32-Bit-Paket trotzdem (gleicher UpgradeCode).
    wix build rimperio-agent.wxs -arch x64 -d Version=$Version -o rimperio-agent.msi
    if ($LASTEXITCODE -ne 0) { throw "wix build schlug fehl." }
}
finally { Pop-Location }

# 3) MSI signieren.
$msi = Join-Path $here "rimperio-agent.msi"
if ($Sign) { & "$here\sign.ps1" -File $msi }

Write-Host "Fertig: $msi"
