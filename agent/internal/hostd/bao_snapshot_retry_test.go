// ---------------------------------------------------------------------------
// Datei:        bao_snapshot_retry_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.20.30.00
//
// Beschreibung: Snapshot direkt nach einem Neustart von OpenBao: Raft lehnt
//               ab, bis etwas geschrieben wurde.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestTakeSnapshotAfterRestart(t *testing.T) {
	old := snapshotPause
	snapshotPause = time.Millisecond
	t.Cleanup(func() { snapshotPause = old })
	const text = "path \"x\" {}"
	written, snaps, failWith := "", 0, "nothing new to snapshot"
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method + " " + strings.TrimPrefix(r.URL.Path, "/v1/") {
		case "GET sys/storage/raft/snapshot":
			snaps++
			if written == "" {
				w.WriteHeader(500)
				_ = json.NewEncoder(w).Encode(map[string]any{"errors": []string{"raft error when taking snapshot: " + failWith}})
				return
			}
			_, _ = w.Write([]byte("SNAP"))
		case "GET sys/policies/acl/rimperio-hostd":
			_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"policy": text}})
		case "PUT sys/policies/acl/rimperio-hostd":
			var body map[string]string
			_ = json.NewDecoder(r.Body).Decode(&body)
			written = body["policy"]
			w.WriteHeader(204)
		default:
			t.Errorf("unerwartet: %s %s", r.Method, r.URL.Path)
		}
	}))
	defer srv.Close()
	b := newBao(srv.URL, "t")
	if snap, err := takeSnapshot(context.Background(), b); err != nil || string(snap) != "SNAP" || snaps != 2 || written != text {
		t.Fatalf("%q %v, %d Versuche, geschrieben %q", snap, err, snaps, written)
	}
	// Ein anderer Fehler: nicht wiederholen, nichts schreiben.
	written, snaps, failWith = "", 0, "disk full"
	if _, err := takeSnapshot(context.Background(), b); err == nil || snaps != 1 || written != "" {
		t.Fatalf("anderer Fehler: %v, %d Versuche, geschrieben %q", err, snaps, written)
	}
}
