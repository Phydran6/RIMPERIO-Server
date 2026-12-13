// ---------------------------------------------------------------------------
// Datei:        specs.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.13.20.00.00
//
// Beschreibung: Vollständige Hardware-Angaben (Specs) für die Inventur und
//               der Hardware-Zustand für Alarme:
//
//                 Specs   Hersteller, Modell, Seriennummer, BIOS, Mainboard,
//                         Gehäuse, CPU, jeder RAM-Riegel, physische Platten,
//                         Grafik, Netzwerkkarten, Betriebssystem (Build,
//                         Installation, Aktivierung), angemeldete Benutzer,
//                         Domäne, Virenschutz, TPM, Secure Boot, BitLocker.
//                         Geht alle 30 Minuten mit der Inventur.
//
//                 Zustand SMART je Platte (Ausfall, Sektoren, Verschleiß,
//                         Temperatur), Speicherfehler (ECC/EDAC, WHEA, MCE),
//                         Treiberprobleme (Geräte mit Fehlercode, fehlende
//                         Firmware), Abstürze (Bluescreen), Plattenfehler im
//                         Kernel-Log. Alle 15 Minuten mit dem Check-in.
//
//               Hier stehen Datentypen und die Auswertung, die sich ohne
//               das jeweilige System testen lässt (dmidecode, smartctl-JSON,
//               Kernel-Log).
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

type SpecsBIOS struct {
	Vendor  string `json:"vendor,omitempty"`
	Version string `json:"version,omitempty"`
	Date    string `json:"date,omitempty"`
	Mode    string `json:"mode,omitempty"` // UEFI | BIOS
}

type SpecsBoard struct {
	Manufacturer string `json:"manufacturer,omitempty"`
	Product      string `json:"product,omitempty"`
	Version      string `json:"version,omitempty"`
	Serial       string `json:"serial,omitempty"`
}

type SpecsCPU struct {
	Name    string `json:"name"`
	Socket  string `json:"socket,omitempty"`
	Cores   int    `json:"cores,omitempty"`
	Threads int    `json:"threads,omitempty"`
	MaxMHz  int    `json:"max_mhz,omitempty"`
}

type SpecsMemory struct {
	Slot         string `json:"slot"`
	SizeMB       int    `json:"size_mb"`
	Type         string `json:"type,omitempty"` // DDR4 …
	SpeedMHz     int    `json:"speed_mhz,omitempty"`
	Manufacturer string `json:"manufacturer,omitempty"`
	PartNumber   string `json:"part_number,omitempty"`
	Serial       string `json:"serial,omitempty"`
	FormFactor   string `json:"form_factor,omitempty"`
	ECC          bool   `json:"ecc,omitempty"`
}

// SpecsDisk ist eine physische Platte (nicht die Partition) samt SMART.
type SpecsDisk struct {
	Name          string   `json:"name"`
	Model         string   `json:"model,omitempty"`
	Serial        string   `json:"serial,omitempty"`
	Firmware      string   `json:"firmware,omitempty"`
	SizeGB        float64  `json:"size_gb,omitempty"`
	Media         string   `json:"media,omitempty"` // SSD | HDD | NVMe | unbekannt
	Bus           string   `json:"bus,omitempty"`
	Health        string   `json:"health"` // ok | warning | failed | unknown
	SmartPassed   *bool    `json:"smart_passed,omitempty"`
	TempC         *float64 `json:"temp_c,omitempty"`
	PowerOnHours  *int     `json:"power_on_hours,omitempty"`
	Reallocated   *int     `json:"reallocated,omitempty"`
	Pending       *int     `json:"pending,omitempty"`
	Uncorrectable *int     `json:"uncorrectable,omitempty"`
	WearPercent   *int     `json:"wear_percent,omitempty"` // verbraucht (NVMe percentage_used, SSD)
	MediaErrors   *int     `json:"media_errors,omitempty"`
	Notes         []string `json:"notes,omitempty"`
}

type SpecsGPU struct {
	Name          string `json:"name"`
	DriverVersion string `json:"driver_version,omitempty"`
	DriverDate    string `json:"driver_date,omitempty"`
	MemoryMB      int    `json:"memory_mb,omitempty"`
}

