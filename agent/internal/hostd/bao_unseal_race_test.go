// ---------------------------------------------------------------------------
// Datei:        bao_unseal_race_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.19.00.00
//
// Beschreibung: bao.login und bao.unseal überholen sich: Das Backend fragt
//               während der Entsperr-Seite weiter nach einem Zugang. Der
//               Vermerk last_unseal muss trotzdem stimmen.
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"context"
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"time"
)

func TestLoginDoesNotOverwriteRecoveryUnseal(t *testing.T) {
	for name, keysLost := range map[string]bool{"Teile lesbar": false, "Teile verloren, neu gebunden": true} {
		t.Run(name, func(t *testing.T) {
			ctx := context.Background()
			cfg, _ := fakeCredsSetup(t)
			f := newFakeBao()
			f.key = base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{7}, 32))
			// between läuft einmal: nachdem OpenBao "versiegelt" geantwortet
			// hat, aber bevor der Aufrufer die Antwort bekommt.
			var mu sync.Mutex
			var between func()
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				rec := httptest.NewRecorder()
				f.ServeHTTP(rec, r)
				if r.URL.Path == "/v1/sys/seal-status" {
					mu.Lock()
					run := between
					between = nil
					mu.Unlock()
					if run != nil {
						run()
					}
				}
				w.WriteHeader(rec.Code)
				_, _ = w.Write(rec.Body.Bytes())
			}))
			defer srv.Close()
			cfg.BaoAddr = srv.URL
			if _, err := BaoLogin(ctx, cfg); err != nil {
				t.Fatal(err)
			}

			f.mu.Lock()
			f.sealed = true
			f.mu.Unlock()
			if keysLost {
				if err := os.Remove(cfg.baoKeysCred()); err != nil {
					t.Fatal(err)
				}
			}
			mu.Lock()
			between = func() {
				if out, err := BaoUnsealRecovery(ctx, cfg, []string{f.key}, nil); err != nil || out["sealed"] != false {
					t.Errorf("Entsperren: %v %v", out, err)
				}
			}
			mu.Unlock()
			if _, err := BaoLogin(ctx, cfg); err != nil {
				t.Fatal(err)
			}
			if u := loadUnsealRecord(cfg); u == nil || !u.OK || u.Method != "recovery" {
				t.Errorf("Vermerk überschrieben: %+v", u)
			}
			if st, err := loadBao(cfg); err != nil || len(st.Keys) != 1 || st.Keys[0] != f.key {
				t.Errorf("Teile des Hosts: %+v %v", st, err)
			}
		})
	}
}

func TestUnsealLock(t *testing.T) {
	cfg, _ := fakeCredsSetup(t)
	unlock, err := lockUnseal(context.Background(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 150*time.Millisecond)
	defer cancel()
	if _, err := lockUnseal(ctx, cfg); err == nil {
		t.Fatal("Sperre doppelt vergeben")
	}
	time.AfterFunc(100*time.Millisecond, unlock)
	again, err := lockUnseal(context.Background(), cfg)
	if err != nil {
		t.Fatalf("nach dem Freigeben: %v", err)
	}
	again()
}
