//go:build linux

// ---------------------------------------------------------------------------
// Datei:        specs_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: Specs und Hardware-Zustand unter Linux.
//
//               Ohne root: /sys/class/dmi/id, /sys/block, /sys/class/net,
//               EDAC-Zähler, Kernel-Journal (Gruppe systemd-journal), lspci.
//               Mit root (Hilfsskript "hw-report" über sudo, als root direkt):
//               dmidecode (RAM-Riegel, Seriennummern) und SMART aller Platten
//               außer denen am USB: Manche Adapter hängen sich daran auf.
//               Fehlt das, steht der Grund in "gaps" – die übrigen Angaben
//               kommen trotzdem.
// ---------------------------------------------------------------------------

package core

import (
	"net"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/shirou/gopsutil/v4/cpu"
	"github.com/shirou/gopsutil/v4/host"
	"github.com/shirou/gopsutil/v4/mem"
)

const hwRootEvery = 15 * time.Minute

var hwRoot struct {
	mu   sync.Mutex
	at   time.Time
	outs map[string]string
	err  string
}

// hwRootOutputs liefert dmidecode und SMART, höchstens alle 15 Minuten neu.
func hwRootOutputs() (map[string]string, string) {
	hwRoot.mu.Lock()
	defer hwRoot.mu.Unlock()
	if hwRoot.outs == nil || time.Since(hwRoot.at) >= hwRootEvery {
		if isRoot() {
			hwRoot.outs, hwRoot.err = directHwReport(), ""
		} else {
			hwRoot.outs, hwRoot.err = helperHwReport()
		}
		hwRoot.at = time.Now()
	}
	return hwRoot.outs, hwRoot.err
}

// directHwReport macht als root dasselbe wie "rimperio-helper hw-report".
func directHwReport() map[string]string {
	outs := map[string]string{}
	if p := findTool([]string{"dmidecode", "/usr/sbin/dmidecode"}); p != "" {
		if o, err := runTool(60*time.Second, p, "-t", "0,1,2,3,4,16,17"); err == nil {
			outs["dmidecode"] = o
		}
	}
	smart := findTool([]string{"smartctl", "/usr/sbin/smartctl", "/usr/local/sbin/smartctl"})
	if smart == "" {
		return outs
	}
	scan, _ := runTool(60*time.Second, smart, "--scan")
	for i, line := range strings.Split(scan, "\n") {
		f := strings.Fields(line)
		if i >= 64 || len(f) < 3 || !strings.HasPrefix(f[0], "/dev/") {
			continue
		}
		if isUSBDisk("/sys", f[0]) {
			outs["usb-skip "+f[0]] = ""
			continue
		}
		o, _ := runTool(60*time.Second, smart, "-a", "-j", "-d", f[2], f[0])
		outs["smart "+f[0]+" "+f[2]] = o
	}
	return outs
}

func helperHwReport() (map[string]string, string) {
	helper := HelperPath()
	if _, err := os.Stat(helper); err != nil {
		return map[string]string{}, "SMART und RAM-Riegel brauchen root: Hilfsskript fehlt – Agent mit install-agent.sh (--sudo limited) neu einrichten."
	}
	r := Execute(PendingCommand{Shell: "sh", Command: "sudo -n " + shellQuote(helper) + " hw-report", Timeout: 600})
	if r.ExitCode != nil && *r.ExitCode != 0 {
		text := r.Stderr + r.Stdout
		switch {
		case strings.Contains(text, "unbekannte Aufgabe"):
			return map[string]string{}, "SMART und RAM-Riegel: Hilfsskript ist älter als dieser Agent – install-agent.sh einmal erneut ausführen."
		case strings.Contains(text, "password") || strings.Contains(text, "Passwort") || strings.Contains(text, "not allowed"):
			return map[string]string{}, "SMART und RAM-Riegel brauchen root: sudo-Regel für das Hilfsskript fehlt (Agent mit --sudo limited einrichten)."
		}
		return map[string]string{}, "SMART und RAM-Riegel: Hilfsskript meldet einen Fehler: " + truncate(strings.TrimSpace(text), 300)
	}
	return splitSections(r.Stdout), ""
}