type SpecsNIC struct {
	Name        string   `json:"name"`
	Description string   `json:"description,omitempty"`
	MAC         string   `json:"mac,omitempty"`
	SpeedMbps   int      `json:"speed_mbps,omitempty"`
	Up          bool     `json:"up"`
	IPs         []string `json:"ips,omitempty"`
	Driver      string   `json:"driver,omitempty"`
}

type SpecsOS struct {
	Name        string `json:"name,omitempty"`
	Version     string `json:"version,omitempty"`
	Build       string `json:"build,omitempty"`
	Kernel      string `json:"kernel,omitempty"`
	Arch        string `json:"arch,omitempty"`
	InstallDate string `json:"install_date,omitempty"`
	LastBoot    string `json:"last_boot,omitempty"`
	Activation  string `json:"activation,omitempty"` // Windows: aktiviert | nicht aktiviert …
	Timezone    string `json:"timezone,omitempty"`
}

type SpecsSecurity struct {
	Antivirus  []string   `json:"antivirus,omitempty"` // "Name (an, aktuell)"
	TPM        string     `json:"tpm,omitempty"`       // "2.0 bereit" …
	SecureBoot *bool      `json:"secure_boot,omitempty"`
	Encryption []string   `json:"encryption,omitempty"` // "C: BitLocker an", "luks: root (/)"
	Firewall   string     `json:"firewall,omitempty"`
	Checks     []SecCheck `json:"checks,omitempty"` // Sicherheitsprüfungen (security.go)
}

// Specs: alles, was man über die Hardware eines Rechners wissen will.
type Specs struct {
	Manufacturer string        `json:"manufacturer,omitempty"`
	Model        string        `json:"model,omitempty"`
	Serial       string        `json:"serial,omitempty"`
	SKU          string        `json:"sku,omitempty"`
	Chassis      string        `json:"chassis,omitempty"`
	Virtual      string        `json:"virtual,omitempty"` // Hypervisor, wenn virtuell
	BIOS         SpecsBIOS     `json:"bios"`
	Board        SpecsBoard    `json:"board"`
	CPUs         []SpecsCPU    `json:"cpus,omitempty"`
	MemoryMB     int           `json:"memory_mb,omitempty"`
	MemorySlots  int           `json:"memory_slots,omitempty"`
	MemoryMaxGB  int           `json:"memory_max_gb,omitempty"`
	Memory       []SpecsMemory `json:"memory,omitempty"`
	Disks        []SpecsDisk   `json:"disks,omitempty"`
	GPUs         []SpecsGPU    `json:"gpus,omitempty"`
	NICs         []SpecsNIC    `json:"nics,omitempty"`
	OS           SpecsOS       `json:"os"`
	Domain       string        `json:"domain,omitempty"`
	Users        []string      `json:"users,omitempty"` // angemeldet
	Security     SpecsSecurity `json:"security"`
	Gaps         []string      `json:"gaps,omitempty"` // was nicht gelesen werden konnte und warum
}

// HwEvent ist ein Hardware-Problem, das der Server als Alarm führt.
type HwEvent struct {
	Kind     string `json:"kind"`     // memory | disk | driver | crash | cpu | pci
	Key      string `json:"key"`      // stabil je Problem (für den Alarm)
	Severity string `json:"severity"` // critical | warning
	Title    string `json:"title"`
	Detail   string `json:"detail,omitempty"`
	Count    int    `json:"count,omitempty"`
	Last     string `json:"last,omitempty"`
}

// HwHealth geht alle 15 Minuten mit dem Check-in an den Server. Er ist
// vollständig: Was fehlt, ist behoben.
type HwHealth struct {
	CollectedAt time.Time   `json:"collected_at"`
	Events      []HwEvent   `json:"events"`
	Disks       []SpecsDisk `json:"disks"`
	Sources     []string    `json:"sources"`
	Gaps        []string    `json:"gaps,omitempty"`
}

// --- Takt ---------------------------------------------------------------------

const hwHealthEvery = 15 * time.Minute

var hwState struct {
	mu   sync.Mutex
	last time.Time
}

