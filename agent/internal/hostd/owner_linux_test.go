// ---------------------------------------------------------------------------
// Datei:        agent/internal/hostd/owner_linux_test.go
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.21.23.40.00
// Beschreibung: writeFileAtomic behält den Besitzer einer vorhandenen Datei
//               (sonst gehört die .env nach einer Änderung durch den
//               Host-Helfer root).
// ---------------------------------------------------------------------------

//go:build linux

package hostd

import (
	"os"
	"path/filepath"
	"syscall"
	"testing"
)

func TestWriteFileAtomicKeepsOwner(t *testing.T) {
	if os.Geteuid() != 0 {
		t.Skip("braucht root (chown)")
	}
	p := filepath.Join(t.TempDir(), ".env")
	if err := os.WriteFile(p, []byte("A=1\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.Chown(p, 4321, 4322); err != nil {
		t.Fatal(err)
	}
	if err := writeFileAtomic(p, []byte("A=2\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	fi, _ := os.Stat(p)
	st := fi.Sys().(*syscall.Stat_t)
	if st.Uid != 4321 || st.Gid != 4322 || fi.Mode().Perm() != 0o600 {
		t.Fatalf("Besitzer %d:%d Modus %o", st.Uid, st.Gid, fi.Mode().Perm())
	}
	// Neue Datei: gehört dem Aufrufer.
	q := filepath.Join(filepath.Dir(p), "neu")
	if err := writeFileAtomic(q, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	fi, _ = os.Stat(q)
	if fi.Sys().(*syscall.Stat_t).Uid != 0 {
		t.Fatal("neue Datei nicht root")
	}
}
