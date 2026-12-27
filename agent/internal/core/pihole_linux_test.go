//go:build linux

// ---------------------------------------------------------------------------
// Datei:        pihole_linux_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.16.30.00
//
// Beschreibung: Suche und Update von Pi-hole über das echte Hilfsskript. Läuft
//               nur im Container von test-pihole.sh (RIMPERIO_TEST_PIHOLE sagt,
//               was herauskommen soll), sonst übersprungen.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"strings"
	"testing"
)

func TestPiholeOnSystem(t *testing.T) {
	want := os.Getenv("RIMPERIO_TEST_PIHOLE") // ok | Text der erwarteten Fehlermeldung
	if want == "" {
		t.Skip("RIMPERIO_TEST_PIHOLE nicht gesetzt")
	}
	u := piholeScan()
	t.Logf("Suche: %+v", u)
	if u == nil {
		t.Fatal("die Suche findet kein Update")
	}
	res, err := patchApply([]string{piholeID})
	t.Logf("Ergebnis: %+v", res)
	if want != "ok" {
		if err == nil || len(res.Failed) != 1 || !strings.Contains(res.Failed[0].Error, want) {
			t.Fatalf("Fehler mit %q erwartet, bekommen %v", want, err)
		}
		return
	}
	if err != nil || len(res.Installed) != 1 || len(res.Failed) != 0 {
		t.Fatalf("Update gescheitert: %v", err)
	}
	if u := piholeScan(); u != nil {
		t.Errorf("nach dem Update weiter offen: %+v", u)
	}
}