// DueHwHealth liefert alle 15 Minuten einen frischen Zustandsbericht, sonst nil.
func DueHwHealth() *HwHealth {
	hwState.mu.Lock()
	due := time.Since(hwState.last) >= hwHealthEvery
	if due {
		hwState.last = time.Now()
	}
	hwState.mu.Unlock()
	if !due {
		return nil
	}
	h := CollectHwHealth()
	return &h
}

// CollectHwHealth erhebt den Hardware-Zustand sofort.
func CollectHwHealth() HwHealth {
	h := HwHealth{CollectedAt: time.Now().UTC(), Events: []HwEvent{}, Disks: []SpecsDisk{}, Sources: []string{}}
	collectHwHealthPlatform(&h)
	h.Events = append(h.Events, DiskEvents(h.Disks)...)
	sort.SliceStable(h.Events, func(i, j int) bool { return h.Events[i].Key < h.Events[j].Key })
	return h
}

// CollectSpecs erhebt die Specs (für die Inventur).
func CollectSpecs() *Specs {
	s := &Specs{}
	collectSpecsPlatform(s)
	return s
}

// --- SMART → Zustand und Ereignisse ----------------------------------------------

// RateDisk setzt Health anhand der SMART-Werte.
func RateDisk(d *SpecsDisk) {
	health := "unknown"
	if d.SmartPassed != nil {
		health = "ok"
		if !*d.SmartPassed {
			health = "failed"
		}
	}
	warn := func(note string) {
		d.Notes = append(d.Notes, note)
		if health != "failed" {
			health = "warning"
		}
	}
	if d.Reallocated != nil && *d.Reallocated > 0 {
		warn(strconv.Itoa(*d.Reallocated) + " umgelagerte Sektoren")
	}
	if d.Pending != nil && *d.Pending > 0 {
		warn(strconv.Itoa(*d.Pending) + " schwebende Sektoren")
	}
	if d.Uncorrectable != nil && *d.Uncorrectable > 0 {
		warn(strconv.Itoa(*d.Uncorrectable) + " nicht korrigierbare Sektoren")
	}
	if d.MediaErrors != nil && *d.MediaErrors > 0 {
		warn(strconv.Itoa(*d.MediaErrors) + " Medienfehler")
	}
	if d.WearPercent != nil && *d.WearPercent >= 90 {
		warn("Verschleiß " + strconv.Itoa(*d.WearPercent) + " %")
	}
	if d.TempC != nil {
		limit := 60.0
		if d.Media == "SSD" || d.Media == "NVMe" {
			limit = 70
		}
		if *d.TempC >= limit {
			warn("Temperatur " + strconv.FormatFloat(*d.TempC, 'f', 0, 64) + " °C")
		}
	}
	if d.Health == "failed" || d.Health == "warning" {
		// Vom System schon bewertet (Windows HealthStatus): nicht besser machen
		health = worseHealth(health, d.Health)
	}
	d.Health = health
}

func worseHealth(a, b string) string {
	rank := map[string]int{"unknown": 0, "ok": 1, "warning": 2, "failed": 3}
	if rank[b] > rank[a] {
		return b
	}
	return a
}

// DiskEvents macht aus bewerteten Platten Ereignisse.
func DiskEvents(disks []SpecsDisk) []HwEvent {
	var out []HwEvent
	for _, d := range disks {
		if d.Health != "failed" && d.Health != "warning" {
			continue
		}
		id := d.Serial
		if id == "" {
			id = d.Name
		}
		name := strings.TrimSpace(d.Name + " " + d.Model)
		ev := HwEvent{Kind: "disk", Key: "disk:" + id, Severity: "warning",
			Title: "Platte " + name + " zeigt Verschleiß oder Fehler", Detail: strings.Join(d.Notes, ", ")}
		if d.Health == "failed" {
			ev.Severity = "critical"
			ev.Title = "Platte " + name + " meldet bevorstehenden Ausfall (SMART)"
		}
		if d.Serial != "" {
			ev.Detail = strings.TrimSpace(ev.Detail + " · S/N " + d.Serial)
		}
		out = append(out, ev)
	}
	return out
}

// --- smartctl -a -j ------------------------------------------------------------------

