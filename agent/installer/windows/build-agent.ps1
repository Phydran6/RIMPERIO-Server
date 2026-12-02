<#
  Datei:        build-agent.ps1
  Projekt:      RIMPERIO — Agent-Installer
  Autor:        Phydran6
  Version:      2026.12.01.12.00.00

  Beschreibung: Baut die beiden Windows-Programme des Agents — jeweils mit
                Versions-Ressource und RIMPERIO-Logo (goversioninfo), schlank
                und getrimmt:
                  * rimperio-agent.exe  Dienst und Kommandozeile (Konsole)
                  * rimperio-tray.exe   Symbol im Infobereich (ohne Konsole,
                                        mit Manifest: asInvoker, DPI-scharf)
                Das Logo kommt aus agent\internal\brand\rimperio.ico (eine Datei
                für exe, Tray, Startmenü und MSI). Optional werden beide exe
                gleich signiert (-Sign).

  Aufruf:       pwsh ./build-agent.ps1            # nur bauen
                pwsh ./build-agent.ps1 -Sign      # bauen + signieren
#>
[CmdletBinding()]
param(
    [string]$Arch = "amd64",
    [switch]$Sign
)

$ErrorActionPreference = "Stop"
$agentRoot = (Resolve-Path "$PSScriptRoot\..\..").Path   # agent/installer/windows -> agent
$icoPath = Join-Path $agentRoot "internal\brand\rimperio.ico"

# Produktversion aus der Datei VERSION (Semantic Versioning, z. B. 0.0.1).
$agentVersion = (Get-Content "$agentRoot\..\VERSION" -Raw).Trim()

# Version für die Ressource:
#   SemVer 1.2.3[-rc.1]   -> 1.2.3.0 (Vorab-Kennung passt nicht in die Ressource)
#   alt JJJJ.MM.TT.HH.MM… -> JJJJ.MM.TT.HHMM
$p = ($agentVersion -replace '[-+].*$', '').Split('.') | ForEach-Object { [int]$_ }
if ($p.Count -ge 6) {
    $fixed = [ordered]@{ Major = $p[0]; Minor = $p[1]; Patch = $p[2]; Build = $p[3] * 100 + $p[4] }
} else {
    $fixed = [ordered]@{ Major = $p[0]; Minor = $p[1]; Patch = $p[2]; Build = 0 }
}
$verText = "{0}.{1}.{2}.{3}" -f $fixed.Major, $fixed.Minor, $fixed.Patch, $fixed.Build

# Versions-Ressource (resource.syso) für ein Programm unter cmd\<name> erzeugen.
function New-Resource([string]$cmdDir, [string]$manifest) {
    if (-not (Get-Command goversioninfo -ErrorAction SilentlyContinue)) {
        Write-Warning "goversioninfo nicht gefunden — $cmdDir ohne Versions-Ressource und Logo."
        Write-Warning "Installieren: go install github.com/josephspurrier/goversioninfo/cmd/goversioninfo@latest"
        return
    }
    Push-Location $cmdDir
    try {
        $vi = Get-Content versioninfo.json -Raw | ConvertFrom-Json
        $vi.FixedFileInfo.FileVersion = $fixed
        $vi.FixedFileInfo.ProductVersion = $fixed
        # Text-Version = numerische Version (Windows zeigt beide; SignPath prüft sie).
        $vi.StringFileInfo.ProductVersion = $verText
        $vi.StringFileInfo | Add-Member -NotePropertyName FileVersion -NotePropertyValue $verText -Force
        $viBuild = "versioninfo.build.json"
        # UTF-8 ohne BOM — Go's JSON-Parser lehnt ein BOM ab (PowerShell 5.1 schreibt sonst eins).
        [IO.File]::WriteAllText((Join-Path (Get-Location) $viBuild), ($vi | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding $false))

        $gvArgs = @('-64', '-o', 'resource.syso')
        if (Test-Path $icoPath) { $gvArgs += @('-icon', $icoPath) }
        else { Write-Warning "Logo fehlt: $icoPath" }
        if ($manifest) { $gvArgs += @('-manifest', $manifest) }
        goversioninfo @gvArgs $viBuild
        if ($LASTEXITCODE -ne 0) { throw "goversioninfo schlug fehl ($cmdDir)." }
        Write-Host "Versions-Ressource ($agentVersion) + Logo eingebettet: $cmdDir"
    }
    finally {
        Remove-Item "versioninfo.build.json" -ErrorAction SilentlyContinue
        Pop-Location
    }
}

$targets = @(
    # Dienst/Kommandozeile: Konsolenprogramm. Version auch im Programm selbst
    # (rimperio-agent version, Check-in).
    @{ Name = "rimperio-agent"; Ld = "-X github.com/Phydran6/RIMPERIO-Server/agent/internal/core.Version=$agentVersion"; Manifest = $null },
    # Tray: Windows-Programm ohne Konsolenfenster (-H windowsgui).
    @{ Name = "rimperio-tray"; Ld = "-H windowsgui -X main.version=$agentVersion"; Manifest = "rimperio-tray.manifest" }
)

$built = @()
Push-Location $agentRoot
try {
    New-Item -ItemType Directory -Force -Path "bin" | Out-Null
    foreach ($t in $targets) {
        New-Resource "cmd\$($t.Name)" $t.Manifest
        $env:GOOS = "windows"; $env:GOARCH = $Arch; $env:CGO_ENABLED = "0"
        $out = "bin\$($t.Name).exe"
        Write-Host "Baue $out ($Arch) …"
        go build -trimpath -ldflags "-s -w $($t.Ld)" -o $out "./cmd/$($t.Name)"
        if ($LASTEXITCODE -ne 0) { throw "go build schlug fehl ($($t.Name))." }
        $built += (Join-Path $agentRoot $out)
    }
}
finally {
    Remove-Item "cmd\*\resource.syso" -ErrorAction SilentlyContinue
    Pop-Location
}

$built | ForEach-Object { Write-Host "Fertig: $_" }

if ($Sign) { foreach ($f in $built) { & "$PSScriptRoot\sign.ps1" -File $f } }
