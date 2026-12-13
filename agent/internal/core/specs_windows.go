//go:build windows

// ---------------------------------------------------------------------------
// Datei:        specs_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.13.20.00.00
//
// Beschreibung: Specs und Hardware-Zustand unter Windows (läuft als SYSTEM).
//
//               Specs:   CIM (Win32_ComputerSystem, BIOS, BaseBoard,
//                        Processor, PhysicalMemory …), Get-NetAdapter,
//                        Aktivierung, Domäne/Entra ID, Virenschutz
//                        (SecurityCenter2 bzw. Defender), TPM, Secure Boot,
//                        BitLocker, Firewall; Sicherheitsprüfungen (SMBv1,
//                        RDP/NLA, UAC, Auto-Anmeldung, Gastkonto, Virenschutz,
//                        Firewall, Windows Update, Neustart, BitLocker).
//               Platten: Get-PhysicalDisk mit Zuverlässigkeitszählern und
//                        SMART-Vorhersage (MSStorageDriver_FailurePredictStatus).
//               Zustand: WHEA-Logger (Speicher, CPU, PCIe), Speicherdiagnose,
//                        Bluescreens, unerwartete Neustarts, Geräte mit
//                        Fehlercode (Treiberprobleme), Plattenfehler im
//                        System-Log.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"strings"
	"sync"
	"time"
)

