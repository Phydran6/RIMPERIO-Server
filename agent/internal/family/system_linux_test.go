//go:build linux

// ---------------------------------------------------------------------------
// Datei:        system_linux_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung unter Linux: Ausgaben von logind und /etc/passwd lesen.
// ---------------------------------------------------------------------------

package family

import (
	"bufio"
	"slices"
	"strings"
	"testing"
)

func TestAccountsFromPasswd(t *testing.T) {
	text := "root:x:0:0::/root:/bin/bash\nmia:x:1001:1001::/home/mia:/bin/bash\nsvc:x:1002:1002::/:/usr/sbin/nologin\n"
	if got := parseAccounts(bufio.NewScanner(strings.NewReader(text))); !slices.Equal(got, []string{"mia"}) {
		t.Fatal(got)
	}
	s, ok := parseSession("4", "Name=mia\nActive=yes\nLockedHint=no\nClass=user\n")
	if !ok || !s.Active {
		t.Fatal(s)
	}
	if s, _ := parseSession("4", "Name=mia\nActive=yes\nLockedHint=yes\nClass=user\n"); s.Active {
		t.Fatal("gesperrt gilt als aktiv")
	}
	if _, ok := parseSession("c1", "Name=gdm\nActive=yes\nLockedHint=no\nClass=greeter\n"); ok {
		t.Fatal("Anmeldebildschirm ist keine Sitzung")
	}
}