type smartJSON struct {
	Device struct {
		Name     string `json:"name"`
		Protocol string `json:"protocol"`
		Type     string `json:"type"`
	} `json:"device"`
	ModelName       string `json:"model_name"`
	ModelFamily     string `json:"model_family"`
	SerialNumber    string `json:"serial_number"`
	FirmwareVersion string `json:"firmware_version"`
	UserCapacity    struct {
		Bytes float64 `json:"bytes"`
	} `json:"user_capacity"`
	NVMeTotal    float64 `json:"nvme_total_capacity"`
	RotationRate *int    `json:"rotation_rate"`
	SmartStatus  *struct {
		Passed bool `json:"passed"`
	} `json:"smart_status"`
	Temperature struct {
		Current *float64 `json:"current"`
	} `json:"temperature"`
	PowerOnTime struct {
		Hours *int `json:"hours"`
	} `json:"power_on_time"`
	ATAAttrs struct {
		Table []struct {
			ID  int                   `json:"id"`
			Raw struct{ Value int64 } `json:"raw"`
		} `json:"table"`
	} `json:"ata_smart_attributes"`
	NVMeLog *struct {
		CriticalWarning int  `json:"critical_warning"`
		PercentageUsed  *int `json:"percentage_used"`
		MediaErrors     *int `json:"media_errors"`
		AvailableSpare  *int `json:"available_spare"`
		SpareThreshold  *int `json:"available_spare_threshold"`
	} `json:"nvme_smart_health_information_log"`
	SCSIGrownDefects *int `json:"scsi_grown_defect_list"`
}

// ParseSmartctl wertet "smartctl -a -j" einer Platte aus. ok=false, wenn
// die Ausgabe nichts über eine Platte sagt.
func ParseSmartctl(text string) (SpecsDisk, bool) {
	var s smartJSON
	if err := json.Unmarshal([]byte(strings.TrimSpace(text)), &s); err != nil {
		return SpecsDisk{}, false
	}
	if s.ModelName == "" && s.SerialNumber == "" {
		return SpecsDisk{}, false
	}
	d := SpecsDisk{Name: s.Device.Name, Model: s.ModelName, Serial: s.SerialNumber, Firmware: s.FirmwareVersion}
	size := s.UserCapacity.Bytes
	if size == 0 {
		size = s.NVMeTotal
	}
	if size > 0 {
		d.SizeGB = round1(size / 1e9)
	}
	proto := strings.ToLower(s.Device.Protocol)
	switch {
	case proto == "nvme":
		d.Media, d.Bus = "NVMe", "NVMe"
	case s.RotationRate != nil && *s.RotationRate == 0:
		d.Media = "SSD"
	case s.RotationRate != nil && *s.RotationRate > 0:
		d.Media = "HDD"
	}
	if d.Bus == "" && proto != "" {
		d.Bus = s.Device.Protocol
	}
	if s.SmartStatus != nil {
		p := s.SmartStatus.Passed
		d.SmartPassed = &p
	}
	d.TempC = s.Temperature.Current
	d.PowerOnHours = s.PowerOnTime.Hours
	for _, a := range s.ATAAttrs.Table {
		v := int(a.Raw.Value & 0xFFFFFFFF) // manche Hersteller packen mehr in die oberen Bits
		switch a.ID {
		case 5:
			d.Reallocated = intp(v)
		case 197:
			d.Pending = intp(v)
		case 198:
			d.Uncorrectable = intp(v)
		case 177, 233:
			// Wear Leveling Count / Media Wearout: normalisiert, hier nicht verlässlich
		}
	}
	if s.SCSIGrownDefects != nil {
		d.Reallocated = s.SCSIGrownDefects
	}
	if n := s.NVMeLog; n != nil {
		d.WearPercent = n.PercentageUsed
		d.MediaErrors = n.MediaErrors
		if n.CriticalWarning != 0 {
			f := false
			d.SmartPassed = &f
			d.Notes = append(d.Notes, "NVMe meldet kritische Warnung 0x"+strconv.FormatInt(int64(n.CriticalWarning), 16))
		}
		if n.AvailableSpare != nil && n.SpareThreshold != nil && *n.AvailableSpare <= *n.SpareThreshold {
			d.Notes = append(d.Notes, "Reserve aufgebraucht ("+strconv.Itoa(*n.AvailableSpare)+" %)")
		}
	}
	RateDisk(&d)
	return d, true
}

func intp(v int) *int { return &v }

