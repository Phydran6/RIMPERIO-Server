//go:build !windows

// ---------------------------------------------------------------------------
// Datei:        exec_unix_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.01.20.00.00
//
// Beschreibung: Tests für Execute: Kindprozess mit offener Ausgabe, Zeitlimit,
//               Exitcode.
// ---------------------------------------------------------------------------

package core

import (
	"strings"
	"testing"
	"time"
)

// Ein vom Befehl gestartetes Programm, das die Ausgabe offen hält, darf
// Execute nicht blockieren (früher: bis das Programm endete, notfalls ewig).
func TestExecuteChildHoldsPipe(t *testing.T) {
	old := execWaitDelay
	execWaitDelay = 300 * time.Millisecond
	defer func() { execWaitDelay = old }()

	start := time.Now()
	r := Execute(PendingCommand{ID: 1, Shell: "sh", Command: "sleep 20 & echo hallo", Timeout: 30})
	if d := time.Since(start); d > 5*time.Second {
		t.Fatalf("Execute wartete %s auf den Kindprozess", d)
	}
	if r.Status != "done" || r.ExitCode == nil || *r.ExitCode != 0 {
		t.Fatalf("Status %q, Exitcode %v", r.Status, r.ExitCode)
	}
	if !strings.Contains(r.Stdout, "hallo") || !strings.Contains(r.Stderr, "läuft weiter") {
		t.Fatalf("stdout %q, stderr %q", r.Stdout, r.Stderr)
	}
}

// Beim Zeitlimit kommt das Ergebnis, auch wenn ein Kindprozess weiterläuft.
func TestExecuteTimeoutChildHoldsPipe(t *testing.T) {
	old := execWaitDelay
	execWaitDelay = 300 * time.Millisecond
	defer func() { execWaitDelay = old }()

	start := time.Now()
	r := Execute(PendingCommand{ID: 2, Shell: "sh", Command: "sleep 20 & sleep 20", Timeout: 1})
	if d := time.Since(start); d > 5*time.Second {
		t.Fatalf("Execute brauchte %s trotz Zeitlimit 1s", d)
	}
	if r.Status != "timeout" {
		t.Fatalf("Status %q, erwartet timeout", r.Status)
	}
}

func TestExecuteExitCode(t *testing.T) {
	r := Execute(PendingCommand{ID: 3, Shell: "sh", Command: "echo kaputt >&2; exit 3", Timeout: 10})
	if r.Status != "error" || r.ExitCode == nil || *r.ExitCode != 3 || !strings.Contains(r.Stderr, "kaputt") {
		t.Fatalf("Status %q, Exitcode %v, stderr %q", r.Status, r.ExitCode, r.Stderr)
	}
}
