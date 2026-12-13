// ---------------------------------------------------------------------------
// Datei:        security.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.13.20.00.00
//
// Beschreibung: Sicherheitsprüfungen (Konfiguration) und die Auswertung der
//               Paketlisten für den Schwachstellen-Abgleich. Die Prüfungen
//               gehen mit den Specs (security.checks) an den Server, der daraus
//               zusammen mit den CVEs der installierten Pakete und fehlenden
//               Sicherheitsupdates die Schwachstellen-Übersicht macht
//               (server/backend/app/vulns.py).
//
//               Linux:   SSH (root-Anmeldung, Passwörter), Firewall aktiv,
//                        Neustart ausstehend, weitere Konten mit UID 0.
//               Windows: SMBv1, RDP ohne NLA, UAC, automatische Anmeldung,
//                        Gastkonto, Virenschutz, Firewall, Windows Update,
//                        Neustart ausstehend, BitLocker, Secure Boot
//                        (specs_windows.go).
// ---------------------------------------------------------------------------

package core

import (
	"strings"
)

// SecCheck ist eine Sicherheitsprüfung. OK=false heißt: Mangel.
type SecCheck struct {
	Key      string `json:"key"`
	Title    string `json:"title"`
	OK       bool   `json:"ok"`
	Severity string `json:"severity"` // high | medium | low
	Detail   string `json:"detail,omitempty"`
}

// SSHDSettings liest die wirksamen Einstellungen aus sshd_config (erste
// Angabe gewinnt, wie bei sshd; Match-Blöcke zählen nicht).
func SSHDSettings(files ...string) map[string]string {
	out := map[string]string{}
	for _, text := range files {
		for _, line := range strings.Split(text, "\n") {
			line = strings.TrimSpace(line)
			if line == "" || strings.HasPrefix(line, "#") {
				continue
			}
			f := strings.Fields(line)
			key := strings.ToLower(f[0])
			if key == "match" {
				break // ab hier gilt alles nur für bestimmte Verbindungen
			}
			if len(f) < 2 {
				continue
			}
			if _, seen := out[key]; !seen {
				out[key] = strings.ToLower(f[1])
			}
		}
	}
	return out
}

// SSHChecks bewertet die SSH-Einstellungen.
func SSHChecks(cfg map[string]string) []SecCheck {
	root := cfg["permitrootlogin"]
	if root == "" {
		root = "prohibit-password" // Vorgabe seit OpenSSH 7.0
	}
	pw := cfg["passwordauthentication"]
	if pw == "" {
		pw = "yes"
	}
	rootOK := root == "no" || root == "prohibit-password" || root == "without-password" || root == "forced-commands-only"
	rc := SecCheck{Key: "ssh_root", Title: "SSH: Anmeldung als root mit Passwort gesperrt", OK: rootOK || pw == "no",
		Severity: "high", Detail: "PermitRootLogin " + root}
	pc := SecCheck{Key: "ssh_password", Title: "SSH: nur Schlüssel, keine Passwörter", OK: pw == "no",
		Severity: "low", Detail: "PasswordAuthentication " + pw}
	return []SecCheck{rc, pc}
}

// UID0Accounts: Konten außer root mit UID 0 (aus /etc/passwd).
func UID0Accounts(passwd string) []string {
	var out []string
	for _, line := range strings.Split(passwd, "\n") {
		f := strings.Split(line, ":")
		if len(f) > 3 && f[2] == "0" && f[0] != "root" && f[0] != "" {
			out = append(out, f[0])
		}
	}
	return out
}

// ParseDpkgList: Status, Paket, Version, Quellpaket, Quellversion.
func ParseDpkgList(raw string) []SoftwareItem {
	out := []SoftwareItem{}
	for _, line := range strings.Split(raw, "\n") {
		f := strings.Split(strings.TrimRight(line, "\r"), "\t")
		if len(f) < 3 || f[1] == "" {
			continue
		}
		st := strings.TrimSpace(f[0])
		if st != "" && !strings.HasPrefix(st, "ii") && !strings.HasPrefix(st, "hi") {
			continue // entfernt, nur Konfiguration übrig, halb installiert
		}
		item := SoftwareItem{Name: f[1], Version: f[2]}
		if len(f) > 4 {
			item.Source, item.SrcVersion = f[3], f[4]
			if item.Source == item.Name {
				item.Source = ""
			}
			if item.SrcVersion == item.Version {
				item.SrcVersion = ""
			}
		}
		out = append(out, item)
	}
	return out
}

// ParseRpmList: Name, Version, Epoche:Version-Release, Quell-RPM.
func ParseRpmList(raw string) []SoftwareItem {
	out := []SoftwareItem{}
	for _, line := range strings.Split(raw, "\n") {
		f := strings.Split(strings.TrimSpace(line), "\t")
		if len(f) < 2 || f[0] == "" || f[0] == "gpg-pubkey" {
			continue
		}
		item := SoftwareItem{Name: f[0], Version: f[1]}
		if len(f) > 2 {
			item.Full = strings.TrimPrefix(f[2], "0:")
		}
		if len(f) > 3 {
			item.Source = srpmName(f[3])
			if item.Source == item.Name {
				item.Source = ""
			}
		}
		out = append(out, item)
	}
	return out
}

// srpmName: "openssl-3.0.7-25.el9_3.src.rpm" → "openssl".
func srpmName(s string) string {
	s = strings.TrimSuffix(s, ".src.rpm")
	for i := 0; i < 2; i++ {
		if j := strings.LastIndex(s, "-"); j > 0 {
			s = s[:j]
		}
	}
	if s == "(none)" {
		return ""
	}
	return s
}
