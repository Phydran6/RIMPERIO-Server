//go:build linux

// ---------------------------------------------------------------------------
// Datei:        disk_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: Angaben zu Platten aus /sys und der udev-Datenbank, ohne die
//               Platte anzusprechen: Modell und Seriennummer (RAID-Mitglieder),
//               hängt sie am USB (dann kein smartctl).
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"path/filepath"
	"strings"
)

// diskIdentity liefert Modell und Seriennummer zu einem Blockgerät (sdb, sdb1,
// nvme0n1p2). Leer, wenn das System sie nicht kennt.
func diskIdentity(sys, udev, dev string) (model, serial string) {
	dir, err := filepath.EvalSymlinks(filepath.Join(sys, "class", "block", dev))
	if err != nil {
		return "", ""
	}
	if _, err := os.Stat(filepath.Join(dir, "partition")); err == nil {
		dir = filepath.Dir(dir) // Partition: die Platte darüber
	}
	model = strings.TrimSpace(readSys(filepath.Join(dir, "device", "model")))
	serial = strings.TrimSpace(readSys(filepath.Join(dir, "device", "serial")))
	if serial == "" {
		props := map[string]string{}
		num := strings.TrimSpace(readSys(filepath.Join(dir, "dev")))
		for _, line := range strings.Split(readSys(filepath.Join(udev, "b"+num)), "\n") {
			if k, v, ok := strings.Cut(strings.TrimPrefix(line, "E:"), "="); ok && strings.HasPrefix(line, "E:") {
				props[k] = strings.TrimSpace(v)
			}
		}
		serial = firstNonEmpty(props["ID_SERIAL_SHORT"], props["ID_SCSI_SERIAL"])
		if m := props["ID_MODEL"]; m != "" {
			model = strings.ReplaceAll(m, "_", " ")
		}
	}
	return model, serial
}

// isUSBDisk: Das Gerät (/dev/sdb) hängt am USB. Manche USB-Adapter hängen sich
// an smartctl auf; der Kernel setzt sie dann zurück, auch mitten in einer Kopie.
func isUSBDisk(sys, dev string) bool {
	p, err := filepath.EvalSymlinks(filepath.Join(sys, "class", "block", filepath.Base(dev)))
	return err == nil && strings.Contains(p, "/usb")
}

// enrichMembers ergänzt mdadm-Mitglieder um Modell und Seriennummer. mdstat
// zeigt eine Platte im Wiederaufbau wie eine gesunde – den Unterschied macht
// md/dev-*/state ("spare" statt "in_sync").
func enrichMembers(arrays []RaidArray, sys, udev string) {
	for i := range arrays {
		a := &arrays[i]
		rebuilding := 0
		for j := range a.Members {
			m := &a.Members[j]
			if m.State == "missing" {
				continue
			}
			m.Model, m.Serial = diskIdentity(sys, udev, m.Name)
			st := readSys(filepath.Join(sys, "block", a.Name, "md", "dev-"+m.Name, "state"))
			if m.State == "ok" && a.Missing > 0 && strings.Contains(st, "spare") {
				m.State, m.Raw = "rebuilding", "spare"
				rebuilding++
			}
		}
		// Der Platz der neuen Platte zählt in mdstat als fehlend: nicht doppelt nennen.
		kept := a.Members[:0]
		for _, m := range a.Members {
			if m.State == "missing" && rebuilding > 0 {
				rebuilding--
				continue
			}
			kept = append(kept, m)
		}
		a.Members = kept
	}
}
