// ---------------------------------------------------------------------------
// Datei:        progress_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
//
// Beschreibung: Ausgabe laufender Aufträge kommt am Server an, während sie
//               entsteht - und ein Server ohne diesen Weg stört nicht.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"
)

// watcher ist ein Server, der mitschreibt.
func watcher(t *testing.T, status int) (*Client, func() (string, int)) {
	t.Helper()
	old := progressEvery
	progressEvery = 20 * time.Millisecond
	progressPause.Store(0)
	var mu sync.Mutex
	text, calls := "", 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var items []progressItem
		_ = json.NewDecoder(r.Body).Decode(&items)
		mu.Lock()
		defer mu.Unlock()
		calls++
		if status != http.StatusOK {
			http.Error(w, "{}", status)
			return
		}
		for _, i := range items {
			if i.Offset != len([]rune(text)) {
				t.Errorf("Abstand %d, erwartet %d", i.Offset, len([]rune(text)))
			}
			text += i.Text
		}
		_, _ = w.Write([]byte("{}"))
	}))
	t.Cleanup(func() { srv.Close(); progressEvery = old; progressPause.Store(0) })
	return NewClient(srv.URL, "x", false), func() (string, int) { mu.Lock(); defer mu.Unlock(); return text, calls }
}

func TestOutputArrivesWhileRunning(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("sh")
	}
	client, seen := watcher(t, http.StatusOK)
	done := make(chan CommandResult, 1)
	go func() {
		done <- HandleCommand(PendingCommand{ID: 5, Shell: "sh", Kind: "shell", Command: "echo größer; echo weh >&2; sleep 1; echo ende", Timeout: 10}, client)
	}()
	deadline := time.Now().Add(900 * time.Millisecond)
	for time.Now().Before(deadline) {
		if text, _ := seen(); strings.Contains(text, "größer\n") && strings.Contains(text, "weh\n") {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	select {
	case <-done:
		t.Fatal("kam erst mit dem Ergebnis")
	default:
	}
	if text, _ := seen(); !strings.Contains(text, "größer\n") {
		t.Fatalf("nichts gesehen: %q", text)
	}
	if r := <-done; r.Stdout != "größer\nende\n" || r.Stderr != "weh\n" {
		t.Fatalf("Ergebnis: %+v", r)
	}
}

func TestOldServerIsLeftAlone(t *testing.T) {
	client, seen := watcher(t, http.StatusNotFound)
	p := startProgress(client, 1)
	for i := 0; i < 10; i++ {
		p.say("Zeile %d", i)
		time.Sleep(20 * time.Millisecond)
	}
	p.stop()
	if _, calls := seen(); calls != 1 {
		t.Fatalf("%d Anfragen statt einer", calls)
	}
}

func TestSplitCharactersAndLimit(t *testing.T) {
	client, seen := watcher(t, http.StatusOK)
	p := &progress{client: client, id: 1}
	raw := []byte("äö€")
	for i := range raw {
		_, _ = p.Write(raw[i : i+1])
		p.send()
	}
	if text, _ := seen(); text != "äö€" {
		t.Fatalf("%q", text)
	}
	_, _ = p.Write([]byte(strings.Repeat("x", progressMax+10)))
	if len(p.buf) != progressMax || p.offset != 13 {
		t.Fatalf("%d Bytes ab %d", len(p.buf), p.offset)
	}
	var none *progress
	none.say("nichts")
	none.stop()
}

func TestMarkedLines(t *testing.T) {
	p := &progress{}
	m := &markedLines{to: p}
	for _, part := range []string{"Fehler\r\n@@LI", "VE Lade\r\n", "@@LIVE Fertig\n{}"} {
		_, _ = m.Write([]byte(part))
	}
	if string(p.buf) != "Lade\nFertig\n" {
		t.Fatalf("%q", p.buf)
	}
	if got := withoutMarks("@@LIVE Lade\nKaputt"); got != "Kaputt" {
		t.Fatalf("%q", got)
	}
}

func TestPullSteps(t *testing.T) {
	p := &progress{}
	liveJob.Store(p)
	defer liveJob.Store(nil)
	var s pullSteps
	s.see("a", "Downloading", 5_000_000, 10_000_000)
	s.last = time.Time{}
	s.see("a", "Pull complete", 0, 0)
	s.see("", "Status: fertig", 0, 0)
	if string(p.buf) != "  5 von 10 MB geladen\n  10 von 10 MB geladen\n" {
		t.Fatalf("%q", p.buf)
	}
}