// linuxDisks: SMART aus dem hw-report, sonst die Angaben aus /sys/block.
func linuxDisks(outs map[string]string) (disks []SpecsDisk, smart bool) {
	seen := map[string]bool{}
	for key, text := range outs {
		if !strings.HasPrefix(key, "smart ") {
			continue
		}
		d, ok := ParseSmartctl(text)
		if !ok {
			continue
		}
		f := strings.Fields(key)
		if d.Name == "" && len(f) > 1 {
			d.Name = f[1]
		}
		id := d.Serial
		if id == "" {
			id = d.Name
		}
		if seen[id] {
			continue
		}
		seen[id] = true
		smart = true
		disks = append(disks, d)
	}
	all := sysfsDisks()
	if !smart {
		sortDisks(all)
		return all, false
	}
	// USB-Platten ohne SMART trotzdem zeigen (Zustand unbekannt).
	for _, d := range all {
		if _, skipped := outs["usb-skip "+d.Name]; skipped {
			disks = append(disks, d)
		}
	}
	sortDisks(disks)
	return disks, true
}

// usbGap nennt die Platten, deren SMART bewusst nicht gelesen wird ("" = keine).
func usbGap(outs map[string]string) string {
	var devs []string
	for key := range outs {
		if d, ok := strings.CutPrefix(key, "usb-skip "); ok {
			devs = append(devs, d)
		}
	}
	if len(devs) == 0 {
		return ""
	}
	sort.Strings(devs)
	return "SMART wird bei USB-Platten nicht abgefragt (manche Adapter hängen sich daran auf): " + strings.Join(devs, ", ")
}

// sysfsDisks: physische Platten aus /sys/block, ohne sie anzusprechen.
func sysfsDisks() (disks []SpecsDisk) {
	ents, _ := os.ReadDir("/sys/block")
	for _, e := range ents {
		n := e.Name()
		if strings.HasPrefix(n, "loop") || strings.HasPrefix(n, "ram") || strings.HasPrefix(n, "zram") ||
			strings.HasPrefix(n, "dm-") || strings.HasPrefix(n, "md") || strings.HasPrefix(n, "sr") ||
			strings.HasPrefix(n, "nbd") || strings.HasPrefix(n, "fd") {
			continue
		}
		base := filepath.Join("/sys/block", n)
		if _, err := os.Stat(filepath.Join(base, "device")); err != nil {
			continue
		}
		d := SpecsDisk{Name: "/dev/" + n, Health: "unknown"}
		d.Model, d.Serial = diskIdentity("/sys", "/run/udev/data", n)
		if sz, err := strconv.ParseFloat(strings.TrimSpace(readSys(filepath.Join(base, "size"))), 64); err == nil && sz > 0 {
			d.SizeGB = round1(sz * 512 / 1e9)
		}
		switch {
		case strings.HasPrefix(n, "nvme"):
			d.Media, d.Bus = "NVMe", "NVMe"
		case strings.TrimSpace(readSys(filepath.Join(base, "queue", "rotational"))) == "1":
			d.Media = "HDD"
		default:
			d.Media = "SSD"
		}
		if strings.HasPrefix(n, "mmcblk") {
			d.Media, d.Bus = "SD/eMMC", "MMC"
		}
		disks = append(disks, d)
	}
	return disks
}

func sortDisks(d []SpecsDisk) {
	for i := 1; i < len(d); i++ {
		for j := i; j > 0 && d[j].Name < d[j-1].Name; j-- {
			d[j], d[j-1] = d[j-1], d[j]
		}
	}
}

