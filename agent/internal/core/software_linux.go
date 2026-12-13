//go:build linux

// ---------------------------------------------------------------------------
// Datei:        software_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.13.20.00.00
//
// Beschreibung: Installierte Software unter Linux — über dpkg bzw. rpm. Nur
//               wirklich installierte Pakete (dpkg: Zustand "ii"/"hi"); dazu
//               Quellpaket und Quellversion bzw. die volle rpm-Version für den
//               Abgleich mit Schwachstellen (Server: app/vulns.py).
// ---------------------------------------------------------------------------

package core


func collectSoftware() []SoftwareItem {
	switch {
	case hasCmd("dpkg-query"):
		r := Execute(PendingCommand{Shell: "sh", Timeout: 120,
			Command: `dpkg-query -W -f='${db:Status-Abbrev}\t${Package}\t${Version}\t${source:Package}\t${source:Version}\n'`})
		return ParseDpkgList(r.Stdout)
	case hasCmd("rpm"):
		r := Execute(PendingCommand{Shell: "sh", Timeout: 120,
			Command: `rpm -qa --qf '%{NAME}\t%{VERSION}\t%{EPOCHNUM}:%{VERSION}-%{RELEASE}\t%{SOURCERPM}\n'`})
		return ParseRpmList(r.Stdout)
	}
	return []SoftwareItem{}
}