const winSpecsScript = `
$ErrorActionPreference = 'SilentlyContinue'
function S($v) { if ($null -eq $v) { '' } else { ([string]$v).Trim() } }
function D($v) { if ($v -is [datetime]) { $v.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') } else { '' } }
$cs  = Get-CimInstance Win32_ComputerSystem
$bios = Get-CimInstance Win32_BIOS
$bb  = Get-CimInstance Win32_BaseBoard | Select-Object -First 1
$en  = Get-CimInstance Win32_SystemEnclosure | Select-Object -First 1
$os  = Get-CimInstance Win32_OperatingSystem
$cv  = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$r = [ordered]@{}
$r.manufacturer = S $cs.Manufacturer
$r.model = S $cs.Model
$r.serial = S $bios.SerialNumber
$r.sku = S $cs.SystemSKUNumber
$r.chassis_type = [int]($en.ChassisTypes | Select-Object -First 1)
$r.bios = [ordered]@{ vendor = S $bios.Manufacturer; version = S $bios.SMBIOSBIOSVersion; date = (D $bios.ReleaseDate); mode = S $env:firmware_type }
$r.board = [ordered]@{ manufacturer = S $bb.Manufacturer; product = S $bb.Product; version = S $bb.Version; serial = S $bb.SerialNumber }
$r.cpus = @(Get-CimInstance Win32_Processor | ForEach-Object { [ordered]@{ name = S $_.Name; socket = S $_.SocketDesignation; cores = [int]$_.NumberOfCores; threads = [int]$_.NumberOfLogicalProcessors; max_mhz = [int]$_.MaxClockSpeed } })
$arr = @(Get-CimInstance Win32_PhysicalMemoryArray | Where-Object { $_.Use -eq 3 })
$ecc = @($arr | Where-Object { $_.MemoryErrorCorrection -ge 4 }).Count -gt 0
$r.memory_slots = [int](($arr | Measure-Object MemoryDevices -Sum).Sum)
$r.memory_max_gb = [int]((($arr | Measure-Object MaxCapacityEx -Sum).Sum) / 1MB)
$types = @{ 20 = 'DDR'; 21 = 'DDR2'; 24 = 'DDR3'; 26 = 'DDR4'; 27 = 'LPDDR'; 28 = 'LPDDR2'; 29 = 'LPDDR3'; 30 = 'LPDDR4'; 34 = 'DDR5'; 35 = 'LPDDR5' }
$forms = @{ 8 = 'DIMM'; 12 = 'SODIMM' }
$r.memory = @(Get-CimInstance Win32_PhysicalMemory | ForEach-Object {
  $sp = [int]$_.ConfiguredClockSpeed; if ($sp -eq 0) { $sp = [int]$_.Speed }
  [ordered]@{ slot = (S $_.DeviceLocator); size_mb = [int]($_.Capacity / 1MB); type = S $types[[int]$_.SMBIOSMemoryType]; speed_mhz = $sp
    manufacturer = S $_.Manufacturer; part_number = S $_.PartNumber; serial = S $_.SerialNumber; form_factor = S $forms[[int]$_.FormFactor]; ecc = $ecc } })
$r.gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { [ordered]@{ name = S $_.Name; driver_version = S $_.DriverVersion; driver_date = (D $_.DriverDate); memory_mb = [int]([uint64]$_.AdapterRAM / 1MB) } })
$r.nics = @(Get-NetAdapter -Physical | ForEach-Object {
  $ips = @(Get-NetIPAddress -InterfaceIndex $_.ifIndex | Where-Object { $_.IPAddress -notlike 'fe80*' } | ForEach-Object { S $_.IPAddress })
  [ordered]@{ name = S $_.Name; description = S $_.InterfaceDescription; mac = (S $_.MacAddress).Replace('-', ':').ToLower(); speed_mbps = [int]([uint64]$_.Speed / 1000000); up = ($_.Status -eq 'Up'); ips = $ips; driver = S $_.DriverVersionString } })
$build = S $os.BuildNumber; if ($cv.UBR) { $build = $build + '.' + $cv.UBR }
$act = ''
$lic = Get-CimInstance SoftwareLicensingProduct -Filter "PartialProductKey IS NOT NULL AND ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f'" | Select-Object -First 1
if ($lic) { $act = @{ 0 = 'nicht lizenziert'; 1 = 'aktiviert'; 2 = 'Kulanzzeit'; 3 = 'Kulanzzeit'; 4 = 'nicht echt'; 5 = 'Benachrichtigung'; 6 = 'Kulanzzeit' }[[int]$lic.LicenseStatus] }
$r.os = [ordered]@{ name = S $os.Caption; version = (S $cv.DisplayVersion); build = $build; kernel = S $os.Version; arch = S $os.OSArchitecture
  install_date = (D $os.InstallDate); last_boot = (D $os.LastBootUpTime); activation = $act; timezone = S (Get-TimeZone).Id }
if ($cs.PartOfDomain) { $r.domain = S $cs.Domain } else {
  $r.domain = 'Arbeitsgruppe ' + (S $cs.Workgroup)
  $ds = & dsregcmd.exe /status 2>$null
  if ($ds -match 'AzureAdJoined\s*:\s*YES') { $t = ($ds | Select-String 'TenantName\s*:\s*(.+)').Matches; $r.domain = 'Entra ID' + $(if ($t) { ' (' + $t[0].Groups[1].Value.Trim() + ')' } else { '' }) } }
$u = @(Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" | ForEach-Object { $o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner; if ($o.User) { $o.Domain + '\' + $o.User } } | Sort-Object -Unique)
if ($u.Count -eq 0 -and $cs.UserName) { $u = @(S $cs.UserName) }
$r.users = $u
$sec = [ordered]@{}
$av = @(Get-CimInstance -Namespace root\SecurityCenter2 AntiVirusProduct | ForEach-Object {
  $st = [int]$_.productState; $on = (($st -shr 12) -band 0xF) -in 1, 3; $cur = (($st -shr 4) -band 0xF) -eq 0
  (S $_.displayName) + ' (' + $(if ($on) { 'an' } else { 'aus' }) + ', ' + $(if ($cur) { 'aktuell' } else { 'veraltet' }) + ')' })
if ($av.Count -eq 0) { $mp = Get-MpComputerStatus; if ($mp) { $av = @('Microsoft Defender (' + $(if ($mp.AntivirusEnabled) { 'an' } else { 'aus' }) + ', Signaturen ' + [int]$mp.AntivirusSignatureAge + ' Tage alt)') } }
$sec.antivirus = $av
$tpm = Get-CimInstance -Namespace root\cimv2\security\microsofttpm Win32_Tpm
if ($tpm) { $sec.tpm = ((S $tpm.SpecVersion) -split ',')[0].Trim() + $(if ($tpm.IsEnabled_InitialValue -and $tpm.IsActivated_InitialValue) { ' bereit' } else { ' nicht aktiv' }) } else { $sec.tpm = 'keins' }
try { $sec.secure_boot = [bool](Confirm-SecureBootUEFI) } catch { }
$sec.encryption = @(Get-CimInstance -Namespace root\cimv2\security\microsoftvolumeencryption Win32_EncryptableVolume | Where-Object { $_.DriveLetter } | ForEach-Object {
  (S $_.DriveLetter) + ' BitLocker ' + @{ 0 = 'aus'; 1 = 'an'; 2 = 'unbekannt' }[[int]$_.ProtectionStatus] })
$sec.firewall = (@(Get-NetFirewallProfile | ForEach-Object { (S $_.Name) + ' ' + $(if ($_.Enabled) { 'an' } else { 'aus' }) }) -join ', ')
$ck = New-Object System.Collections.ArrayList
function Chk($key, $title, $ok, $sev, $detail) { [void]$ck.Add([ordered]@{ key = $key; title = $title; ok = [bool]$ok; severity = $sev; detail = [string]$detail }) }
$smb = Get-SmbServerConfiguration
if ($smb) { Chk 'smb1' 'SMBv1 abgeschaltet' (-not $smb.EnableSMB1Protocol) 'high' $(if ($smb.EnableSMB1Protocol) { 'SMBv1 ist an (WannaCry & Co.)' } else { '' }) }
$ts = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$rdpOn = $ts -and [int]$ts.fDenyTSConnections -eq 0
$nla = [int](Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp').UserAuthentication
Chk 'rdp_nla' 'Remotedesktop nur mit NLA' ((-not $rdpOn) -or $nla -eq 1) 'high' $(if (-not $rdpOn) { 'Remotedesktop aus' } elseif ($nla -ne 1) { 'Remotedesktop an, ohne Netzwerkebenen-Authentifizierung' } else { 'Remotedesktop an, mit NLA' })
$pol = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
Chk 'uac' 'Benutzerkontensteuerung (UAC) an' ($null -eq $pol.EnableLUA -or [int]$pol.EnableLUA -ne 0) 'high' ''
$wl = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
$auto = [string]$wl.AutoAdminLogon -eq '1'
Chk 'autologon' 'Keine automatische Anmeldung' (-not $auto) $(if ($wl.DefaultPassword) { 'high' } else { 'medium' }) $(if ($auto) { 'Anmeldung als ' + [string]$wl.DefaultUserName + $(if ($wl.DefaultPassword) { ', Passwort im Klartext in der Registry' } else { '' }) } else { '' })
$guest = Get-CimInstance Win32_UserAccount -Filter "LocalAccount=True AND SID LIKE '%-501'" | Select-Object -First 1
if ($guest) { Chk 'guest' 'Gastkonto deaktiviert' ([bool]$guest.Disabled) 'medium' '' }
$avOn = @($av | Where-Object { $_ -match '\((an|on),' }).Count -gt 0
Chk 'antivirus' 'Virenschutz aktiv' $avOn 'high' ($av -join ', ')
$mp = Get-MpComputerStatus
if ($mp -and $mp.AntivirusEnabled) {
  Chk 'av_realtime' 'Defender-Echtzeitschutz an' ([bool]$mp.RealTimeProtectionEnabled) 'high' ''
  Chk 'av_signatures' 'Virensignaturen aktuell (höchstens 7 Tage)' ([int]$mp.AntivirusSignatureAge -le 7) 'medium' ('Alter: ' + [int]$mp.AntivirusSignatureAge + ' Tage') }
$fwOff = @(Get-NetFirewallProfile | Where-Object { -not $_.Enabled } | ForEach-Object { [string]$_.Name })
Chk 'firewall' 'Firewall in allen Profilen an' ($fwOff.Count -eq 0) 'medium' $(if ($fwOff.Count) { 'aus: ' + ($fwOff -join ', ') } else { '' })
$wu = Get-Service wuauserv
if ($wu) { Chk 'wu_service' 'Windows Update nicht abgeschaltet' ([string]$wu.StartType -ne 'Disabled') 'medium' '' }
$rb = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')
Chk 'reboot' 'Kein Neustart ausstehend' (-not $rb) 'medium' $(if ($rb) { 'Updates wirken erst nach einem Neustart' } else { '' })
$sys = $env:SystemDrive
$bl = Get-CimInstance -Namespace root\cimv2\security\microsoftvolumeencryption Win32_EncryptableVolume -Filter "DriveLetter='$sys'"
if ($bl) { Chk 'bitlocker' ('Systemlaufwerk ' + $sys + ' verschlüsselt (BitLocker)') ([int]$bl.ProtectionStatus -eq 1) $(if ($en.ChassisTypes | Where-Object { $_ -in 8, 9, 10, 14, 30, 31, 32 }) { 'medium' } else { 'low' }) '' }
if ($env:firmware_type -eq 'UEFI') { Chk 'secure_boot' 'Secure Boot an' ($sec.secure_boot -eq $true) 'low' '' }
$sec.checks = @($ck)
$r.security = $sec
$r | ConvertTo-Json -Depth 6 -Compress
`

