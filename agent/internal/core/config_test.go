// ---------------------------------------------------------------------------
// Datei:        config_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.11.16.00.00
//
// Beschreibung: Die Einrichtung meldet sich erst am Server an, wenn die
//               Konfiguration geschrieben werden kann. Sonst wäre das Gerät
//               dort angemeldet und die Einladung verbraucht, ohne dass der
//               Rechner sein Token kennt.
// ---------------------------------------------------------------------------

package core

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestEnrollAndSaveChecksConfigFirst(t *testing.T) {
	if fileExists(filepath.Join(legacyConfigDir, "agent.json")) {
		t.Skip("ältere Installation unter " + legacyConfigDir + " vorhanden")
	}
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		http.Error(w, "nicht erwartet", http.StatusTeapot)
	}))
	defer srv.Close()

	// HomeDir/etc ist eine Datei: das Verzeichnis lässt sich nicht anlegen.
	home := t.TempDir()
	if err := os.WriteFile(filepath.Join(home, "etc"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("RIMPERIO_HOME", home)

	if _, err := EnrollAndSave(srv.URL, "lbe_test", "Standard", "", false); err == nil {
		t.Fatal("Fehler erwartet")
	}
	if n := calls.Load(); n != 0 {
		t.Fatalf("Server %d-mal gefragt, obwohl die Konfiguration nicht schreibbar ist", n)
	}
}

func TestPrepareConfigLeavesFileUntouched(t *testing.T) {
	if fileExists(filepath.Join(legacyConfigDir, "agent.json")) {
		t.Skip("ältere Installation unter " + legacyConfigDir + " vorhanden")
	}
	t.Setenv("RIMPERIO_HOME", t.TempDir())
	if err := PrepareConfig(); err != nil {
		t.Fatal(err)
	}
	if entries, _ := os.ReadDir(ConfigDir()); len(entries) != 0 {
		t.Fatalf("Probedatei liegengeblieben: %v", entries)
	}
	if err := os.WriteFile(ConfigPath(), []byte(`{"server_url":"x"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := PrepareConfig(); err != nil {
		t.Fatal(err)
	}
	if data, _ := os.ReadFile(ConfigPath()); string(data) != `{"server_url":"x"}` {
		t.Fatalf("Konfiguration verändert: %q", data)
	}
}