func collectSpecsPlatform(s *Specs) {
	dmi := func(f string) string { return dmiClean(readSys("/sys/class/dmi/id/" + f)) }
	s.Manufacturer, s.Model, s.Serial, s.SKU = dmi("sys_vendor"), dmi("product_name"), dmi("product_serial"), dmi("product_sku")
	s.BIOS = SpecsBIOS{Vendor: dmi("bios_vendor"), Version: dmi("bios_version"), Date: dmi("bios_date")}
	s.Board = SpecsBoard{Manufacturer: dmi("board_vendor"), Product: dmi("board_name"), Version: dmi("board_version"), Serial: dmi("board_serial")}
	if n, err := strconv.Atoi(dmi("chassis_type")); err == nil {
		s.Chassis = chassisName(n)
	}
	if s.Model == "" {
		// Einplatinenrechner (Raspberry Pi …): Modell aus dem Device Tree
		s.Model = strings.TrimRight(strings.TrimSpace(readSys("/proc/device-tree/model")), "\x00")
	}
	if _, err := os.Stat("/sys/firmware/efi"); err == nil {
		s.BIOS.Mode = "UEFI"
		sb := readSys("/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c")
		if len(sb) >= 5 {
			on := sb[4] == 1
			s.Security.SecureBoot = &on
		}
	} else if s.BIOS.Vendor != "" {
		s.BIOS.Mode = "BIOS"
	}

	outs, rootErr := hwRootOutputs()
	if d, ok := outs["dmidecode"]; ok && strings.TrimSpace(d) != "" {
		ApplyDmidecode(s, d)
	} else if rootErr != "" {
		s.Gaps = append(s.Gaps, rootErr)
	} else if findTool([]string{"dmidecode", "/usr/sbin/dmidecode"}) == "" {
		s.Gaps = append(s.Gaps, "RAM-Riegel und Seriennummern: dmidecode ist nicht installiert.")
	}
	disks, smart := linuxDisks(outs)
	s.Disks = disks
	usb := usbGap(outs)
	if usb != "" {
		s.Gaps = append(s.Gaps, usb)
	}
	if !smart && len(disks) > 0 && usb == "" {
		switch {
		case rootErr != "":
			if len(s.Gaps) == 0 || s.Gaps[len(s.Gaps)-1] != rootErr {
				s.Gaps = append(s.Gaps, rootErr)
			}
		case findTool([]string{"smartctl", "/usr/sbin/smartctl", "/usr/local/sbin/smartctl"}) == "":
			s.Gaps = append(s.Gaps, "SMART: smartmontools ist nicht installiert – Plattenausfälle werden nicht vorhergesagt.")
		}
	}

	if len(s.CPUs) == 0 {
		if ci, err := cpu.Info(); err == nil && len(ci) > 0 {
			cores, _ := cpu.Counts(false)
			s.CPUs = []SpecsCPU{{Name: strings.TrimSpace(ci[0].ModelName), Cores: cores, Threads: runtime.NumCPU(), MaxMHz: int(ci[0].Mhz)}}
			if s.CPUs[0].Name == "" {
				s.CPUs[0].Name = ci[0].VendorID + " " + ci[0].Family
			}
		}
	}
	if vm, err := mem.VirtualMemory(); err == nil && s.MemoryMB == 0 {
		s.MemoryMB = int(vm.Total / mib)
	}
	s.GPUs = linuxGPUs()
	s.NICs = linuxNICs()

	osr := parseOSRelease(readSys("/etc/os-release"))
	s.OS = SpecsOS{Name: firstNonEmpty(osr["PRETTY_NAME"], osr["NAME"]), Version: osr["VERSION_ID"], Arch: runtime.GOARCH}
	if info, err := host.Info(); err == nil {
		s.OS.Kernel = info.KernelVersion
		s.OS.Arch = firstNonEmpty(info.KernelArch, s.OS.Arch)
		if info.BootTime > 0 {
			s.OS.LastBoot = time.Unix(int64(info.BootTime), 0).UTC().Format(time.RFC3339)
		}
		if s.Virtual == "" && info.VirtualizationRole == "guest" && info.VirtualizationSystem != "" {
			s.Virtual = info.VirtualizationSystem
		}
	}
	if fi, err := os.Stat("/etc/machine-id"); err == nil {
		s.OS.InstallDate = fi.ModTime().UTC().Format("2006-01-02")
	}
	if tz, err := os.Readlink("/etc/localtime"); err == nil {
		if i := strings.Index(tz, "zoneinfo/"); i >= 0 {
			s.OS.Timezone = tz[i+len("zoneinfo/"):]
		}
	}
	if users, err := host.Users(); err == nil {
		seen := map[string]bool{}
		for _, u := range users {
			if u.User != "" && !seen[u.User] {
				seen[u.User] = true
				s.Users = append(s.Users, u.User)
			}
		}
	}
	if b, err := os.ReadFile("/sys/class/tpm/tpm0/tpm_version_major"); err == nil {
		s.Security.TPM = strings.TrimSpace(string(b)) + ".0"
	} else if _, err := os.Stat("/sys/class/tpm/tpm0"); err == nil {
		s.Security.TPM = "vorhanden"
	}
	s.Security.Encryption = linuxEncryption()
	s.Security.Checks = linuxSecurityChecks()
	finishSpecs(s)
}

