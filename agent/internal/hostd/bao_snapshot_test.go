// ---------------------------------------------------------------------------
// Datei:        bao_snapshot_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.14.41.08
//
// Beschreibung: Sicherung des Tresors direkt nach einem Neustart: Raft lehnt
//               den Snapshot kurz ab - warten statt scheitern. Andere Fehler
//               kommen sofort zurück.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestSnapshotNachNeustart(t *testing.T) {
	const neu = `{"errors":["1 error occurred:\n\t* raft error when taking snapshot: nothing new to snapshot\n\n"]}`
	for _, c := range []struct {
		name, body string
		fails      int
		ok         bool
		calls      func(int) bool
	}{
		{"wartet", neu, 2, true, func(n int) bool { return n == 3 }},
		{"gibt auf", neu, 1 << 30, false, func(n int) bool { return n > 1 }},
		{"anderer Fehler sofort", `{"errors":["permission denied"]}`, 1 << 30, false, func(n int) bool { return n == 1 }},
	} {
		t.Run(c.name, func(t *testing.T) {
			n := 0
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				n++
				if n <= c.fails {
					http.Error(w, c.body, http.StatusInternalServerError)
					return
				}
				_, _ = w.Write([]byte("raft"))
			}))
			defer srv.Close()
			out, err := newBao(srv.URL, "t").snapshot(context.Background(), 200*time.Millisecond, 5*time.Millisecond)
			if (err == nil) != c.ok || (c.ok && string(out) != "raft") || !c.calls(n) {
				t.Fatalf("out=%q err=%v Anfragen=%d", out, err, n)
			}
		})
	}
}
