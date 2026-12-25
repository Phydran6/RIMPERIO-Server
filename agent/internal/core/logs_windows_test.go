// ---------------------------------------------------------------------------
// Datei:        logs_windows_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Test der Log-Quelle gegen das echte Ereignisprotokoll. Läuft
//               in der CI auf dem Windows-Runner (Auftrag msi), der als
//               Administrator auch das Sicherheitsprotokoll lesen darf.
// ---------------------------------------------------------------------------

//go:build windows

package core

import (
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func createEvent(t *testing.T, kind, text string) {
	t.Helper()
	out, err := exec.Command("eventcreate", "/L", "APPLICATION", "/T", kind, "/ID", "100",
		"/SO", "RIMPERIO-Test", "/D", text).CombinedOutput()
	if err != nil {
		t.Fatalf("eventcreate: %v\n%s", err, out)
	}
}

// readOwn liest, bis n eigene Ereignisse da sind (das Protokoll schreibt verzögert).
func readOwn(t *testing.T, r *winReader, sieve *logSieve, n int) (own []LogEvent) {
	t.Helper()
	for deadline := time.Now().Add(20 * time.Second); time.Now().Before(deadline); time.Sleep(300 * time.Millisecond) {
		events, pos, _, err := r.Read(sieve, logBatchSize)
		if err != nil {
			t.Fatal(err)
		}
		for _, e := range events {
			if e.Source == "Application/RIMPERIO-Test" {
				own = append(own, e)
			}
		}
		if err := r.Commit(pos); err != nil {
			t.Fatal(err)
		}
		if len(own) >= n {
			break
		}
	}
	return own
}

func TestWinReaderReadsNewEvents(t *testing.T) {
	file := filepath.Join(t.TempDir(), "logs.pos")
	createEvent(t, "INFORMATION", "alt, vor dem ersten Start")
	time.Sleep(time.Second)
	r := newWinReader(file, []string{"Application", "Gibt-Es-Nicht/Operational"})
	createEvent(t, "INFORMATION", "Sicherung abgeschlossen")
	createEvent(t, "ERROR", "Sicherung fehlgeschlagen")

	own := readOwn(t, r, testSieve(t, true, "info"), 2)
	if len(own) != 2 || own[0].Message != "Sicherung abgeschlossen" || own[0].Level != "info" ||
		own[1].Message != "Sicherung fehlgeschlagen" || own[1].Level != "error" {
		t.Fatalf("Ereignisse = %+v", own)
	}
	if own[0].EventID == nil || *own[0].EventID != 100 || own[0].Timestamp == nil {
		t.Fatalf("Nummer/Zeit fehlen: %+v", own[0])
	}

	// Neu gestartet: weiter ab der gemerkten Stelle, nichts doppelt. Ab Warnung
	// bleibt nur der Fehler übrig.
	createEvent(t, "INFORMATION", "noch eine Sicherung")
	createEvent(t, "ERROR", "wieder fehlgeschlagen")
	own = readOwn(t, newWinReader(file, []string{"Application"}), testSieve(t, true, "warning"), 1)
	if len(own) != 1 || own[0].Message != "wieder fehlgeschlagen" {
		t.Fatalf("nach Neustart = %+v", own)
	}
}

// Alles, was auf dem Rechner schon im Protokoll steht: nichts darf stolpern,
// und die Ausgabe zeigt, wie viel der Rauschfilter spart.
func TestWinReaderWholeLog(t *testing.T) {
	r := newWinReader(filepath.Join(t.TempDir(), "logs.pos"), winLogChannels)
	for _, mode := range []string{"off", "standard"} {
		for ch := range r.pos {
			r.pos[ch] = 0
		}
		f, err := newNoiseFilter(true)
		if err != nil {
			t.Fatal(err)
		}
		f.configure(&NoiseSettings{Mode: mode})
		start, passed, skipped := time.Now(), 0, 0
		for more := true; more && passed < 3000; {
			sieve := newLogSieve(6, f)
			var events []LogEvent
			var pos string
			events, pos, more, err = r.Read(sieve, logBatchSize)
			if err != nil {
				t.Fatal(err)
			}
			for _, e := range events {
				if e.Message == "" || !strings.Contains(e.Source, "/") || e.EventID == nil || e.Timestamp == nil {
					t.Errorf("unvollständig: %+v", e)
				}
			}
			for _, n := range sieve.skipped {
				skipped += n
			}
			passed += len(events)
			if err := r.Commit(pos); err != nil {
				t.Fatal(err)
			}
		}
		if passed == 0 {
			t.Errorf("Filter %s: kein einziges Ereignis gelesen", mode)
		}
		t.Logf("Filter %-8s %5d Ereignisse übertragen, %5d weggelassen, %v", mode, passed, skipped, time.Since(start).Round(time.Millisecond))
	}
}
