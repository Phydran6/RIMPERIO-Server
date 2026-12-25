// ---------------------------------------------------------------------------
// Datei:        logs_linux_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Test der journald-Quelle mit einem nachgebildeten journalctl:
//               Übernahme der Leseposition des früheren Log-Agents, Filtern,
//               Position über gefilterte Zeilen hinweg, Commit.
// ---------------------------------------------------------------------------

//go:build linux

package core

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const fakeJournalctl = `#!/bin/sh
case "$*" in
  --version) echo 'systemd 252 (252.39-1~deb12u1)' ;;
  *"-n 1"*) echo '{"__CURSOR":"neu","PRIORITY":"6","MESSAGE":"x"}' ;;
  *"--after-cursor alt --output-fields="*",MESSAGE")
    echo '{"__CURSOR":"c1","PRIORITY":"3","SYSLOG_IDENTIFIER":"pveproxy","MESSAGE":"Fehler eins"}'
    echo '{"__CURSOR":"c2","PRIORITY":"7","SYSLOG_IDENTIFIER":"pveproxy","MESSAGE":"debug"}'
    echo '{"__CURSOR":"c3","PRIORITY":"4","SYSLOG_IDENTIFIER":"kernel","MESSAGE":"Warnung"}'
    ;;
  *"--after-cursor ungueltig"*) echo "Failed to seek to cursor" >&2; exit 1 ;;
esac
`

func TestJournalReader(t *testing.T) {
	home := t.TempDir()
	bin := t.TempDir()
	if err := os.WriteFile(filepath.Join(bin, "journalctl"), []byte(fakeJournalctl), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin+":"+os.Getenv("PATH"))
	t.Setenv("RIMPERIO_HOME", home)
	t.Setenv("RIMPERIO_PACKAGE", "")
	if err := os.MkdirAll(filepath.Join(home, "var"), 0o700); err != nil {
		t.Fatal(err)
	}
	// Leseposition des früheren Log-Agents
	if err := os.WriteFile(filepath.Join(home, "var", "log-agent.cursor"), []byte("alt\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	r, err := newLogReader()
	if err != nil {
		t.Fatal(err)
	}
	events, pos, more, err := r.Read(newLogSieve(minPrioFor("info"), nil), 500)
	if err != nil {
		t.Fatal(err)
	}
	if more || pos != "c3" || len(events) != 2 {
		t.Fatalf("pos=%q more=%v events=%+v", pos, more, events)
	}
	if events[0].Level != "error" || events[0].Source != "pveproxy" || events[1].Level != "warning" {
		t.Fatalf("events = %+v", events)
	}
	// Nur Warnung und schlimmer
	if ev, _, _, _ := r.Read(newLogSieve(minPrioFor("error"), nil), 500); len(ev) != 1 {
		t.Fatalf("Filter error: %+v", ev)
	}
	if err := r.Commit(pos); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(filepath.Join(home, "var", "agent-logs.cursor"))
	if strings.TrimSpace(string(data)) != "c3" {
		t.Fatalf("Cursor-Datei = %q", data)
	}

	// Ungültiger Cursor → Fehler, Reset setzt "ab jetzt"
	jr := r.(*journalReader)
	jr.cursor = "ungueltig"
	if _, _, _, err := r.Read(newLogSieve(6, nil), 500); err == nil {
		t.Fatal("ungültiger Cursor muss scheitern")
	}
	if err := r.Reset(); err != nil || jr.cursor != "neu" {
		t.Fatalf("Reset: %v cursor=%q", err, jr.cursor)
	}
}