// --- dmidecode -----------------------------------------------------------------------

type dmiRecord struct {
	Type   int
	Fields map[string]string
}

var dmiHandleRe = regexp.MustCompile(`^Handle 0x[0-9A-Fa-f]+, DMI type (\d+)`)

func parseDmidecode(text string) []dmiRecord {
	var out []dmiRecord
	var cur *dmiRecord
	for _, line := range strings.Split(text, "\n") {
		if m := dmiHandleRe.FindStringSubmatch(line); m != nil {
			if cur != nil {
				out = append(out, *cur)
			}
			t, _ := strconv.Atoi(m[1])
			cur = &dmiRecord{Type: t, Fields: map[string]string{}}
			continue
		}
		if cur == nil || !strings.HasPrefix(line, "\t") || strings.HasPrefix(line, "\t\t") {
			continue
		}
		kv := strings.SplitN(strings.TrimSpace(line), ":", 2)
		if len(kv) == 2 {
			cur.Fields[strings.TrimSpace(kv[0])] = strings.TrimSpace(kv[1])
		}
	}
	if cur != nil {
		out = append(out, *cur)
	}
	return out
}

// dmiClean blendet Platzhalter der Hersteller aus.
func dmiClean(v string) string {
	l := strings.ToLower(strings.TrimSpace(v))
	switch l {
	case "", "not specified", "to be filled by o.e.m.", "default string", "unknown", "none", "not provided",
		"system serial number", "system product name", "system manufacturer", "o.e.m.", "oem", "0123456789",
		"no module installed", "not available", "[empty]", "base board serial number", "chassis serial number":
		return ""
	}
	return strings.TrimSpace(v)
}

var dmiSizeRe = regexp.MustCompile(`^(\d+)\s*(MB|GB|TB|kB)`)

func dmiSizeMB(v string) int {
	m := dmiSizeRe.FindStringSubmatch(v)
	if m == nil {
		return 0
	}
	n, _ := strconv.Atoi(m[1])
	switch m[2] {
	case "GB":
		return n * 1024
	case "TB":
		return n * 1024 * 1024
	case "kB":
		return n / 1024
	}
	return n
}

func dmiMHz(v string) int {
	f := strings.Fields(v)
	if len(f) == 0 {
		return 0
	}
	n, _ := strconv.Atoi(f[0])
	return n
}

// ApplyDmidecode übernimmt "dmidecode -t 0,1,2,3,4,16,17" in die Specs.
func ApplyDmidecode(s *Specs, text string) {
	memECC := false
	for _, r := range parseDmidecode(text) {
		f := r.Fields
		switch r.Type {
		case 0:
			s.BIOS.Vendor = firstNonEmpty(dmiClean(f["Vendor"]), s.BIOS.Vendor)
			s.BIOS.Version = firstNonEmpty(dmiClean(f["Version"]), s.BIOS.Version)
			s.BIOS.Date = firstNonEmpty(dmiClean(f["Release Date"]), s.BIOS.Date)
		case 1:
			s.Manufacturer = firstNonEmpty(dmiClean(f["Manufacturer"]), s.Manufacturer)
			s.Model = firstNonEmpty(dmiClean(f["Product Name"]), s.Model)
			s.Serial = firstNonEmpty(dmiClean(f["Serial Number"]), s.Serial)
			s.SKU = firstNonEmpty(dmiClean(f["SKU Number"]), s.SKU)
		case 2:
			s.Board.Manufacturer = firstNonEmpty(dmiClean(f["Manufacturer"]), s.Board.Manufacturer)
			s.Board.Product = firstNonEmpty(dmiClean(f["Product Name"]), s.Board.Product)
			s.Board.Version = firstNonEmpty(dmiClean(f["Version"]), s.Board.Version)
			s.Board.Serial = firstNonEmpty(dmiClean(f["Serial Number"]), s.Board.Serial)
		case 3:
			s.Chassis = firstNonEmpty(dmiClean(f["Type"]), s.Chassis)
		case 4:
			if dmiClean(f["Version"]) == "" || strings.Contains(strings.ToLower(f["Status"]), "unpopulated") {
				continue
			}
			c := SpecsCPU{Name: dmiClean(f["Version"]), Socket: dmiClean(f["Socket Designation"]),
				MaxMHz: dmiMHz(f["Max Speed"])}
			c.Cores, _ = strconv.Atoi(f["Core Count"])
			c.Threads, _ = strconv.Atoi(f["Thread Count"])
			s.CPUs = append(s.CPUs, c)
		case 16:
			if strings.Contains(strings.ToLower(f["Use"]), "system memory") {
				n, _ := strconv.Atoi(f["Number Of Devices"])
				s.MemorySlots += n
				s.MemoryMaxGB += dmiSizeMB(f["Maximum Capacity"]) / 1024
				ecc := strings.ToLower(f["Error Correction Type"])
				memECC = memECC || (ecc != "" && ecc != "none" && !strings.Contains(ecc, "unknown"))
			}
		case 17:
			size := dmiSizeMB(f["Size"])
			if size == 0 {
				continue // leerer Steckplatz
			}
			speed := dmiMHz(f["Configured Memory Speed"])
			if speed == 0 {
				speed = dmiMHz(f["Speed"])
			}
			s.Memory = append(s.Memory, SpecsMemory{
				Slot: firstNonEmpty(dmiClean(f["Locator"]), dmiClean(f["Bank Locator"])), SizeMB: size,
				Type: dmiClean(f["Type"]), SpeedMHz: speed, Manufacturer: dmiClean(f["Manufacturer"]),
				PartNumber: dmiClean(f["Part Number"]), Serial: dmiClean(f["Serial Number"]),
				FormFactor: dmiClean(f["Form Factor"])})
		}
	}
	if memECC {
		for i := range s.Memory {
			s.Memory[i].ECC = true
		}
	}
	total := 0
	for _, m := range s.Memory {
		total += m.SizeMB
	}
	if total > 0 {
		s.MemoryMB = total
	}
}

