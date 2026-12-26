// ---------------------------------------------------------------------------
// Datei:        helper_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        linuxinstaller
// Autor:        Phydran6
// Version:      2026.12.26.12.00.00
//
// Beschreibung: Das eingebaute Hilfsskript ist das von install-agent.sh, lässt
//               sich von bash lesen und nimmt keine gefährlichen Kopfwerte an.
// ---------------------------------------------------------------------------

package linuxinstaller

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestHelperScript(t *testing.T) {
	text, err := Helper("rimperio", "0.55.0", "https://github.com/Phydran6/RIMPERIO-Server/releases/latest/download")
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"#!/bin/bash\n", "AGENT_USER='rimperio'\n", "HELPER_VERSION='0.55.0'\n",
		"cmd_ssh_harden()", "cmd_guest_agent()", "refresh_helper()", "set -euo pipefail"} {
		if !strings.Contains(text, want) {
			t.Errorf("fehlt: %q", want)
		}
	}
	if strings.Contains(text, "\nHELPER\n") || strings.Contains(text, "cat <<'HELPER'") {
		t.Error("Heredoc-Marken im Hilfsskript")
	}
	if _, err := exec.LookPath("bash"); err == nil {
		p := filepath.Join(t.TempDir(), "rimperio-helper")
		if err := os.WriteFile(p, []byte(text), 0o755); err != nil {
			t.Fatal(err)
		}
		if out, err := exec.Command("bash", "-n", p).CombinedOutput(); err != nil {
			t.Fatalf("bash -n: %v\n%s", err, out)
		}
	}
}

func TestHelperRejectsBadHeader(t *testing.T) {
	cases := [][3]string{
		{"root", "0.55.0", "https://x/y"},
		{"a'b", "0.55.0", "https://x/y"},
		{"rimperio", "0.55.0'; rm -rf /", "https://x/y"},
		{"rimperio", "0.55.0", "https://x/y'$(id)"},
		{"rimperio", "0.55.0", "file:///etc"},
	}
	for _, c := range cases {
		if _, err := Helper(c[0], c[1], c[2]); err == nil {
			t.Errorf("angenommen: %v", c)
		}
	}
}
