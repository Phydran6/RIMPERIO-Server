//go:build windows

// ---------------------------------------------------------------------------
// Datei:        raid_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.12.00.00
//
// Beschreibung: RAID unter Windows: Speicherplätze (Storage Spaces) über
//               PowerShell, gespiegelte/RAID-5-Volumes dynamischer Datenträger
//               über diskpart (nur wenn es dynamische Datenträger gibt) und
//               Hardware-Controller über die Werkzeuge der Hersteller. Der
//               Dienst läuft als SYSTEM — root-Fragen stellen sich nicht.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"time"
)

const winRaidScript = `
$ErrorActionPreference = 'SilentlyContinue'
$spaces = $false
$vd = @()
if (Get-Command Get-VirtualDisk -ErrorAction SilentlyContinue) {
  $spaces = $true
  $vd = @(Get-VirtualDisk | ForEach-Object {
    $v = $_
    [pscustomobject]@{
      name       = [string]$v.FriendlyName
      resiliency = [string]$v.ResiliencySettingName
      health     = [string]$v.HealthStatus
      op         = @($v.OperationalStatus | ForEach-Object { [string]$_ })
      size       = [double]$v.Size
      pool       = [string](($v | Get-StoragePool -ErrorAction SilentlyContinue | Select-Object -First 1).FriendlyName)
      disks      = @($v | Get-PhysicalDisk -ErrorAction SilentlyContinue | ForEach-Object {
        [pscustomobject]@{
          name = [string]$_.FriendlyName; serial = ([string]$_.SerialNumber).Trim()
          health = [string]$_.HealthStatus; op = @($_.OperationalStatus | ForEach-Object { [string]$_ })
          usage = [string]$_.Usage; size = [double]$_.Size
        }
      })
    }
  })
}
$jobs = @()
if (Get-Command Get-StorageJob -ErrorAction SilentlyContinue) {
  $jobs = @(Get-StorageJob | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; percent = [double]$_.PercentComplete; state = [string]$_.JobState } })
}
$ctrl = @(Get-CimInstance Win32_SCSIController | ForEach-Object { [string]$_.Name })
$dyn = @(Get-CimInstance Win32_DiskPartition | Where-Object { $_.Type -like '*Logical Disk Manager*' }).Count
[pscustomobject]@{ vdisks = $vd; jobs = $jobs; controllers = $ctrl; dynamic = $dyn; spaces = $spaces } | ConvertTo-Json -Depth 6 -Compress
`

var windowsVendorTools = map[string][]string{
	"storcli": {"storcli64.exe", "storcli.exe",
		`C:\Program Files\Broadcom\StorCLI\storcli64.exe`, `C:\Program Files\LSI\StorCLI\storcli64.exe`,
		`C:\Program Files\MegaRAID Storage Manager\StorCLI64.exe`, `C:\Program Files (x86)\MegaRAID Storage Manager\StorCLI64.exe`},
	"perccli": {"perccli64.exe", "perccli.exe",
		`C:\Program Files\Dell\SysMgt\perccli\perccli64.exe`, `C:\Program Files\Dell\perccli\perccli64.exe`},
	"megacli":  {"MegaCli64.exe", "MegaCli.exe", `C:\Program Files\MegaRAID\MegaCli\MegaCli64.exe`},
	"omreport": {"omreport.exe", `C:\Program Files\Dell\SysMgt\oma\bin\omreport.exe`},
	"ssacli": {"ssacli.exe", `C:\Program Files\Smart Storage Administrator\ssacli\bin\ssacli.exe`,
		`C:\Program Files\HP\hpssacli\bin\hpssacli.exe`, `C:\Program Files\Compaq\Hpacucli\Bin\hpacucli.exe`},
	"arcconf": {"arcconf.exe", `C:\Program Files\Adaptec\maxView Storage Manager\arcconf.exe`,
		`C:\Program Files\Microsemi\maxView Storage Manager\arcconf.exe`, `C:\Program Files\Adaptec\RemoteArcconf\arcconf.exe`},
}

func collectRaidPlatform(r *RaidReport) {
	res := Execute(PendingCommand{Shell: "powershell", Command: winRaidScript, Timeout: 180})
	arrays, ctrls, dynamic, err := ParseStorageSpaces(res.Stdout)
	if err != nil {
		r.Errors = append(r.Errors, "Speicherplätze nicht lesbar: "+truncate(res.Stderr+err.Error(), 300))
	} else {
		r.addSource("storage_spaces")
		r.Arrays = append(r.Arrays, arrays...)
	}
	if dynamic > 0 {
		if dp := diskpartVolumes(); dp != "" {
			r.addSource("dynamic_disk")
			r.Arrays = append(r.Arrays, ParseDiskpartVolumes(dp)...)
		}
	}
	outs, _ := rootOutputs(func() (map[string]string, string) { return runVendorTools(windowsVendorTools), "" })
	applyVendorOutputs(r, outs)
	seen := map[string]bool{}
	for _, c := range ctrls {
		hint, known := raidControllerHint(c)
		if !known || seen[c] || coveredBy(hint, r.Sources) {
			continue
		}
		seen[c] = true
		r.Unmonitored = append(r.Unmonitored, RaidGap{Controller: c,
			Hint: "Werkzeug " + hint + " nicht gefunden – bitte installieren, sonst bleibt ein Plattenausfall unbemerkt."})
	}
}

// diskpartVolumes liefert "list volume" von diskpart (braucht den Dienst
// "Virtueller Datenträger", läuft als SYSTEM).
func diskpartVolumes() string {
	f, err := os.CreateTemp("", "rimperio-dp-*.txt")
	if err != nil {
		return ""
	}
	defer os.Remove(f.Name())
	_, _ = f.WriteString("list volume\r\nexit\r\n")
	_ = f.Close()
	out, _ := runTool(90*time.Second, "diskpart.exe", "/s", f.Name())
	return out
}