func firstNonEmpty(vals ...string) string {
	for _, v := range vals {
		if strings.TrimSpace(v) != "" {
			return strings.TrimSpace(v)
		}
	}
	return ""
}

// --- Kernel-Log (Linux) → Ereignisse ----------------------------------------------------

var kernelRules = []struct {
	re       *regexp.Regexp
	kind     string
	severity string
	title    string
	group    func(m []string) string
}{
	{regexp.MustCompile(`(?i)EDAC .*UE |uncorrected (memory )?error|EDAC.*Uncorrected`), "memory", "critical",
		"Nicht korrigierbarer Speicherfehler (RAM)", nil},
	{regexp.MustCompile(`(?i)EDAC .*CE |corrected (memory )?error`), "memory", "warning",
		"Korrigierte Speicherfehler (ECC) – Riegel prüfen", nil},
	{regexp.MustCompile(`(?i)mce: \[Hardware Error\]|Machine check events logged|\[Hardware Error\]`), "cpu", "warning",
		"Hardware-Fehler (Machine Check)", nil},
	{regexp.MustCompile(`(?i)(?:I/O error|critical medium error|blk_update_request: I/O error).*?dev (\w+)`), "disk", "warning",
		"Lese-/Schreibfehler auf Platte", func(m []string) string { return m[1] }},
	{regexp.MustCompile(`(?i)^.*?(ata\d+(?:\.\d+)?): (?:failed command|exception Emask|status: \{ DRDY ERR \})`), "disk", "warning",
		"SATA-Fehler", func(m []string) string { return m[1] }},
	{regexp.MustCompile(`(?i)nvme(\d+): (?:I/O \d+ QID \d+ timeout|controller is down|Device not ready)`), "disk", "warning",
		"NVMe-Fehler", func(m []string) string { return "nvme" + m[1] }},
	{regexp.MustCompile(`(?i)Direct firmware load for (\S+) failed|firmware: failed to load (\S+)`), "driver", "warning",
		"Firmware/Treiber nicht geladen", func(m []string) string { return firstNonEmpty(m[1], m[2]) }},
	{regexp.MustCompile(`(?i)PCIe Bus Error: severity=(Uncorrected|Fatal)`), "pci", "critical",
		"Schwerer PCIe-Fehler", nil},
	{regexp.MustCompile(`(?i)PCIe Bus Error: severity=Corrected`), "pci", "warning",
		"Korrigierte PCIe-Fehler", nil},
	{regexp.MustCompile(`(?i)Out of memory: Kill(?:ed)? process`), "", "", "", nil}, // gehört zu den Logs, kein Hardware-Problem
}

