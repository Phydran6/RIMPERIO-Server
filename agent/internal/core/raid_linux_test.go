//go:build linux

// ---------------------------------------------------------------------------
// Datei:        raid_linux_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: Tests für die schnelle RAID-Meldung (raid_watch.go) und die
//               Angaben zu Platten (disk_linux.go) an einem nachgebauten /sys.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const (
	md6ok = `Personalities : [raid6]
md0 : active raid6 sdd1[2] sdc1[1] sdb1[0]
      1953382464 blocks super 1.2 level 6, 512k chunk, algorithm 2 [3/3] [UUU]

unused devices: <none>
`
	md6check = `Personalities : [raid6]
md0 : active raid6 sdd1[2] sdc1[1] sdb1[0]
      1953382464 blocks super 1.2 level 6, 512k chunk, algorithm 2 [3/3] [UUU]
      [===>.................]  check = 17.0% (1/2) finish=50.2min speed=198264K/sec
`
	md6fail = `Personalities : [raid6]
md0 : active raid6 sdd1[2] sdc1[1] sdb1[0](F)
      1953382464 blocks super 1.2 level 6, 512k chunk, algorithm 2 [3/2] [_UU]
`
	md6rebuild = `Personalities : [raid6]
md0 : active raid6 sde1[3] sdd1[2] sdc1[1]
      1953382464 blocks super 1.2 level 6, 512k chunk, algorithm 2 [3/2] [_UU]
      [=>...................]  recovery =  8.5% (1/2) finish=150.2min speed=198264K/sec
`
)

func TestMdMissingIsCountedOnce(t *testing.T) {
	a := findArray(t, ParseMdstat(md6fail), "md0")
	if a.Total != 3 || a.Missing != 1 || len(a.Members) != 3 {
		t.Errorf("eine Platte von dreien, ohne doppelten Eintrag erwartet: %+v", a)
	}
}

func TestMdSignature(t *testing.T) {
	if mdSignature(md6ok) != mdSignature(md6check) {
		t.Error("ein Prüflauf ist keine Änderung")
	}
	if mdSignature(md6rebuild) != mdSignature(strings.Replace(md6rebuild, "8.5%", "9.9%", 1)) {
		t.Error("Fortschritt ist keine Änderung")
	}
	for _, text := range []string{md6fail, md6rebuild, "Personalities : [raid6]\nunused devices: <none>\n", ""} {
		if mdSignature(md6ok) == mdSignature(text) {
			t.Errorf("Änderung nicht erkannt: %q", text)
		}
	}
}

func TestWatchMdstat(t *testing.T) {
	path := filepath.Join(t.TempDir(), "mdstat")
	put := func(text string) {
		tmp := path + ".neu"
		if err := os.WriteFile(tmp, []byte(text), 0o600); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(tmp, path); err != nil {
			t.Fatal(err)
		}
	}
	put(md6ok)
	stop, hits := make(chan struct{}), make(chan struct{}, 10)
	defer close(stop)
	go watchMdstat(path, 20*time.Millisecond, stop, func() { hits <- struct{}{} })
	expect := func(want bool, what string) {
		t.Helper()
		wait := 300 * time.Millisecond
		if want {
			wait = 5 * time.Second
		}
		select {
		case <-hits:
			if !want {
				t.Errorf("%s: unerwartet gemeldet", what)
			}
		case <-time.After(wait):
			if want {
				t.Errorf("%s: nicht gemeldet", what)
			}
		}
	}
	expect(false, "unverändert")
	put(md6check)
	expect(false, "Prüflauf")
	put(md6fail)
	expect(true, "Ausfall")
	expect(false, "gleicher Ausfall")
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	expect(true, "md-Modul weg")
}

// fakeSys baut /sys und die udev-Datenbank für eine Platte mit Partition nach.
func fakeSys(t *testing.T, root, bus, disk, num string, udev string) {
	t.Helper()
	dir := filepath.Join(root, "sys", "devices", bus, "block", disk)
	files := map[string]string{
		filepath.Join(dir, "dev"):                                  num + "\n",
		filepath.Join(dir, "device", "model"):                      "KURZ            \n",
		filepath.Join(dir, disk+"1", "partition"):                  "1\n",
		filepath.Join(root, "udev", "b"+num):                       udev,
		filepath.Join(root, "sys", "class", "block", ".vorhanden"): "",
	}
	for p, text := range files {
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(text), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	for name, target := range map[string]string{disk: dir, disk + "1": filepath.Join(dir, disk+"1")} {
		if err := os.Symlink(target, filepath.Join(root, "sys", "class", "block", name)); err != nil {
			t.Fatal(err)
		}
	}
}

func TestMembersAndUSB(t *testing.T) {
	root := t.TempDir()
	sys, udev := filepath.Join(root, "sys"), filepath.Join(root, "udev")
	fakeSys(t, root, "pci0000:00/ata1/host0", "sdc", "8:32", "S:x\nE:ID_MODEL=WDC_WD20EFRX\nE:ID_SERIAL_SHORT=WD-1\n")
	fakeSys(t, root, "pci0000:00/ata2/host1", "sde", "8:64", "E:ID_SERIAL_SHORT=WD-NEU\n")
	fakeSys(t, root, "pci0000:00/usb2/2-1/host9", "sdf", "8:80", "")

	if m, s := diskIdentity(sys, udev, "sdc1"); m != "WDC WD20EFRX" || s != "WD-1" {
		t.Errorf("Partition → Platte: %q %q", m, s)
	}
	if m, s := diskIdentity(sys, udev, "sdf"); m != "KURZ" || s != "" {
		t.Errorf("ohne udev-Angaben: %q %q", m, s)
	}
	if !isUSBDisk(sys, "/dev/sdf") || isUSBDisk(sys, "/dev/sdc") || isUSBDisk(sys, "/dev/bus/0") {
		t.Error("USB-Erkennung falsch")
	}

	st := filepath.Join(sys, "block", "md0", "md", "dev-sde1", "state")
	if err := os.MkdirAll(filepath.Dir(st), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(st, []byte("spare\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	arrays := ParseMdstat(md6rebuild)
	enrichMembers(arrays, sys, udev)
	got := map[string]RaidMember{}
	for _, m := range arrays[0].Members {
		got[m.Name] = m
	}
	if len(got) != 3 || got["sde1"].State != "rebuilding" || got["sde1"].Serial != "WD-NEU" || got["sdc1"].State != "ok" {
		t.Errorf("Wiederaufbau: %+v", arrays[0].Members)
	}
}

func TestUsbGap(t *testing.T) {
	if usbGap(map[string]string{"smart /dev/sda sat": "{}"}) != "" {
		t.Error("ohne USB-Platte kein Hinweis")
	}
	outs := splitSections("@@SECTION usb-skip /dev/sdc\n@@SECTION usb-skip /dev/sdb\n@@SECTION smart /dev/sda sat\n{}\n")
	if g := usbGap(outs); !strings.HasSuffix(g, "/dev/sdb, /dev/sdc") {
		t.Errorf("Hinweis: %q", g)
	}
}
