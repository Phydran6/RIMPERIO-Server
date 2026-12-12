// ---------------------------------------------------------------------------
// Datei:        specs_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.14.00.00
//
// Beschreibung: Tests für die Auswertung von dmidecode, smartctl, Kernel-Log
//               und den Windows-Platten.
// ---------------------------------------------------------------------------

package core

import (
	"strings"
	"testing"
)

const dmiSample = `# dmidecode 3.3
Handle 0x0000, DMI type 0, 26 bytes
BIOS Information
	Vendor: Dell Inc.
	Version: 2.17.0
	Release Date: 03/14/2024

Handle 0x0100, DMI type 1, 27 bytes
System Information
	Manufacturer: Dell Inc.
	Product Name: PowerEdge R640
	Serial Number: ABC1234
	SKU Number: SKU=NotProvided

Handle 0x0200, DMI type 2, 8 bytes
Base Board Information
	Manufacturer: Dell Inc.
	Product Name: 0W23H8
	Serial Number: .ABC1234.CNFCP0012.

Handle 0x0300, DMI type 3, 22 bytes
Chassis Information
	Type: Rack Mount Chassis

Handle 0x0400, DMI type 4, 48 bytes
Processor Information
	Socket Designation: CPU1
	Version: Intel(R) Xeon(R) Gold 6130 CPU @ 2.10GHz
	Max Speed: 4000 MHz
	Status: Populated, Enabled
	Core Count: 16
	Thread Count: 32
	Flags:
		FPU (Floating-point unit on-chip)

Handle 0x0401, DMI type 4, 48 bytes
Processor Information
	Socket Designation: CPU2
	Version: Not Specified
	Status: Unpopulated

Handle 0x1000, DMI type 16, 23 bytes
Physical Memory Array
	Location: System Board Or Motherboard
	Use: System Memory
	Error Correction Type: Multi-bit ECC
	Maximum Capacity: 3 TB
	Number Of Devices: 24

Handle 0x1100, DMI type 17, 84 bytes
Memory Device
	Size: 32 GB
	Form Factor: DIMM
	Locator: A1
	Type: DDR4
	Speed: 2666 MT/s
	Manufacturer: 00AD00B300AD
	Serial Number: 12345678
	Part Number: HMA84GR7AFR4N-VK
	Configured Memory Speed: 2400 MT/s

Handle 0x1101, DMI type 17, 84 bytes
Memory Device
	Size: No Module Installed
	Locator: A2
`

func TestApplyDmidecode(t *testing.T) {
	s := &Specs{}
	ApplyDmidecode(s, dmiSample)
	if s.Manufacturer != "Dell Inc." || s.Model != "PowerEdge R640" || s.Serial != "ABC1234" {
		t.Fatalf("System: %+v", s)
	}
	if s.BIOS.Version != "2.17.0" || s.Board.Product != "0W23H8" || s.Chassis != "Rack Mount Chassis" {
		t.Fatalf("BIOS/Board: %+v %+v %q", s.BIOS, s.Board, s.Chassis)
	}
	if len(s.CPUs) != 1 || s.CPUs[0].Cores != 16 || s.CPUs[0].Threads != 32 || s.CPUs[0].MaxMHz != 4000 {
		t.Fatalf("CPU: %+v", s.CPUs)
	}
	if len(s.Memory) != 1 || s.Memory[0].SizeMB != 32768 || s.Memory[0].SpeedMHz != 2400 || !s.Memory[0].ECC || s.Memory[0].Slot != "A1" {
		t.Fatalf("RAM: %+v", s.Memory)
	}
	if s.MemorySlots != 24 || s.MemoryMaxGB != 3072 || s.MemoryMB != 32768 {
		t.Fatalf("RAM gesamt: %d %d %d", s.MemorySlots, s.MemoryMaxGB, s.MemoryMB)
	}
}

const smartSATA = `{"device":{"name":"/dev/sda","protocol":"ATA"},"model_name":"Samsung SSD 860 EVO 500GB",
"serial_number":"S3Z1NB0K","firmware_version":"RVT02B6Q","user_capacity":{"bytes":500107862016},"rotation_rate":0,
"smart_status":{"passed":true},"temperature":{"current":34},"power_on_time":{"hours":21000},
"ata_smart_attributes":{"table":[{"id":5,"raw":{"value":8}},{"id":197,"raw":{"value":0}},{"id":198,"raw":{"value":0}}]}}`

const smartNVMeFail = `{"device":{"name":"/dev/nvme0","protocol":"NVMe"},"model_name":"WD Blue SN570","serial_number":"2140XYZ",
"nvme_total_capacity":1000204886016,"smart_status":{"passed":true},"temperature":{"current":41},
"nvme_smart_health_information_log":{"critical_warning":4,"percentage_used":93,"media_errors":0,"available_spare":100,"available_spare_threshold":10}}`