var ignoredKernelDev = regexp.MustCompile(`^(sr|fd|loop|ram|zram)\d`)

// ClassifyKernelLog fasst Kernel-Meldungen (eine je Zeile, optional mit
// Zeitstempel davor) zu Hardware-Ereignissen zusammen.
func ClassifyKernelLog(lines []string) []HwEvent {
	byKey := map[string]*HwEvent{}
	var order []string
	for _, line := range lines {
		for _, r := range kernelRules {
			m := r.re.FindStringSubmatch(line)
			if m == nil {
				continue
			}
			if r.kind == "" {
				break
			}
			group := ""
			if r.group != nil {
				group = r.group(m)
			}
			if ignoredKernelDev.MatchString(group) {
				break // CD-Laufwerk, Diskette, loop: kein Hardware-Problem
			}
			key := r.kind + ":" + r.title
			title := r.title
			if group != "" {
				key += ":" + group
				title += " (" + group + ")"
			}
			ev, ok := byKey[key]
			if !ok {
				ev = &HwEvent{Kind: r.kind, Key: "klog:" + key, Severity: r.severity, Title: title}
				byKey[key] = ev
				order = append(order, key)
			}
			ev.Count++
			ev.Detail = truncate(strings.TrimSpace(line), 300)
			break
		}
	}
	out := make([]HwEvent, 0, len(order))
	for _, k := range order {
		out = append(out, *byKey[k])
	}
	return out
}

// chassisName übersetzt den SMBIOS-Gehäusetyp.
func chassisName(n int) string {
	names := map[int]string{3: "Desktop", 4: "Desktop (flach)", 5: "Pizza Box", 6: "Mini-Tower", 7: "Tower",
		8: "Tragbar", 9: "Laptop", 10: "Notebook", 11: "Handgerät", 13: "All-in-One", 14: "Sub-Notebook",
		17: "Server (Haupt)", 23: "Rack-Server", 24: "Sealed-Case-PC", 28: "Blade", 30: "Tablet",
		31: "Convertible", 32: "Detachable", 33: "IoT-Gateway", 34: "Embedded-PC", 35: "Mini-PC", 36: "Stick-PC"}
	return names[n]
}

// --- gemeinsame Nacharbeit ---------------------------------------------------------------

var virtualHints = []struct{ match, name string }{
	{"vmware", "VMware"}, {"virtualbox", "VirtualBox"}, {"innotek", "VirtualBox"}, {"qemu", "KVM/QEMU"},
	{"kvm", "KVM/QEMU"}, {"proxmox", "Proxmox"}, {"xen", "Xen"}, {"parallels", "Parallels"},
	{"bochs", "KVM/QEMU"}, {"amazon ec2", "AWS"}, {"google compute", "Google Cloud"},
}

// DetectVirtual erkennt eine virtuelle Maschine an Hersteller und Modell.
func DetectVirtual(manufacturer, model string) string {
	l := strings.ToLower(manufacturer + " " + model)
	if strings.Contains(l, "microsoft") && strings.Contains(l, "virtual") {
		return "Hyper-V"
	}
	for _, h := range virtualHints {
		if strings.Contains(l, h.match) {
			return h.name
		}
	}
	return ""
}

// finishSpecs ergänzt, was die Plattform nicht geliefert hat, und begrenzt
// die Listen (ein Server mit 200 Netzwerkkarten soll die Inventur nicht sprengen).
func finishSpecs(s *Specs) {
	if s.Virtual == "" {
		s.Virtual = DetectVirtual(s.Manufacturer, s.Model)
	}
	if s.MemoryMB == 0 {
		total := 0
		for _, m := range s.Memory {
			total += m.SizeMB
		}
		s.MemoryMB = total
	}
	if len(s.NICs) > 32 {
		s.NICs = s.NICs[:32]
	}
	if len(s.Disks) > 64 {
		s.Disks = s.Disks[:64]
	}
	if len(s.Users) > 50 {
		s.Users = s.Users[:50]
	}
	sort.Strings(s.Users)
}

// --- Windows: Platten (Get-PhysicalDisk + Zuverlässigkeitszähler) --------------------------

