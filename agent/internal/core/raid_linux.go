//go:build linux

// ---------------------------------------------------------------------------
// Datei:        raid_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: RAID unter Linux. Ohne root lesbar: mdadm (/proc/mdstat),
//               Btrfs (/sys/fs/btrfs) und meist ZFS (zpool status). Hardware-
//               Controller (MegaRAID/PERC, Smart Array, Adaptec) brauchen die
//               Werkzeuge der Hersteller und root — läuft der Agent unter
//               seinem Dienstkonto, geht das über das Hilfsskript
//               (sudo -n rimperio-helper storage-report), und nur, wenn ein
//               solcher Controller im System steckt.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"path/filepath"
	"strings"
	"time"
)

var linuxVendorTools = map[string][]string{
	"storcli":  {"storcli64", "storcli", "/opt/MegaRAID/storcli/storcli64", "/opt/MegaRAID/storcli/storcli"},
	"perccli":  {"perccli64", "perccli", "/opt/MegaRAID/perccli/perccli64", "/opt/MegaRAID/perccli/perccli"},
	"megacli":  {"MegaCli64", "megacli", "MegaCli", "/opt/MegaRAID/MegaCli/MegaCli64", "/opt/MegaRAID/MegaCli/MegaCli"},
	"omreport": {"omreport", "/opt/dell/srvadmin/bin/omreport"},
	"ssacli":   {"ssacli", "hpssacli", "hpacucli", "/opt/smartstorageadmin/ssacli/bin/ssacli"},
	"arcconf":  {"arcconf", "/usr/Arcconf/arcconf", "/usr/sbin/arcconf"},
}

// RAID-Treiber im Kernel → Controller-Name für die Anzeige.
var linuxRaidDrivers = map[string]string{
	"megaraid_sas": "Broadcom/LSI MegaRAID bzw. Dell PERC (megaraid_sas)",
	"hpsa":         "HPE Smart Array (hpsa)",
	"cciss":        "HP Smart Array, alt (cciss)",
	"smartpqi":     "HPE/Microchip SmartRAID (smartpqi)",
	"aacraid":      "Adaptec (aacraid)",
	"arcmsr":       "Areca (arcmsr)",
	"3w-9xxx":      "3ware (3w-9xxx)",
	"3w-sas":       "3ware (3w-sas)",
}

// raidControllers nennt die RAID-Controller, deren Treiber ein Gerät bedient.
func raidControllers() []string {
	var out []string
	for drv, label := range linuxRaidDrivers {
		ents, err := os.ReadDir(filepath.Join("/sys/bus/pci/drivers", drv))
		if err != nil {
			continue
		}
		for _, e := range ents {
			if strings.Count(e.Name(), ":") >= 2 { // PCI-Adresse 0000:03:00.0
				out = append(out, label)
				break
			}
		}
	}
	return out
}

func collectRaidPlatform(r *RaidReport) {
	if b, err := os.ReadFile("/proc/mdstat"); err == nil {
		arrays := ParseMdstat(string(b))
		enrichMembers(arrays, "/sys", "/run/udev/data")
		r.addSource("mdadm")
		r.Arrays = append(r.Arrays, arrays...)
	} else if os.IsNotExist(err) {
		// Ohne geladenes md-Modul gibt es sicher keinen Verbund. Das ist eine
		// Aussage: Nach einem Neustart ohne RAID muss der Server "nicht mehr
		// gefunden" melden können.
		r.addSource("mdadm")
	}
	zfsDirect := false
	if hasCmd("zpool") {
		if out, err := runTool(60*time.Second, "zpool", "status"); err == nil {
			zfsDirect = true
			r.addSource("zfs")
			r.Arrays = append(r.Arrays, ParseZpoolStatus(out)...)
		} else if strings.Contains(out, "no pools available") {
			zfsDirect = true
			r.addSource("zfs")
		}
	}
	collectBtrfs(r)

	ctrls := raidControllers()
	needZfs := hasCmd("zpool") && !zfsDirect
	if len(ctrls) == 0 && !needZfs {
		return
	}
	var outs map[string]string
	var rootErr string
	if isRoot() {
		outs, rootErr = rootOutputs(func() (map[string]string, string) {
			o := runVendorTools(linuxVendorTools)
			if needZfs {
				if z, err := runTool(60*time.Second, "zpool", "status"); err == nil {
					o["zpool"] = z
				}
			}
			return o, ""
		})
	} else {
		outs, rootErr = rootOutputs(helperStorageReport)
	}
	if rootErr != "" {
		r.Errors = append(r.Errors, rootErr)
	}
	if z, ok := outs["zpool"]; ok && needZfs {
		r.addSource("zfs")
		r.Arrays = append(r.Arrays, ParseZpoolStatus(z)...)
	}
	applyVendorOutputs(r, outs)
	for _, c := range ctrls {
		hint, known := raidControllerHint(c)
		if !known || coveredBy(hint, r.Sources) {
			continue
		}
		msg := "Werkzeug " + hint + " nicht gefunden – bitte installieren, sonst bleibt ein Plattenausfall unbemerkt."
		if rootErr != "" {
			msg = rootErr
		}
		r.Unmonitored = append(r.Unmonitored, RaidGap{Controller: c, Hint: msg})
	}
}