const winDiskScript = `
$ErrorActionPreference = 'SilentlyContinue'
$pred = @(Get-CimInstance -Namespace root\wmi MSStorageDriver_FailurePredictStatus | Where-Object { $_.PredictFailure })
$out = @(Get-PhysicalDisk | ForEach-Object {
  $c = $_ | Get-StorageReliabilityCounter
  $id = [string]$_.SerialNumber
  $p = $false; foreach ($x in $pred) { if ($id -and ([string]$x.InstanceName) -match [regex]::Escape($id.Trim())) { $p = $true } }
  [ordered]@{ name = 'Disk ' + [string]$_.DeviceId; model = [string]$_.FriendlyName; serial = $id; firmware = [string]$_.FirmwareVersion
    size = [double]$_.Size; media = [string]$_.MediaType; bus = [string]$_.BusType; health = [string]$_.HealthStatus
    temp = $c.Temperature; wear = $c.Wear; hours = $c.PowerOnHours; read_err = $c.ReadErrorsUncorrected; write_err = $c.WriteErrorsUncorrected; predict = $p } })
ConvertTo-Json -InputObject $out -Depth 4 -Compress
`

const winHealthScript = `
$ErrorActionPreference = 'SilentlyContinue'
$ev = New-Object System.Collections.ArrayList
function Add($kind, $key, $sev, $title, $detail, $count, $last) {
  [void]$ev.Add([ordered]@{ kind = $kind; key = $key; severity = $sev; title = $title; detail = ([string]$detail).Trim(); count = [int]$count; last = $last }) }
function First($m) { if ($m) { (($m -split "\r?\n") | Where-Object { $_.Trim() } | Select-Object -First 3) -join ' ' } else { '' } }
$day = (Get-Date).AddHours(-24); $days3 = (Get-Date).AddDays(-3)
$whea = @{ 17 = @('pci', 'warning', 'Korrigierte Hardware-Fehler (PCIe)'); 19 = @('cpu', 'warning', 'Korrigierte Prozessor-Fehler (Machine Check)')
  47 = @('memory', 'warning', 'Korrigierte Speicherfehler (ECC) – Riegel prüfen'); 1 = @('cpu', 'warning', 'Hardware-Fehler korrigiert (WHEA)')
  18 = @('cpu', 'critical', 'Schwerer Hardware-Fehler (Machine Check)'); 20 = @('pci', 'critical', 'Schwerer PCIe-Fehler'); 46 = @('memory', 'critical', 'Nicht korrigierbarer Speicherfehler (RAM)') }
Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WHEA-Logger'; StartTime = $day } -MaxEvents 500 | Group-Object Id | ForEach-Object {
  $m = $whea[[int]$_.Name]; if (-not $m) { $m = @('cpu', 'warning', 'Hardware-Fehler (WHEA ' + $_.Name + ')') }
  $l = $_.Group | Sort-Object TimeCreated -Descending | Select-Object -First 1
  Add $m[0] ('whea:' + $_.Name) $m[1] $m[2] (First $l.Message) $_.Count $l.TimeCreated.ToUniversalTime().ToString('o') }
$md = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-MemoryDiagnostics-Results'; StartTime = (Get-Date).AddDays(-30) } -MaxEvents 1
if ($md -and $md.Id -eq 1102) { Add 'memory' 'memdiag' 'critical' 'Windows-Speicherdiagnose hat Fehler im RAM gefunden' (First $md.Message) 1 $md.TimeCreated.ToUniversalTime().ToString('o') }
$bc = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 1001; StartTime = $days3 } -MaxEvents 50 | Where-Object { $_.ProviderName -match 'WER-SystemErrorReporting|BugCheck' })
if ($bc.Count) { Add 'crash' 'bugcheck' 'warning' ('Bluescreen (' + $bc.Count + '× in 3 Tagen)') (First $bc[0].Message) $bc.Count $bc[0].TimeCreated.ToUniversalTime().ToString('o') }
$kp = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Power'; Id = 41; StartTime = $days3 } -MaxEvents 50)
if ($kp.Count) { Add 'crash' 'kernel-power' 'warning' ('Unerwartet ausgegangen oder abgestürzt (' + $kp.Count + '× in 3 Tagen)') 'Kernel-Power 41: Das System wurde neu gestartet, ohne vorher ordnungsgemäß herunterzufahren.' $kp.Count $kp[0].TimeCreated.ToUniversalTime().ToString('o') }
$codes = @{ 1 = 'nicht richtig konfiguriert'; 3 = 'Treiber beschädigt oder zu wenig Speicher'; 10 = 'kann nicht gestartet werden'; 12 = 'zu wenig freie Ressourcen'
  14 = 'Neustart nötig'; 18 = 'Treiber neu installieren'; 19 = 'Registrierung beschädigt'; 21 = 'wird entfernt'; 24 = 'nicht vorhanden oder fehlerhaft'
  28 = 'Treiber nicht installiert'; 31 = 'Treiber nicht geladen'; 32 = 'Treiberdienst deaktiviert'; 37 = 'Treiber konnte nicht initialisiert werden'
  39 = 'Treiber beschädigt oder fehlt'; 41 = 'Treiber geladen, Gerät nicht gefunden'; 43 = 'Gerät hat Probleme gemeldet und wurde angehalten'; 48 = 'Treiber gesperrt'; 52 = 'Treibersignatur ungültig' }
Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0' | Where-Object { $_.ConfigManagerErrorCode -notin 22, 45 } | Select-Object -First 50 | ForEach-Object {
  $c = [int]$_.ConfigManagerErrorCode; $t = $codes[$c]; if (-not $t) { $t = 'Fehlercode ' + $c }
  $n = [string]$_.Name; if (-not $n) { $n = [string]$_.PNPDeviceID }
  Add 'driver' ('pnp:' + [string]$_.PNPDeviceID) 'warning' ('Treiberproblem: ' + $n) ($t + ' (Code ' + $c + ', ' + [string]$_.PNPClass + ')') 1 '' }
Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'disk', 'Ntfs', 'stornvme', 'storahci', 'iaStorA', 'iaStorAC', 'iaStorAVC'; Id = 7, 11, 51, 55, 129, 153; StartTime = $day } -MaxEvents 500 | Group-Object ProviderName, Id | ForEach-Object {
  $l = $_.Group | Sort-Object TimeCreated -Descending | Select-Object -First 1
  $t = switch ($l.Id) { 7 { 'Fehlerhafter Block auf Platte' } 55 { 'Dateisystem beschädigt (NTFS)' } 129 { 'Platten-Controller wurde zurückgesetzt' } 153 { 'Plattenzugriffe wiederholt' } default { 'Plattenfehler' } }
  Add 'disk' ('evt:' + $l.ProviderName + ':' + $l.Id) 'warning' ($t + ' (' + $_.Count + '× in 24 h)') (First $l.Message) $_.Count $l.TimeCreated.ToUniversalTime().ToString('o') }
ConvertTo-Json -InputObject @($ev) -Depth 4 -Compress
`