type winDisk struct {
	Name     string   `json:"name"`
	Model    string   `json:"model"`
	Serial   string   `json:"serial"`
	Firmware string   `json:"firmware"`
	Size     float64  `json:"size"`
	Media    string   `json:"media"`
	Bus      string   `json:"bus"`
	Health   string   `json:"health"`
	Temp     *float64 `json:"temp"`
	Wear     *int     `json:"wear"`
	Hours    *int     `json:"hours"`
	ReadErr  *int     `json:"read_err"`
	WriteErr *int     `json:"write_err"`
	Predict  *bool    `json:"predict"`
}

var winMedia = map[string]string{"3": "HDD", "4": "SSD", "5": "SCM", "hdd": "HDD", "ssd": "SSD", "scm": "SCM"}
var winBus = map[string]string{"1": "SCSI", "3": "ATA", "6": "Fibre Channel", "7": "USB", "8": "RAID", "9": "iSCSI",
	"10": "SAS", "11": "SATA", "12": "SD", "13": "MMC", "15": "Datei", "16": "Speicherplätze", "17": "NVMe"}

// ParseWinDisks wertet das JSON des Platten-Skripts aus.
func ParseWinDisks(text string) ([]SpecsDisk, error) {
	text = strings.TrimSpace(text)
	if text == "" {
		return nil, nil
	}
	var raw []winDisk
	if strings.HasPrefix(text, "{") {
		var one winDisk
		if err := json.Unmarshal([]byte(text), &one); err != nil {
			return nil, err
		}
		raw = []winDisk{one}
	} else if err := json.Unmarshal([]byte(text), &raw); err != nil {
		return nil, err
	}
	out := make([]SpecsDisk, 0, len(raw))
	for _, w := range raw {
		d := SpecsDisk{Name: w.Name, Model: strings.TrimSpace(w.Model), Serial: strings.TrimSpace(w.Serial),
			Firmware: strings.TrimSpace(w.Firmware), Media: winMedia[strings.ToLower(w.Media)],
			Bus: w.Bus, PowerOnHours: w.Hours, WearPercent: w.Wear}
		if b, ok := winBus[w.Bus]; ok {
			d.Bus = b
		}
		if d.Bus == "NVMe" {
			d.Media = "NVMe"
		}
		if w.Size > 0 {
			d.SizeGB = round1(w.Size / 1e9)
		}
		if w.Temp != nil && *w.Temp > 0 && *w.Temp < 150 {
			d.TempC = w.Temp
		}
		errs := 0
		for _, p := range []*int{w.ReadErr, w.WriteErr} {
			if p != nil {
				errs += *p
			}
		}
		if errs > 0 {
			d.MediaErrors = intp(errs)
		}
		switch normHealth(w.Health) {
		case "healthy":
			t := true
			d.SmartPassed = &t
		case "warning":
			d.Health = "warning"
			d.Notes = append(d.Notes, "Windows meldet Zustand „Warnung“")
		case "unhealthy":
			f := false
			d.SmartPassed = &f
			d.Notes = append(d.Notes, "Windows meldet Zustand „Fehlerhaft“")
		}
		if w.Predict != nil && *w.Predict {
			f := false
			d.SmartPassed = &f
			d.Notes = append(d.Notes, "SMART sagt Ausfall voraus")
		}
		RateDisk(&d)
		out = append(out, d)
	}
	return out, nil
}

// ParseHwEvents liest Ereignisse, die ein Skript schon fertig als JSON liefert.
func ParseHwEvents(text string) ([]HwEvent, error) {
	text = strings.TrimSpace(text)
	if text == "" || text == "null" {
		return nil, nil
	}
	if strings.HasPrefix(text, "{") {
		text = "[" + text + "]"
	}
	var evs []HwEvent
	if err := json.Unmarshal([]byte(text), &evs); err != nil {
		return nil, err
	}
	out := evs[:0]
	for _, e := range evs {
		if e.Key == "" || e.Title == "" {
			continue
		}
		if e.Severity != "critical" {
			e.Severity = "warning"
		}
		e.Title, e.Detail = truncate(e.Title, 200), truncate(e.Detail, 500)
		out = append(out, e)
	}
	return out, nil
}