func parseOSRelease(text string) map[string]string {
	m := map[string]string{}
	for _, line := range strings.Split(text, "\n") {
		k, v, ok := strings.Cut(strings.TrimSpace(line), "=")
		if ok {
			m[k] = strings.Trim(v, `"'`)
		}
	}
	return m
}

// linuxGPUs liest Grafikkarten aus "lspci -mm" (falls installiert).
func linuxGPUs() []SpecsGPU {
	p := findTool([]string{"lspci"})
	if p == "" {
		return nil
	}
	out, err := runTool(15*time.Second, p, "-mm")
	if err != nil {
		return nil
	}
	return ParseLspciGPUs(out)
}

// ParseLspciGPUs: Zeilen von "lspci -mm" mit Grafik-Klasse.
func ParseLspciGPUs(out string) []SpecsGPU {
	var gpus []SpecsGPU
	for _, line := range strings.Split(out, "\n") {
		f := quotedFields(line)
		if len(f) < 4 {
			continue
		}
		cls := strings.ToLower(f[1])
		if !strings.Contains(cls, "vga") && !strings.Contains(cls, "3d controller") && !strings.Contains(cls, "display controller") {
			continue
		}
		gpus = append(gpus, SpecsGPU{Name: strings.TrimSpace(f[2] + " " + f[3])})
	}
	return gpus
}

// quotedFields zerlegt `00:02.0 "VGA …" "Intel" "UHD"` in seine Felder.
func quotedFields(line string) []string {
	var out []string
	var cur strings.Builder
	in := false
	for _, r := range line {
		switch {
		case r == '"':
			if in {
				out = append(out, cur.String())
				cur.Reset()
			}
			in = !in
		case in:
			cur.WriteRune(r)
		case r == ' ':
			if cur.Len() > 0 {
				out = append(out, cur.String())
				cur.Reset()
			}
		default:
			cur.WriteRune(r)
		}
	}
	if cur.Len() > 0 {
		out = append(out, cur.String())
	}
	return out
}

// linuxNICs: nur echte Netzwerkkarten (mit Gerät), keine Brücken, veth, Docker.
func linuxNICs() []SpecsNIC {
	ifaces, err := net.Interfaces()
	if err != nil {
		return nil
	}
	var out []SpecsNIC
	for _, i := range ifaces {
		base := filepath.Join("/sys/class/net", i.Name)
		if _, err := os.Stat(filepath.Join(base, "device")); err != nil {
			continue
		}
		n := SpecsNIC{Name: i.Name, MAC: i.HardwareAddr.String(),
			Up: strings.TrimSpace(readSys(filepath.Join(base, "operstate"))) == "up"}
		if sp, err := strconv.Atoi(strings.TrimSpace(readSys(filepath.Join(base, "speed")))); err == nil && sp > 0 {
			n.SpeedMbps = sp
		}
		if l, err := os.Readlink(filepath.Join(base, "device", "driver")); err == nil {
			n.Driver = filepath.Base(l)
		}
		if _, err := os.Stat(filepath.Join(base, "wireless")); err == nil {
			n.Description = "WLAN"
		}
		addrs, _ := i.Addrs()
		for _, a := range addrs {
			if ipn, ok := a.(*net.IPNet); ok && !ipn.IP.IsLinkLocalUnicast() {
				n.IPs = append(n.IPs, ipn.IP.String())
			}
		}
		out = append(out, n)
	}
	return out
}

// linuxEncryption: verschlüsselte Geräte (LUKS/dm-crypt) aus /sys/block/dm-*.
func linuxEncryption() []string {
	ents, _ := os.ReadDir("/sys/block")
	var out []string
	for _, e := range ents {
		if !strings.HasPrefix(e.Name(), "dm-") {
			continue
		}
		uuid := strings.TrimSpace(readSys(filepath.Join("/sys/block", e.Name(), "dm", "uuid")))
		if strings.HasPrefix(uuid, "CRYPT-") {
			name := strings.TrimSpace(readSys(filepath.Join("/sys/block", e.Name(), "dm", "name")))
			kind := strings.ToLower(strings.SplitN(strings.TrimPrefix(uuid, "CRYPT-"), "-", 2)[0])
			out = append(out, kind+": "+name)
		}
	}
	return out
}