// helperStorageReport holt die Ausgaben der root-Werkzeuge über das
// Hilfsskript. Zweiter Wert: verständlicher Grund, wenn es nicht geht.
func helperStorageReport() (map[string]string, string) {
	helper := HelperPath()
	if _, err := os.Stat(helper); err != nil {
		return map[string]string{}, "Hardware-RAID braucht root: Hilfsskript fehlt – Agent mit install-agent.sh (--sudo limited) neu einrichten."
	}
	r := Execute(PendingCommand{Shell: "sh", Command: "sudo -n " + shellQuote(helper) + " storage-report", Timeout: 300})
	if r.ExitCode != nil && *r.ExitCode != 0 {
		text := r.Stderr + r.Stdout
		switch {
		case strings.Contains(text, "unbekannte Aufgabe"):
			return map[string]string{}, "Hardware-RAID: Hilfsskript ist älter als dieser Agent – install-agent.sh einmal erneut ausführen, dann wird der Controller gelesen."
		case strings.Contains(text, "password") || strings.Contains(text, "Passwort") || strings.Contains(text, "not allowed"):
			return map[string]string{}, "Hardware-RAID braucht root: sudo-Regel für das Hilfsskript fehlt (Agent mit --sudo limited einrichten)."
		}
		return map[string]string{}, "Hardware-RAID: Hilfsskript meldet einen Fehler: " + truncate(strings.TrimSpace(text), 300)
	}
	return splitSections(r.Stdout), ""
}

// collectBtrfs liest Btrfs-Verbünde (mehrere Platten bzw. RAID-Profil) aus
// /sys/fs/btrfs — ohne root und ohne das btrfs-Werkzeug.
func collectBtrfs(r *RaidReport) {
	ents, err := os.ReadDir("/sys/fs/btrfs")
	if err != nil {
		return
	}
	for _, e := range ents {
		if e.Name() == "features" || !e.IsDir() {
			continue
		}
		dir := filepath.Join("/sys/fs/btrfs", e.Name())
		devs, _ := os.ReadDir(filepath.Join(dir, "devices"))
		profiles := map[string]bool{}
		var levels []string
		for _, kind := range []string{"data", "metadata"} {
			ps, _ := os.ReadDir(filepath.Join(dir, "allocation", kind))
			for _, p := range ps {
				n := p.Name()
				if p.IsDir() && (strings.HasPrefix(n, "raid") || n == "single" || n == "dup") && !profiles[n] {
					profiles[n] = true
					levels = append(levels, n)
				}
			}
		}
		redundant := false
		for p := range profiles {
			if strings.HasPrefix(p, "raid") && p != "raid0" {
				redundant = true
			}
		}
		if len(devs) < 2 && !redundant {
			continue
		}
		r.addSource("btrfs")
		name := strings.TrimSpace(readSys(filepath.Join(dir, "label")))
		if name == "" {
			name = e.Name()[:8]
		}
		a := RaidArray{Source: "btrfs", Name: name, Level: strings.Join(levels, "+"), State: "ok"}
		infos, _ := os.ReadDir(filepath.Join(dir, "devinfo"))
		names := make([]string, 0, len(devs))
		for _, d := range devs {
			names = append(names, d.Name())
		}
		for i, info := range infos {
			m := RaidMember{Name: "devid " + info.Name(), State: "ok"}
			if i < len(names) && len(names) == len(infos) {
				m.Name = names[i] + " (devid " + info.Name() + ")"
			}
			base := filepath.Join(dir, "devinfo", info.Name())
			if strings.TrimSpace(readSys(filepath.Join(base, "missing"))) == "1" {
				m.State, m.Raw = "missing", "missing"
				a.State = worseRaid(a.State, "degraded")
				a.Note = strings.TrimSpace(a.Note + " Platte devid " + info.Name() + " fehlt")
			}
			if errs := btrfsErrors(readSys(filepath.Join(base, "error_stats"))); errs != "" {
				m.Note = errs
				a.State = worseRaid(a.State, "degraded")
				a.Note = strings.TrimSpace(a.Note + " Fehlerzähler devid " + info.Name() + ": " + errs)
			}
			a.Members = append(a.Members, m)
		}
		r.Arrays = append(r.Arrays, a)
	}
}

func readSys(path string) string {
	b, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return string(b)
}

// btrfsErrors fasst error_stats zusammen ("" = alles 0).
func btrfsErrors(text string) string {
	var parts []string
	for _, line := range strings.Split(text, "\n") {
		f := strings.Fields(line)
		if len(f) == 2 && f[1] != "0" {
			parts = append(parts, strings.TrimSuffix(f[0], "_errs")+"="+f[1])
		}
	}
	return strings.Join(parts, ", ")
}
