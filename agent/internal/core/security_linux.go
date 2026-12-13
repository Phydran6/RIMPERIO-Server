//go:build linux

// ---------------------------------------------------------------------------
// Datei:        security_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.13.20.00.00
//
// Beschreibung: Sicherheitsprüfungen unter Linux, ohne root: SSH-Einstellungen
//               (sshd_config und sshd_config.d), aktive Firewall (ufw,
//               firewalld, nftables, Proxmox-Firewall), ausstehender Neustart,
//               weitere Konten mit UID 0.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

func linuxSecurityChecks() []SecCheck {
	var checks []SecCheck
	if main, err := os.ReadFile("/etc/ssh/sshd_config"); err == nil {
		// Include steht bei Debian/Ubuntu oben: die Dateien aus .d gewinnen
		var files []string
		incs, _ := filepath.Glob("/etc/ssh/sshd_config.d/*.conf")
		sort.Strings(incs)
		if strings.Contains(strings.ToLower(string(main)), "include /etc/ssh/sshd_config.d") {
			for _, f := range incs {
				if b, err := os.ReadFile(f); err == nil {
					files = append(files, string(b))
				}
			}
		}
		files = append(files, string(main))
		checks = append(checks, SSHChecks(SSHDSettings(files...))...)
	}

	fw := SecCheck{Key: "firewall", Title: "Firewall aktiv", Severity: "low"}
	if sc := findTool([]string{"systemctl"}); sc != "" {
		for _, unit := range []string{"ufw", "firewalld", "nftables", "pve-firewall", "netfilter-persistent", "iptables"} {
			if out, _ := runTool(10*time.Second, sc, "is-active", unit); strings.TrimSpace(out) == "active" {
				fw.OK, fw.Detail = true, unit
				break
			}
		}
		if !fw.OK {
			fw.Detail = "kein Firewall-Dienst aktiv (ufw, firewalld, nftables)"
		}
		checks = append(checks, fw)
	}

	rb := SecCheck{Key: "reboot", Title: "Kein Neustart ausstehend", OK: true, Severity: "medium"}
	if _, err := os.Stat("/var/run/reboot-required"); err == nil {
		rb.OK = false
		rb.Detail = "Updates (z. B. Kernel) wirken erst nach einem Neustart"
		if b, err := os.ReadFile("/var/run/reboot-required.pkgs"); err == nil {
			pk := strings.Fields(string(b))
			if len(pk) > 8 {
				pk = append(pk[:8], "…")
			}
			rb.Detail += ": " + strings.Join(pk, ", ")
		}
	}
	checks = append(checks, rb)

	if b, err := os.ReadFile("/etc/passwd"); err == nil {
		extra := UID0Accounts(string(b))
		c := SecCheck{Key: "uid0", Title: "Nur root hat UID 0", OK: len(extra) == 0, Severity: "high"}
		if len(extra) > 0 {
			c.Detail = "weitere Konten mit UID 0: " + strings.Join(extra, ", ")
		}
		checks = append(checks, c)
	}
	return checks
}