type winSpecsJSON struct {
	Specs
	ChassisType int `json:"chassis_type"`
}

var winDiskCache struct {
	mu    sync.Mutex
	at    time.Time
	disks []SpecsDisk
	err   string
}

// windowsDisks liest die Platten höchstens alle 15 Minuten neu.
func windowsDisks() ([]SpecsDisk, string) {
	winDiskCache.mu.Lock()
	defer winDiskCache.mu.Unlock()
	if winDiskCache.at.IsZero() || time.Since(winDiskCache.at) >= hwHealthEvery-time.Minute {
		res := Execute(PendingCommand{Shell: "powershell", Command: winDiskScript, Timeout: 180})
		disks, err := ParseWinDisks(res.Stdout)
		winDiskCache.disks, winDiskCache.err = disks, ""
		if err != nil {
			winDiskCache.err = "Platten nicht lesbar: " + truncate(res.Stderr+err.Error(), 300)
		}
		winDiskCache.at = time.Now()
	}
	return winDiskCache.disks, winDiskCache.err
}

func collectSpecsPlatform(s *Specs) {
	res := Execute(PendingCommand{Shell: "powershell", Command: winSpecsScript, Timeout: 240})
	var w winSpecsJSON
	if err := json.Unmarshal([]byte(strings.TrimSpace(res.Stdout)), &w); err != nil {
		s.Gaps = append(s.Gaps, "Hardware-Angaben nicht lesbar: "+truncate(strings.TrimSpace(res.Stderr+" "+err.Error()), 300))
	} else {
		*s = w.Specs
		s.Chassis = chassisName(w.ChassisType)
		for _, f := range []*string{&s.Manufacturer, &s.Model, &s.Serial, &s.SKU, &s.Board.Serial, &s.Board.Product, &s.Board.Manufacturer} {
			*f = dmiClean(*f)
		}
		if strings.EqualFold(s.BIOS.Mode, "Legacy") {
			s.BIOS.Mode = "BIOS"
		}
	}
	disks, derr := windowsDisks()
	s.Disks = disks
	if derr != "" {
		s.Gaps = append(s.Gaps, derr)
	}
	finishSpecs(s)
}

func collectHwHealthPlatform(h *HwHealth) {
	disks, derr := windowsDisks()
	if derr != "" {
		h.Gaps = append(h.Gaps, derr)
	} else {
		h.Sources = append(h.Sources, "physical-disk")
		h.Disks = disks
	}
	res := Execute(PendingCommand{Shell: "powershell", Command: winHealthScript, Timeout: 240})
	evs, err := ParseHwEvents(res.Stdout)
	if err != nil {
		h.Gaps = append(h.Gaps, "Ereignisprotokoll nicht lesbar: "+truncate(strings.TrimSpace(res.Stderr+" "+err.Error()), 300))
		return
	}
	h.Sources = append(h.Sources, "eventlog", "pnp")
	h.Events = append(h.Events, evs...)
}
