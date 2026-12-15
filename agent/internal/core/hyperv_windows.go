//go:build windows

// ---------------------------------------------------------------------------
// Datei:        hyperv_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.15.12.00.00
//
// Beschreibung: Hyper-V unter Windows: erkennt die Rolle (vmms.exe), liest
//               per PowerShell (Hyper-V-Modul, CIM, Failover-Cluster) Host,
//               Knoten, VMs samt Prüfpunkten, Platten, Netz und Replikation,
//               Volumes und CSV, Switches und die Fehler der
//               Hyper-V-Ereignisprotokolle. Das Skript geht als
//               -EncodedCommand (keine Probleme mit Anführungszeichen) und
//               schreibt UTF-8 (Umlaute in VM-Namen). Der Dienst läuft als
//               SYSTEM und darf alles lesen.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"path/filepath"
	"time"
)

const hypervScript = `
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function Iso($d) { if ($d) { try { return ([datetime]$d).ToUniversalTime().ToString('o') } catch {} }; return '' }
$errs = New-Object System.Collections.ArrayList
$svc = Get-Service vmms -ErrorAction SilentlyContinue
$res = [ordered]@{ present = [bool]$svc; name = [string]$env:COMPUTERNAME; service = [string]$svc.Status }
if ($svc -and -not (Get-Command Get-VM -ErrorAction SilentlyContinue)) {
  $res.error = 'PowerShell-Modul für Hyper-V fehlt – Feature Hyper-V-Modul für Windows PowerShell (RSAT-Hyper-V-Tools) nachinstallieren.'
} elseif ($svc) {
  $vmhost = Get-VMHost
  $os = Get-CimInstance Win32_OperatingSystem
  $res.os = ([string]$os.Caption + ' ' + [string]$os.Version).Trim()
  $res.vmpath = [string]$vmhost.VirtualMachinePath
  $res.vhdpath = [string]$vmhost.VirtualHardDiskPath
  $res.cpus = [int]$vmhost.LogicalProcessorCount
  $res.memtotal = [int64]$vmhost.MemoryCapacity
  if (-not $res.memtotal) { $res.memtotal = [int64]$os.TotalVisibleMemorySize * 1024 }
  $res.memfree = [int64]$os.FreePhysicalMemory * 1024
  $res.uptime = [int64]((Get-Date) - $os.LastBootUpTime).TotalSeconds
  $lp = Get-CimInstance Win32_PerfFormattedData_HvStats_HyperVHypervisorLogicalProcessor | Where-Object { $_.Name -eq '_Total' } | Select-Object -First 1
  $res.cpu = $null
  if ($lp) { $res.cpu = [double]$lp.PercentTotalRunTime }
  $res.cluster = ''
  $res.nodes = @()
  $res.csvs = @()
  $clus = Get-Service ClusSvc -ErrorAction SilentlyContinue
  if ($clus -and [string]$clus.Status -eq 'Running' -and (Get-Command Get-ClusterNode -ErrorAction SilentlyContinue)) {
    $res.cluster = [string](Get-Cluster).Name
    $res.nodes = @(Get-ClusterNode | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; state = [string]$_.State } })
    $res.csvs = @(Get-ClusterSharedVolume | ForEach-Object {
      $c = $_
      $p = $c.SharedVolumeInfo | Select-Object -First 1
      [pscustomobject]@{ name = [string]$c.Name; state = [string]$c.State; owner = [string]$c.OwnerNode.Name
        path = [string]$p.FriendlyVolumeName; size = [int64]$p.Partition.Size; free = [int64]$p.Partition.FreeSpace }
    })
  }
  $repl = @{}
  foreach ($r in @(Get-VMReplication)) { $repl[[string]$r.VMName] = $r }
  $res.vms = @(Get-VM | ForEach-Object {
    $v = $_
    $r = $repl[[string]$v.Name]
    $rp = $null
    if ($r) {
      $rp = [pscustomobject]@{ state = [string]$r.State; health = [string]$r.Health; mode = [string]$r.Mode
        primary = [string]$r.PrimaryServer; replica = [string]$r.ReplicaServer; last = (Iso $r.LastReplicationTime) }
    }
    $cps = @($v | Get-VMSnapshot | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; created = (Iso $_.CreationTime); kind = [string]$_.SnapshotType } })
    $disks = @($v.HardDrives | ForEach-Object {
      $d = $_
      $vhd = $null
      $type = ''
      if ($d.Path) { $vhd = Get-VHD -Path $d.Path }
      if ($vhd) { $type = [string]$vhd.VhdType } elseif ($d.DiskNumber -ne $null) { $type = 'PassThrough' }
      [pscustomobject]@{ name = ('{0} {1}:{2}' -f $d.ControllerType, $d.ControllerNumber, $d.ControllerLocation)
        path = [string]$d.Path; type = $type; size = [int64]$vhd.Size; used = [int64]$vhd.FileSize; parent = [string]$vhd.ParentPath }
    })
    $nets = @($v.NetworkAdapters | ForEach-Object {
      [pscustomobject]@{ name = [string]$_.Name; switch = [string]$_.SwitchName; mac = [string]$_.MacAddress
        ips = @($_.IPAddresses | ForEach-Object { [string]$_ }); status = (@($_.Status | ForEach-Object { [string]$_ }) -join ',') }
    })
    [pscustomobject]@{
      id = [string]$v.VMId; name = [string]$v.Name; node = [string]$v.ComputerName
      state = [string]$v.State; status = [string]$v.Status
      cpu = [double]$v.CPUUsage; cpus = [int]$v.ProcessorCount
      mem = [int64]$v.MemoryAssigned; memdemand = [int64]$v.MemoryDemand
      memstartup = [int64]$v.MemoryStartup; memmax = [int64]$v.MemoryMaximum
      dynamic = [bool]$v.DynamicMemoryEnabled; uptime = [double]$v.Uptime.TotalSeconds
      heartbeat = [string]$v.Heartbeat; integration = [string]$v.IntegrationServicesState
      generation = [int]$v.Generation; version = [string]$v.Version
      clustered = [bool]$v.IsClustered; autostart = [string]$v.AutomaticStartAction
      repl = $rp; checkpoints = $cps; disks = $disks; nets = $nets
    }
  })
  $res.volumes = @(Get-CimInstance Win32_Volume -Filter 'DriveType=3' | Where-Object { $_.Capacity -gt 0 -and ($_.DriveLetter -or ([string]$_.Name) -like '*ClusterStorage*') } | ForEach-Object {
    [pscustomobject]@{ name = [string]$_.Name; label = [string]$_.Label; size = [int64]$_.Capacity; free = [int64]$_.FreeSpace }
  })
  $res.switches = @(Get-VMSwitch | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; type = [string]$_.SwitchType; adapter = [string]$_.NetAdapterInterfaceDescription } })
  $logs = @(Get-WinEvent -ListLog 'Microsoft-Windows-Hyper-V-VMMS-Admin','Microsoft-Windows-Hyper-V-Worker-Admin','Microsoft-Windows-Hyper-V-High-Availability-Admin' -ErrorAction SilentlyContinue | ForEach-Object { $_.LogName })
  $res.events = @()
  if ($logs.Count -gt 0) {
    $res.events = @(Get-WinEvent -FilterHashtable @{ LogName = $logs; Level = 1,2; StartTime = (Get-Date).AddHours(-24) } -MaxEvents 25 -ErrorAction SilentlyContinue | ForEach-Object {
      [pscustomobject]@{ time = (Iso $_.TimeCreated); level = [int]$_.Level; source = [string]$_.ProviderName; id = [int]$_.Id
        message = (([string]$_.Message) -replace '\s+', ' ') }
    })
  }
}
$res.errors = @($errs)
$res | ConvertTo-Json -Depth 8 -Compress
`

// hypervisorPresent: Ist die Hyper-V-Rolle installiert? Billig (eine Datei),
// damit gewöhnliche Rechner gar kein PowerShell dafür starten.
func hypervisorPresent() bool {
	root := os.Getenv("SystemRoot")
	if root == "" {
		root = `C:\Windows`
	}
	_, err := os.Stat(filepath.Join(root, "System32", "vmms.exe"))
	return err == nil
}

func collectHypervisor() *HvReport {
	out, err := runTool(4*time.Minute, "powershell.exe", "-NoProfile", "-NonInteractive",
		"-ExecutionPolicy", "Bypass", "-EncodedCommand", encodePowerShell(hypervScript))
	r, perr := ParseHyperV(out)
	if perr == ErrNoHyperV {
		return nil
	}
	if perr != nil {
		msg := "Hyper-V nicht lesbar: " + perr.Error()
		if err != nil {
			msg += " (" + err.Error() + ")"
		}
		r.Errors = append(r.Errors, truncate(msg, 300))
		if host, herr := os.Hostname(); herr == nil {
			r.Name = host
		}
	}
	return &r
}