func TestParseSmartctl(t *testing.T) {
	d, ok := ParseSmartctl(smartSATA)
	if !ok || d.Media != "SSD" || d.SizeGB != 500.1 || d.Health != "warning" || *d.Reallocated != 8 {
		t.Fatalf("SATA: %+v", d)
	}
	n, ok := ParseSmartctl(smartNVMeFail)
	if !ok || n.Media != "NVMe" || n.Health != "failed" || *n.WearPercent != 93 {
		t.Fatalf("NVMe: %+v", n)
	}
	if _, ok := ParseSmartctl(`{"device":{"name":"/dev/sdz"},"smartctl":{"exit_status":2}}`); ok {
		t.Fatal("leere Ausgabe darf keine Platte sein")
	}
	evs := DiskEvents([]SpecsDisk{d, n})
	if len(evs) != 2 || evs[1].Severity != "critical" || evs[0].Severity != "warning" || evs[0].Key != "disk:S3Z1NB0K" {
		t.Fatalf("Ereignisse: %+v", evs)
	}
}

func TestClassifyKernelLog(t *testing.T) {
	lines := []string{
		"2026-12-12T10:00:00+0100 host kernel: EDAC MC0: 1 CE memory read error on CPU_SrcID#0_Ha#0_Chan#1_DIMM#0",
		"2026-12-12T10:01:00+0100 host kernel: EDAC MC0: 1 CE memory read error on CPU_SrcID#0_Ha#0_Chan#1_DIMM#0",
		"2026-12-12T10:02:00+0100 host kernel: blk_update_request: I/O error, dev sdb, sector 12345 op 0x0:(READ)",
		"2026-12-12T10:03:00+0100 host kernel: blk_update_request: I/O error, dev sr0, sector 0 op 0x0:(READ)",
		"2026-12-12T10:04:00+0100 host kernel: i915 0000:00:02.0: Direct firmware load for i915/kbl_dmc_ver1_04.bin failed with error -2",
		"2026-12-12T10:05:00+0100 host kernel: mce: [Hardware Error]: Machine check events logged",
		"2026-12-12T10:06:00+0100 host kernel: Out of memory: Killed process 1234 (java)",
		"2026-12-12T10:07:00+0100 host kernel: usb 1-1: new high-speed USB device",
	}
	evs := ClassifyKernelLog(lines)
	want := map[string]int{"memory": 2, "disk": 1, "driver": 1, "cpu": 1}
	got := map[string]int{}
	for _, e := range evs {
		got[e.Kind] += e.Count
		if e.Kind == "disk" && !strings.Contains(e.Title, "sdb") {
			t.Fatalf("Platte: %+v", e)
		}
	}
	for k, v := range want {
		if got[k] != v {
			t.Fatalf("%s: %d statt %d (%+v)", k, got[k], v, evs)
		}
	}
	if len(evs) != 4 {
		t.Fatalf("Ereignisse: %+v", evs)
	}
}

func TestParseWinDisks(t *testing.T) {
	js := `[{"name":"Disk 0","model":"Samsung SSD 980","serial":"S64DNX0R ","firmware":"2B4QFXO7","size":1000204886016,"media":"4","bus":"17","health":"0","temp":38,"wear":3,"hours":5000,"read_err":0,"write_err":0,"predict":false},
{"name":"Disk 1","model":"WDC WD40EFRX","serial":"WD-1","size":4000787030016,"media":"HDD","bus":"SATA","health":"Unhealthy","temp":0,"predict":true}]`
	d, err := ParseWinDisks(js)
	if err != nil || len(d) != 2 {
		t.Fatalf("%v %+v", err, d)
	}
	if d[0].Media != "NVMe" || d[0].Health != "ok" || d[0].Serial != "S64DNX0R" || d[0].TempC == nil {
		t.Fatalf("Disk 0: %+v", d[0])
	}
	if d[1].Health != "failed" || d[1].TempC != nil || d[1].Media != "HDD" {
		t.Fatalf("Disk 1: %+v", d[1])
	}
	one, err := ParseWinDisks(`{"name":"Disk 0","model":"X","health":"Warning"}`)
	if err != nil || len(one) != 1 || one[0].Health != "warning" {
		t.Fatalf("einzeln: %v %+v", err, one)
	}
}

func TestParseHwEvents(t *testing.T) {
	evs, err := ParseHwEvents(`{"kind":"driver","key":"pnp:PCI\\VEN_1","severity":"info","title":"Treiberproblem: X","detail":"Code 28"}`)
	if err != nil || len(evs) != 1 || evs[0].Severity != "warning" {
		t.Fatalf("%v %+v", err, evs)
	}
	if evs, _ := ParseHwEvents(`[]`); len(evs) != 0 {
		t.Fatal("leer")
	}
}

func TestDetectVirtual(t *testing.T) {
	cases := map[[2]string]string{
		{"Microsoft Corporation", "Virtual Machine"}: "Hyper-V",
		{"VMware, Inc.", "VMware7,1"}:                "VMware",
		{"QEMU", "Standard PC (Q35 + ICH9, 2009)"}:   "KVM/QEMU",
		{"Dell Inc.", "OptiPlex 7090"}:               "",
	}
	for in, want := range cases {
		if got := DetectVirtual(in[0], in[1]); got != want {
			t.Fatalf("%v: %q statt %q", in, got, want)
		}
	}
}
