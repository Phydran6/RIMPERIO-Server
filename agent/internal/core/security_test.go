// ---------------------------------------------------------------------------
// Datei:        security_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.13.20.00.00
//
// Beschreibung: Tests für SSH-Prüfung, UID-0-Konten und Paketlisten.
// ---------------------------------------------------------------------------

package core

import "testing"

func TestSSHChecks(t *testing.T) {
	cfg := SSHDSettings("PermitRootLogin yes\n", "# Kommentar\nPermitRootLogin no\nPasswordAuthentication yes\nMatch User x\n PasswordAuthentication no\n")
	if cfg["permitrootlogin"] != "yes" {
		t.Fatalf("erste Angabe muss gewinnen: %v", cfg)
	}
	c := SSHChecks(cfg)
	if c[0].OK || c[1].OK {
		t.Fatalf("root mit Passwort erlaubt: %+v", c)
	}
	c = SSHChecks(SSHDSettings("PasswordAuthentication no\n"))
	if !c[0].OK || !c[1].OK {
		t.Fatalf("Vorgaben: %+v", c)
	}
	c = SSHChecks(SSHDSettings("PermitRootLogin yes\nPasswordAuthentication no\n"))
	if !c[0].OK {
		t.Fatalf("root nur mit Schlüssel ist ok: %+v", c)
	}
}

func TestUID0Accounts(t *testing.T) {
	got := UID0Accounts("root:x:0:0:root:/root:/bin/bash\ntoor:x:0:0::/root:/bin/sh\nbin:x:1:1::/:/usr/sbin/nologin\n")
	if len(got) != 1 || got[0] != "toor" {
		t.Fatalf("%v", got)
	}
}

func TestParseDpkgList(t *testing.T) {
	raw := "ii \topenssl\t3.0.15-1~deb12u1\topenssl\t3.0.15-1~deb12u1\n" +
		"ii \tlibssl3\t3.0.15-1~deb12u1\topenssl\t3.0.15-1~deb12u1\n" +
		"rc \toldpkg\t1.0\toldpkg\t1.0\n" +
		"ii \tlibc6\t2.36-9+deb12u9\tglibc\t2.36-9+deb12u9\n"
	items := ParseDpkgList(raw)
	if len(items) != 3 {
		t.Fatalf("%+v", items)
	}
	if items[0].Source != "" || items[1].Source != "openssl" || items[2].Source != "glibc" || items[1].SrcVersion != "" {
		t.Fatalf("%+v", items)
	}
}

func TestParseRpmList(t *testing.T) {
	items := ParseRpmList("openssl-libs\t3.0.7\t1:3.0.7-25.el9_3\topenssl-3.0.7-25.el9_3.src.rpm\ngpg-pubkey\t1\t0:1-1\t(none)\nbash\t5.1.8\t0:5.1.8-6.el9\tbash-5.1.8-6.el9.src.rpm\n")
	if len(items) != 2 || items[0].Source != "openssl" || items[0].Full != "1:3.0.7-25.el9_3" || items[1].Full != "5.1.8-6.el9" || items[1].Source != "" {
		t.Fatalf("%+v", items)
	}
}