func collectHwHealthPlatform(h *HwHealth) {
	outs, rootErr := hwRootOutputs()
	disks, smart := linuxDisks(outs)
	if smart {
		h.Sources = append(h.Sources, "smart")
		h.Disks = disks
	}
	if usb := usbGap(outs); usb != "" {
		h.Gaps = append(h.Gaps, usb)
	} else if !smart && len(disks) > 0 {
		if rootErr != "" {
			h.Gaps = append(h.Gaps, rootErr)
		} else {
			h.Gaps = append(h.Gaps, "SMART: smartmontools ist nicht installiert – Plattenausfälle werden nicht vorhergesagt.")
		}
	}
	if evs, ok := edacEvents(); ok {
		h.Sources = append(h.Sources, "edac")
		h.Events = append(h.Events, evs...)
	}
	if lines, ok := kernelLogLines(); ok {
		h.Sources = append(h.Sources, "kernel-log")
		h.Events = append(h.Events, ClassifyKernelLog(lines)...)
	} else {
		h.Gaps = append(h.Gaps, "Kernel-Log nicht lesbar (Gruppe systemd-journal fehlt?) – RAM- und Plattenfehler aus dem Kernel werden nicht erkannt.")
	}
}

// edacEvents liest die Fehlerzähler des Speichercontrollers (ECC). Die
// Zähler laufen seit dem Start; nach einem Neustart sind sie wieder 0.
func edacEvents() ([]HwEvent, bool) {
	mcs, _ := filepath.Glob("/sys/devices/system/edac/mc/mc[0-9]*")
	if len(mcs) == 0 {
		return nil, false
	}
	var out []HwEvent
	for _, mc := range mcs {
		ce, _ := strconv.Atoi(strings.TrimSpace(readSys(filepath.Join(mc, "ce_count"))))
		ue, _ := strconv.Atoi(strings.TrimSpace(readSys(filepath.Join(mc, "ue_count"))))
		if ce == 0 && ue == 0 {
			continue
		}
		var bad []string
		dimms, _ := filepath.Glob(filepath.Join(mc, "dimm[0-9]*"))
		if len(dimms) == 0 {
			dimms, _ = filepath.Glob(filepath.Join(mc, "rank[0-9]*"))
		}
		for _, d := range dimms {
			c, _ := strconv.Atoi(strings.TrimSpace(readSys(filepath.Join(d, "dimm_ce_count"))))
			u, _ := strconv.Atoi(strings.TrimSpace(readSys(filepath.Join(d, "dimm_ue_count"))))
			if c+u > 0 {
				label := firstNonEmpty(strings.TrimSpace(readSys(filepath.Join(d, "dimm_label"))), filepath.Base(d))
				bad = append(bad, label+": "+strconv.Itoa(c)+" korrigiert, "+strconv.Itoa(u)+" nicht korrigierbar")
			}
		}
		name := filepath.Base(mc)
		detail := strings.Join(bad, "; ")
		if ue > 0 {
			out = append(out, HwEvent{Kind: "memory", Key: "edac:ue:" + name, Severity: "critical", Count: ue,
				Title: "Nicht korrigierbare Speicherfehler (" + strconv.Itoa(ue) + "×, " + name + ")", Detail: detail})
		}
		if ce > 0 {
			out = append(out, HwEvent{Kind: "memory", Key: "edac:ce:" + name, Severity: "warning", Count: ce,
				Title: "Korrigierte Speicherfehler (ECC, " + strconv.Itoa(ce) + "× seit Start, " + name + ")", Detail: detail})
		}
	}
	return out, true
}

// kernelLogLines: Warnungen und Fehler des Kernels der letzten 24 Stunden.
func kernelLogLines() ([]string, bool) {
	jc := findTool([]string{"journalctl"})
	if jc == "" {
		return nil, false
	}
	out, err := runTool(60*time.Second, jc, "-k", "-p", "warning", "--since", "-24h", "--no-pager", "-q", "-o", "short-iso")
	if err != nil && strings.TrimSpace(out) == "" {
		return nil, false
	}
	lines := strings.Split(out, "\n")
	if len(lines) > 20000 {
		lines = lines[len(lines)-20000:]
	}
	return lines, true
}
